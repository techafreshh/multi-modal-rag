import asyncio
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document, User
from app.errors import AppError, ErrorCode
from app.services.redis_client import redis_client


class UploadStatusError(AppError):
    def __init__(self, message: str, status_code: int, code: ErrorCode = ErrorCode.DOCUMENT_NOT_FOUND) -> None:
        super().__init__(code=code, message=message, status_code=status_code)


class UploadStatusStep(BaseModel):
    name: str
    current: int
    total: int
    details: dict[str, Any] | None = None


class UploadStatusResult(BaseModel):
    document_id: uuid.UUID
    task_id: str | None
    filename: str
    status: str
    progress: UploadStatusStep | None = None
    error: str | None = None
    created_at: datetime


class UploadSummary(BaseModel):
    chat_enabled: bool
    latest_document_id: str | None = None
    latest_status: str | None = None
    latest_filename: str | None = None


class UploadStatusService:
    async def get_status(
        self,
        *,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
        session: AsyncSession,
    ) -> UploadStatusResult:
        doc = await session.get(Document, document_id)
        if doc is None:
            raise UploadStatusError("Document not found", 404, code=ErrorCode.DOCUMENT_NOT_FOUND)
        if doc.user_id != user_id:
            raise UploadStatusError("Not authorized", 403, code=ErrorCode.NOT_AUTHORIZED)

        # If no task_id, we can't query Celery; fall back to doc.status
        if doc.task_id is None:
            status = doc.status
            progress = None
            error = None
        else:
            # Query Celery result backend (blocking I/O)
            from celery_worker import app as celery_app

            result = await asyncio.to_thread(celery_app.AsyncResult, doc.task_id)
            celery_status = await asyncio.to_thread(lambda: result.status)
            info = await asyncio.to_thread(lambda: result.info)

            if celery_status == "FAILURE":
                status = "failed"
                error = str(info)
                progress = None
            elif celery_status == "RETRY":
                status = "retrying"
                error = (info or {}).get("error") if isinstance(info, dict) else None
                progress = None
            elif celery_status == "PROGRESS" and isinstance(info, dict):
                status = info["step"]
                progress = UploadStatusStep(
                    name=info["step"],
                    current=info["current"],
                    total=info["total"],
                    details={k: v for k, v in info.items() if k not in ("step", "current", "total")},
                )
                error = None
            elif celery_status == "SUCCESS":
                # Fall through to doc.status (should be completed)
                status = doc.status
                progress = None
                error = None
            else:
                # PENDING/STARTED or info not a dict
                if doc.status in ("completed", "failed"):
                    status = doc.status
                else:
                    status = "queued"
                progress = None
                error = None

        return UploadStatusResult(
            document_id=doc.id,
            task_id=doc.task_id,
            filename=doc.filename,
            status=status,
            progress=progress,
            error=error,
            created_at=doc.created_at,
        )

    async def get_summary(
        self,
        *,
        user_id: uuid.UUID,
        session: AsyncSession,
    ) -> UploadSummary:
        result = await session.execute(
            select(Document)
            .where(Document.user_id == user_id)
            .order_by(Document.created_at.desc())
            .limit(1)
        )
        doc = result.scalar_one_or_none()
        chat_enabled = await redis_client.exists(f"chat_enabled:{user_id}")
        if doc is None:
            return UploadSummary(
                chat_enabled=chat_enabled,
                latest_document_id=None,
                latest_status=None,
                latest_filename=None,
            )
        return UploadSummary(
            chat_enabled=chat_enabled,
            latest_document_id=str(doc.id),
            latest_status=doc.status,
            latest_filename=doc.filename,
        )


upload_status_service = UploadStatusService()