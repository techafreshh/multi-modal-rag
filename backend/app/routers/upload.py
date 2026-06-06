import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.db.models import User
from app.dependencies import get_current_user
from app.services.pdf_validator import PdfValidationError, pdf_validator

router = APIRouter(prefix="/upload", tags=["upload"])


@router.post("")
async def upload_pdf(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    data = await file.read()
    try:
        pdf_validator.validate_size(len(data))
        result = pdf_validator.validate(data)
    except PdfValidationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    return {
        "task_id": str(uuid.uuid4()),
        "status": "queued",
        "message": "Document accepted for processing.",
        "page_count": result.page_count,
        "image_count": result.image_count,
    }
