import asyncio
import logging
import uuid
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import ChatMessage, Document, Image
from app.errors import AppError, ErrorCode
from app.services.minio_service import minio_service
from app.services.qdrant_setup import qdrant_client
from app.services.rate_limiter import rate_limiter
from app.services.redis_client import redis_client

logger = logging.getLogger(__name__)

from qdrant_client.http import models as qmodels


class DocumentServiceError(AppError):
    def __init__(self, message: str, status_code: int, code: ErrorCode = ErrorCode.DOCUMENT_NOT_FOUND) -> None:
        super().__init__(code=code, message=message, status_code=status_code)


class DocumentItem(BaseModel):
    id: uuid.UUID
    filename: str
    page_count: int
    status: str
    image_count: int
    created_at: datetime


class DocumentListResult(BaseModel):
    documents: list[DocumentItem]
    quota_used: int
    quota_max: int
    uploads_this_hour: int
    uploads_max: int


class DocumentService:
    async def list_documents(
        self, *, user_id: uuid.UUID, session: AsyncSession
    ) -> DocumentListResult:
        result = await session.execute(
            select(Document)
            .where(Document.user_id == user_id)
            .order_by(Document.created_at.desc())
        )
        docs = list(result.scalars().all())

        document_items: list[DocumentItem] = []
        for doc in docs:
            img_count_result = await session.execute(
                select(func.count()).select_from(Image).where(Image.doc_id == doc.id)
            )
            image_count = img_count_result.scalar_one()
            document_items.append(
                DocumentItem(
                    id=doc.id,
                    filename=doc.filename,
                    page_count=doc.page_count,
                    status=doc.status,
                    image_count=image_count,
                    created_at=doc.created_at,
                )
            )

        quota_result = await session.execute(
            select(func.count()).select_from(Document).where(Document.user_id == user_id)
        )
        quota_used = quota_result.scalar_one()

        uploads_this_hour = await rate_limiter.get_count(user_id)

        return DocumentListResult(
            documents=document_items,
            quota_used=quota_used,
            quota_max=settings.max_documents_per_user,
            uploads_this_hour=uploads_this_hour,
            uploads_max=settings.max_uploads_per_hour,
        )

    async def delete_document(
        self, *, document_id: uuid.UUID, user_id: uuid.UUID, session: AsyncSession
    ) -> None:
        doc = await session.get(Document, document_id)
        if doc is None:
            raise DocumentServiceError("Document not found", 404, code=ErrorCode.DOCUMENT_NOT_FOUND)
        if doc.user_id != user_id:
            raise DocumentServiceError("Not authorized", 403, code=ErrorCode.NOT_AUTHORIZED)
        if doc.status in ("queued", "parsing", "captioning", "embedding"):
            raise DocumentServiceError("Document is still processing", 409, code=ErrorCode.DOCUMENT_STILL_PROCESSING)

        try:
            client = qdrant_client.get_client()
            await client.delete(
                collection_name=settings.qdrant_collection,
                points_selector=qmodels.FilterSelector(
                    filter=qmodels.Filter(
                        must=[
                            qmodels.FieldCondition(
                                key="doc_id",
                                match=qmodels.MatchValue(value=str(document_id)),
                            )
                        ]
                    )
                ),
                wait=True,
            )
        except Exception:
            logger.warning("Qdrant delete failed for document %s", document_id)

        try:
            await asyncio.to_thread(
                minio_service.delete_objects_by_prefix,
                settings.minio_bucket_images,
                f"images/{user_id}/{document_id}/",
            )
            await asyncio.to_thread(
                minio_service.delete_objects_by_prefix,
                settings.minio_bucket_temp,
                f"temp/{user_id}/{document_id}/",
            )
        except Exception:
            logger.warning("MinIO cleanup failed for document %s", document_id)

        await session.delete(doc)
        await session.commit()

        count_result = await session.execute(
            select(func.count()).select_from(Document).where(Document.user_id == user_id)
        )
        remaining = count_result.scalar_one()
        if remaining == 0:
            await redis_client.delete(f"chat_enabled:{user_id}")

    async def delete_all_user_data(
        self, *, user_id: uuid.UUID, session: AsyncSession
    ) -> None:
        result = await session.execute(
            select(Document).where(Document.user_id == user_id)
        )
        docs = list(result.scalars().all())

        for doc in docs:
            try:
                client = qdrant_client.get_client()
                await client.delete(
                    collection_name=settings.qdrant_collection,
                    points_selector=qmodels.FilterSelector(
                        filter=qmodels.Filter(
                            must=[
                                qmodels.FieldCondition(
                                    key="doc_id",
                                    match=qmodels.MatchValue(value=str(doc.id)),
                                )
                            ]
                        )
                    ),
                    wait=True,
                )
            except Exception:
                logger.warning("Qdrant delete failed for document %s", doc.id)

            try:
                await asyncio.to_thread(
                    minio_service.delete_objects_by_prefix,
                    settings.minio_bucket_images,
                    f"images/{user_id}/{doc.id}/",
                )
                await asyncio.to_thread(
                    minio_service.delete_objects_by_prefix,
                    settings.minio_bucket_temp,
                    f"temp/{user_id}/{doc.id}/",
                )
            except Exception:
                logger.warning("MinIO cleanup failed for document %s", doc.id)

        await session.execute(
            delete(Document).where(Document.user_id == user_id)
        )
        await session.execute(
            delete(ChatMessage).where(ChatMessage.user_id == user_id)
        )
        await session.commit()

        await redis_client.delete(f"chat_enabled:{user_id}")


document_service = DocumentService()
