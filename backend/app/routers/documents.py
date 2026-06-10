import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import get_session
from app.db.models import User
from app.dependencies import get_current_user
from app.services.document_service import (
    DocumentListResult,
    document_service,
)

router = APIRouter(tags=["documents"])


@router.get("/documents", response_model=DocumentListResult)
async def get_documents(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return await document_service.list_documents(
        user_id=current_user.id, session=session
    )


@router.delete("/documents/{doc_id}")
async def delete_document(
    doc_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    await document_service.delete_document(
        document_id=doc_id, user_id=current_user.id, session=session
    )
    return Response(status_code=204)


@router.post("/cleanup/all")
async def cleanup_all(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    await document_service.delete_all_user_data(
        user_id=current_user.id, session=session
    )
    return Response(status_code=204)
