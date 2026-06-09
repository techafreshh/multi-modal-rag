import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import get_session
from app.db.models import User
from app.dependencies import get_current_user
from app.services.pdf_validator import PdfValidationError, pdf_validator
from app.services.upload_service import UploadServiceError, upload_service
from app.services.upload_status_service import (
    UploadStatusError,
    upload_status_service,
    UploadStatusResult,
    UploadSummary,
)

router = APIRouter(prefix="/upload", tags=["upload"])


@router.post("")
async def upload_pdf(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    data = await file.read()
    try:
        pdf_validator.validate_size(len(data))
        result = pdf_validator.validate(data)
    except PdfValidationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e

    try:
        accepted = await upload_service.accept_upload(
            session=session,
            user=current_user,
            filename=file.filename or "document.pdf",
            data=data,
            page_count=result.page_count,
            image_count=result.image_count,
        )
    except UploadServiceError as e:
        headers = {"Retry-After": str(e.retry_after)} if e.retry_after else None
        raise HTTPException(
            status_code=e.status_code,
            detail=e.message,
            headers=headers,
        ) from e

    return {
        "task_id": accepted.task_id,
        "document_id": str(accepted.document_id),
        "status": "queued",
        "message": "Document accepted for processing.",
        "page_count": accepted.page_count,
        "image_count": accepted.image_count,
    }


@router.get("/status/{document_id}", response_model=UploadStatusResult)
async def get_upload_status(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await upload_status_service.get_status(
            document_id=document_id,
            user_id=current_user.id,
            session=session,
        )
    except UploadStatusError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e


@router.get("/summary", response_model=UploadSummary)
async def get_upload_summary(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await upload_status_service.get_summary(
            user_id=current_user.id,
            session=session,
        )
    except UploadStatusError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e