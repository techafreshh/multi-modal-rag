import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import ChatMessage, Document, Image, User
from app.services.document_service import (
    DocumentItem,
    DocumentListResult,
    DocumentService,
    DocumentServiceError,
)


@pytest.fixture
def document_service_instance():
    return DocumentService()


@pytest.fixture
def mock_qdrant_delete():
    mock_client = AsyncMock()
    mock_client.delete = AsyncMock()
    with patch("app.services.document_service.qdrant_client") as mock_qc:
        mock_qc.get_client.return_value = mock_client
        yield mock_client


@pytest.fixture
def mock_minio_delete():
    with patch("app.services.document_service.minio_service") as mock:
        mock.delete_objects_by_prefix = MagicMock(return_value=5)
        yield mock


@pytest.fixture
def mock_redis_delete():
    with patch("app.services.document_service.redis_client") as mock:
        mock.delete = AsyncMock(return_value=True)
        yield mock


@pytest.fixture
def mock_rate_limiter(redis_client):
    with patch("app.services.document_service.rate_limiter") as mock:
        mock.get_count = AsyncMock(return_value=0)
        with patch("app.services.rate_limiter.redis_client", redis_client):
            yield mock


async def _create_user(session: AsyncSession, github_id: str = "user-1") -> User:
    user = User(github_id=github_id, email=f"{github_id}@test.com", name=github_id)
    session.add(user)
    await session.flush()
    return user


async def _create_document(
    session: AsyncSession, user_id: uuid.UUID, status: str = "completed"
) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        user_id=user_id,
        filename="test.pdf",
        page_count=5,
        status=status,
        minio_path=f"temp/{user_id}/doc/test.pdf",
    )
    session.add(doc)
    await session.flush()
    return doc


async def _create_image(
    session: AsyncSession, user_id: uuid.UUID, doc_id: uuid.UUID
) -> Image:
    img = Image(
        id=uuid.uuid4(),
        user_id=user_id,
        doc_id=doc_id,
        minio_path=f"images/{user_id}/{doc_id}/page_1.png",
        caption="test image",
        page_number=1,
    )
    session.add(img)
    await session.flush()
    return img


class TestListDocuments:
    async def test_empty_list_returns_zero_quota(
        self, db_session: AsyncSession, document_service_instance: DocumentService, mock_rate_limiter
    ):
        user = await _create_user(db_session)
        result = await document_service_instance.list_documents(
            user_id=user.id, session=db_session
        )
        assert isinstance(result, DocumentListResult)
        assert result.documents == []
        assert result.quota_used == 0
        assert result.quota_max == settings.max_documents_per_user
        assert result.uploads_max == settings.max_uploads_per_hour

    async def test_lists_user_documents_with_image_count(
        self, db_session: AsyncSession, document_service_instance: DocumentService, mock_rate_limiter
    ):
        user = await _create_user(db_session)
        doc1 = await _create_document(db_session, user.id)
        doc2 = await _create_document(db_session, user.id)
        await _create_image(db_session, user.id, doc1.id)
        await _create_image(db_session, user.id, doc1.id)
        await _create_image(db_session, user.id, doc2.id)

        result = await document_service_instance.list_documents(
            user_id=user.id, session=db_session
        )
        assert len(result.documents) == 2
        doc1_item = next(d for d in result.documents if d.id == doc1.id)
        doc2_item = next(d for d in result.documents if d.id == doc2.id)
        assert doc1_item.image_count == 2
        assert doc2_item.image_count == 1

    async def test_excludes_other_user_documents(
        self, db_session: AsyncSession, document_service_instance: DocumentService, mock_rate_limiter
    ):
        user1 = await _create_user(db_session, "user-a")
        user2 = await _create_user(db_session, "user-b")
        await _create_document(db_session, user1.id)
        await _create_document(db_session, user2.id)

        result = await document_service_instance.list_documents(
            user_id=user1.id, session=db_session
        )
        assert len(result.documents) == 1
        assert result.documents[0].id is not None

    async def test_quota_used_reflects_document_count(
        self, db_session: AsyncSession, document_service_instance: DocumentService, mock_rate_limiter
    ):
        user = await _create_user(db_session)
        await _create_document(db_session, user.id)
        await _create_document(db_session, user.id)

        result = await document_service_instance.list_documents(
            user_id=user.id, session=db_session
        )
        assert result.quota_used == 2


