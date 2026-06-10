import asyncio
import logging
import uuid

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Document, User
from app.errors import AppError, ErrorCode
from app.services.minio_service import minio_service
from app.services.rate_limiter import rate_limiter

logger = logging.getLogger(__name__)


class UploadServiceError(AppError):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(code=code, message=message, status_code=status_code, retry_after=retry_after)


class UploadAccepted(BaseModel):
    document_id: uuid.UUID
    task_id: str
    page_count: int
    image_count: int


class UploadService:
    async def accept_upload(
        self,
        *,
        session: AsyncSession,
        user: User,
        filename: str,
        data: bytes,
        page_count: int,
        image_count: int,
    ) -> UploadAccepted:
        rate_result = await rate_limiter.check_and_increment(
            user.id, settings.max_uploads_per_hour
        )
        if not rate_result.allowed:
            minutes = rate_result.retry_after_seconds // 60 + 1
            raise UploadServiceError(
                code=ErrorCode.RATE_LIMITED,
                message=(
                    f"Upload limit reached: {settings.max_uploads_per_hour} uploads "
                    f"per hour exceeded. Retry in {minutes} minutes."
                ),
                status_code=429,
                retry_after=rate_result.retry_after_seconds,
            )

        count_result = await session.execute(
            select(func.count()).select_from(Document).where(Document.user_id == user.id)
        )
        existing_count = count_result.scalar_one()
        if existing_count >= settings.max_documents_per_user:
            raise UploadServiceError(
                code=ErrorCode.QUOTA_EXCEEDED,
                message=(
                    f"Document quota exceeded. Max {settings.max_documents_per_user} "
                    "documents allowed. Delete an existing document first."
                ),
                status_code=403,
            )

        document_id = uuid.uuid4()
        minio_path = f"temp/{user.id}/{document_id}/{filename}"
        document = Document(
            id=document_id,
            user_id=user.id,
            filename=filename,
            page_count=page_count,
            status="queued",
            minio_path=minio_path,
        )
        session.add(document)
        await session.flush()

        try:
            await asyncio.to_thread(
                minio_service.upload_file,
                settings.minio_bucket_temp,
                minio_path,
                data,
                len(data),
            )
        except Exception as exc:
            logger.exception("MinIO upload failed for document %s", document_id)
            document.status = "failed"
            await session.commit()
            raise UploadServiceError(
                code=ErrorCode.STORAGE_FAILED,
                message="Failed to store upload. Please retry.",
                status_code=500,
            ) from exc

        try:
            from app.workers.tasks import process_pdf

            async_result = process_pdf.delay(str(document_id))
            document.task_id = async_result.id
        except Exception as exc:
            logger.exception("Celery enqueue failed for document %s", document_id)
            document.status = "failed"
            try:
                await asyncio.to_thread(
                    minio_service.delete_object,
                    settings.minio_bucket_temp,
                    minio_path,
                )
            except Exception:
                logger.warning(
                    "Best-effort MinIO cleanup failed for document %s", document_id
                )
            await session.commit()
            raise UploadServiceError(
                code=ErrorCode.ENQUEUE_FAILED,
                message="Failed to enqueue processing task.",
                status_code=500,
            ) from exc

        await session.commit()

        return UploadAccepted(
            document_id=document_id,
            task_id=async_result.id,
            page_count=page_count,
            image_count=image_count,
        )


upload_service = UploadService()
