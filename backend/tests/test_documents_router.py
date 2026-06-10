import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.engine import get_session
from app.db.models import Document, User
from app.routers import documents
from app.services.document_service import DocumentServiceError, DocumentListResult

from .conftest import TEST_NEXTAUTH_SECRET


def _create_test_app(db_session: AsyncSession) -> FastAPI:
    from app.errors import AppError
    from fastapi.responses import JSONResponse

    app = FastAPI()

    async def _mock_session():
        yield db_session

    @app.exception_handler(AppError)
    async def _app_error_handler(request, exc: AppError):
        body = {
            "detail": exc.message,
            "code": exc.code.value,
            "retry_after": exc.retry_after,
        }
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else {}
        return JSONResponse(status_code=exc.status_code, content=body, headers=headers)

    app.dependency_overrides[get_session] = _mock_session
    app.include_router(documents.router)
    return app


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


class TestGetDocuments:
    async def test_200_returns_documents_list(
        self, db_session: AsyncSession, make_test_token, monkeypatch, redis_client
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        user = await _create_user(db_session, github_id="12345")
        await _create_document(db_session, user.id)
        await _create_document(db_session, user.id)

        monkeypatch.setattr(
            "app.services.rate_limiter.redis_client", redis_client
        )
        monkeypatch.setattr(
            "app.services.document_service.rate_limiter",
            MagicMock(get_count=AsyncMock(return_value=2)),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/documents",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        data = response.json()
        assert "documents" in data
        assert len(data["documents"]) == 2
        assert data["quota_used"] == 2
        assert data["quota_max"] == settings.max_documents_per_user

    async def test_200_empty_list(
        self, db_session: AsyncSession, make_test_token, monkeypatch, redis_client
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        user = await _create_user(db_session, github_id="12345")

        monkeypatch.setattr(
            "app.services.rate_limiter.redis_client", redis_client
        )
        monkeypatch.setattr(
            "app.services.document_service.rate_limiter",
            MagicMock(get_count=AsyncMock(return_value=0)),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/documents",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["documents"] == []
        assert data["quota_used"] == 0

    async def test_401_without_token(self, db_session: AsyncSession):
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/documents")
        assert response.status_code in (401, 422)

    async def test_401_with_invalid_token(self, db_session: AsyncSession):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/documents",
                headers={"Authorization": "Bearer invalid-token-here"},
            )
        assert response.status_code == 401


class TestDeleteDocument:
    async def test_204_deletes_document(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        user = await _create_user(db_session, github_id="12345")
        doc = await _create_document(db_session, user.id)

        monkeypatch.setattr(
            "app.services.document_service.qdrant_client",
            MagicMock(get_client=MagicMock(return_value=AsyncMock(delete=AsyncMock()))),
        )
        monkeypatch.setattr(
            "app.services.document_service.minio_service",
            MagicMock(delete_objects_by_prefix=MagicMock(return_value=0)),
        )
        monkeypatch.setattr(
            "app.services.document_service.redis_client",
            MagicMock(delete=AsyncMock(return_value=True)),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.delete(
                f"/documents/{doc.id}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 204
        deleted_doc = await db_session.get(Document, doc.id)
        assert deleted_doc is None

    async def test_404_nonexistent(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        user = await _create_user(db_session, github_id="12345")

        monkeypatch.setattr(
            "app.services.document_service.qdrant_client",
            MagicMock(get_client=MagicMock(return_value=AsyncMock(delete=AsyncMock()))),
        )
        monkeypatch.setattr(
            "app.services.document_service.minio_service",
            MagicMock(delete_objects_by_prefix=MagicMock(return_value=0)),
        )
        monkeypatch.setattr(
            "app.services.document_service.redis_client",
            MagicMock(delete=AsyncMock(return_value=True)),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.delete(
                f"/documents/{uuid.uuid4()}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 404

    async def test_403_other_users_document(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        owner = await _create_user(db_session, "owner")
        doc = await _create_document(db_session, owner.id)
        token = make_test_token(github_id="other")

        monkeypatch.setattr(
            "app.services.document_service.qdrant_client",
            MagicMock(get_client=MagicMock(return_value=AsyncMock(delete=AsyncMock()))),
        )
        monkeypatch.setattr(
            "app.services.document_service.minio_service",
            MagicMock(delete_objects_by_prefix=MagicMock(return_value=0)),
        )
        monkeypatch.setattr(
            "app.services.document_service.redis_client",
            MagicMock(delete=AsyncMock(return_value=True)),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.delete(
                f"/documents/{doc.id}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 403

    async def test_401_without_token(self, db_session: AsyncSession):
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.delete(f"/documents/{uuid.uuid4()}")
        assert response.status_code in (401, 422)


class TestCleanupAll:
    async def test_204_deletes_all_user_data(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        user = await _create_user(db_session, github_id="12345")
        await _create_document(db_session, user.id)
        await _create_document(db_session, user.id)

        monkeypatch.setattr(
            "app.services.document_service.qdrant_client",
            MagicMock(get_client=MagicMock(return_value=AsyncMock(delete=AsyncMock()))),
        )
        monkeypatch.setattr(
            "app.services.document_service.minio_service",
            MagicMock(delete_objects_by_prefix=MagicMock(return_value=0)),
        )
        monkeypatch.setattr(
            "app.services.document_service.redis_client",
            MagicMock(delete=AsyncMock(return_value=True)),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/cleanup/all",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 204

        from sqlalchemy import select
        result = await db_session.execute(
            select(Document).where(Document.user_id == user.id)
        )
        assert len(result.scalars().all()) == 0

    async def test_401_without_token(self, db_session: AsyncSession):
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/cleanup/all")
        assert response.status_code in (401, 422)

    async def test_only_affects_current_user(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        user1 = await _create_user(db_session, "user-a")
        user2 = await _create_user(db_session, "user-b")
        doc1 = await _create_document(db_session, user1.id)
        doc2 = await _create_document(db_session, user2.id)

        token = make_test_token(github_id="user-a")

        monkeypatch.setattr(
            "app.services.document_service.qdrant_client",
            MagicMock(get_client=MagicMock(return_value=AsyncMock(delete=AsyncMock()))),
        )
        monkeypatch.setattr(
            "app.services.document_service.minio_service",
            MagicMock(delete_objects_by_prefix=MagicMock(return_value=0)),
        )
        monkeypatch.setattr(
            "app.services.document_service.redis_client",
            MagicMock(delete=AsyncMock(return_value=True)),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/cleanup/all",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 204

        from sqlalchemy import select
        result1 = await db_session.execute(
            select(Document).where(Document.user_id == user1.id)
        )
        assert len(result1.scalars().all()) == 0

        result2 = await db_session.execute(
            select(Document).where(Document.user_id == user2.id)
        )
        assert len(result2.scalars().all()) == 1