class TestDeleteDocument:
    async def test_deletes_document_and_images_from_db(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        doc = await _create_document(db_session, user.id)
        await _create_image(db_session, user.id, doc.id)

        await document_service_instance.delete_document(
            document_id=doc.id, user_id=user.id, session=db_session
        )

        deleted_doc = await db_session.get(Document, doc.id)
        assert deleted_doc is None

    async def test_returns_404_for_nonexistent_document(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        with pytest.raises(DocumentServiceError) as exc_info:
            await document_service_instance.delete_document(
                document_id=uuid.uuid4(), user_id=user.id, session=db_session
            )
        assert exc_info.value.status_code == 404

    async def test_returns_403_for_other_users_document(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        owner = await _create_user(db_session, "owner")
        other = await _create_user(db_session, "other")
        doc = await _create_document(db_session, owner.id)

        with pytest.raises(DocumentServiceError) as exc_info:
            await document_service_instance.delete_document(
                document_id=doc.id, user_id=other.id, session=db_session
            )
        assert exc_info.value.status_code == 403

    async def test_returns_409_for_processing_document(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        doc = await _create_document(db_session, user.id, status="parsing")

        with pytest.raises(DocumentServiceError) as exc_info:
            await document_service_instance.delete_document(
                document_id=doc.id, user_id=user.id, session=db_session
            )
        assert exc_info.value.status_code == 409
        assert "processing" in exc_info.value.message.lower()

    async def test_deletes_qdrant_points(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        doc = await _create_document(db_session, user.id)

        await document_service_instance.delete_document(
            document_id=doc.id, user_id=user.id, session=db_session
        )

        mock_qdrant_delete.delete.assert_called_once()

    async def test_deletes_minio_objects(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        doc = await _create_document(db_session, user.id)

        await document_service_instance.delete_document(
            document_id=doc.id, user_id=user.id, session=db_session
        )

        assert mock_minio_delete.delete_objects_by_prefix.call_count == 2

    async def test_clears_chat_enabled_when_last_document_deleted(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        doc = await _create_document(db_session, user.id)

        await document_service_instance.delete_document(
            document_id=doc.id, user_id=user.id, session=db_session
        )

        mock_redis_delete.delete.assert_called_with(f"chat_enabled:{user.id}")

    async def test_preserves_chat_enabled_when_documents_remain(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        doc1 = await _create_document(db_session, user.id)
        await _create_document(db_session, user.id)

        await document_service_instance.delete_document(
            document_id=doc1.id, user_id=user.id, session=db_session
        )

        mock_redis_delete.delete.assert_not_called()


class TestDeleteAllUserData:
    async def test_deletes_all_documents(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        for _ in range(3):
            await _create_document(db_session, user.id)

        await document_service_instance.delete_all_user_data(
            user_id=user.id, session=db_session
        )

        from sqlalchemy import select
        result = await db_session.execute(
            select(Document).where(Document.user_id == user.id)
        )
        assert len(result.scalars().all()) == 0

    async def test_deletes_chat_messages(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        msg = ChatMessage(
            user_id=user.id, role="user", content="test message"
        )
        db_session.add(msg)
        await db_session.flush()

        await document_service_instance.delete_all_user_data(
            user_id=user.id, session=db_session
        )

        from sqlalchemy import select
        result = await db_session.execute(
            select(ChatMessage).where(ChatMessage.user_id == user.id)
        )
        assert len(result.scalars().all()) == 0

    async def test_clears_chat_enabled(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)

        await document_service_instance.delete_all_user_data(
            user_id=user.id, session=db_session
        )

        mock_redis_delete.delete.assert_called_with(f"chat_enabled:{user.id}")

    async def test_cleans_minio_for_all_documents(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        doc1 = await _create_document(db_session, user.id)
        doc2 = await _create_document(db_session, user.id)

        await document_service_instance.delete_all_user_data(
            user_id=user.id, session=db_session
        )

        assert mock_minio_delete.delete_objects_by_prefix.call_count == 4

    async def test_cleans_qdrant_for_all_documents(
        self,
        db_session: AsyncSession,
        document_service_instance: DocumentService,
        mock_qdrant_delete,
        mock_minio_delete,
        mock_redis_delete,
    ):
        user = await _create_user(db_session)
        await _create_document(db_session, user.id)
        await _create_document(db_session, user.id)

        await document_service_instance.delete_all_user_data(
            user_id=user.id, session=db_session
        )

        assert mock_qdrant_delete.delete.call_count == 2
