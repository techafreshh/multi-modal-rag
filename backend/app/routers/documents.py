import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import get_session
from app.db.models import User
from app.dependencies import get_current_user
from app.services.document_service import (
    DocumentServiceError,
    DocumentListResult,
    document_service,
)

router = APIRouter(tags=["documents"])


@router.get("/documents", response_model=DocumentListResult)
async def get_documents(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await document_service.list_documents(
            user_id=current_user.id, session=session
        )
    except DocumentServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e


@router.delete("/documents/{doc_id}")
async def delete_document(
    doc_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        await document_service.delete_document(
            document_id=doc_id, user_id=current_user.id, session=session
        )
    except DocumentServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    return Response(status_code=204)


@router.post("/cleanup/all")
async def cleanup_all(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        await document_service.delete_all_user_data(
            user_id=current_user.id, session=session
        )
    except DocumentServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    return Response(status_code=204)
