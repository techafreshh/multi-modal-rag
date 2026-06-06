import uuid
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from minio.error import S3Error
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.engine import get_session
from app.db.models import Document, User
from app.routers import upload
from app.services.pdf_validator import PdfValidationError, PdfValidationResult
from app.services.redis_client import RedisClient

from .conftest import TEST_NEXTAUTH_SECRET


def _create_test_app(db_session: AsyncSession) -> FastAPI:
    app = FastAPI()

    async def _mock_session():
        yield db_session

    app.dependency_overrides[get_session] = _mock_session
    app.include_router(upload.router)
    return app


@pytest.fixture
def stub_process_pdf(monkeypatch):
    async_result = MagicMock()
    async_result.id = "celery-task-id-xyz"

    class _Stub:
        delay = MagicMock(return_value=async_result)

    monkeypatch.setattr("app.workers.tasks.process_pdf", _Stub)
    return _Stub.delay


@pytest.fixture
def patched_rate_limiter(monkeypatch, redis_client: RedisClient) -> RedisClient:
    monkeypatch.setattr("app.services.rate_limiter.redis_client", redis_client)
    return redis_client


class TestUploadAuth:
    async def test_missing_header_raises_401_or_422(self, db_session: AsyncSession):
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                files={"file": ("test.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code in (401, 422)

    async def test_invalid_token_raises_401(self, db_session: AsyncSession):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": "Bearer invalid-token-here"},
                files={"file": ("test.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 401


class TestUploadSize:
    async def test_413_when_file_exceeds_size_limit(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        def _raise(*_args, **_kwargs):
            raise PdfValidationError("File too large. Max size is 100MB.", 413)

        monkeypatch.setattr(upload.pdf_validator, "validate_size", _raise)

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("test.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 413
        assert "Max size" in response.json()["detail"]


class TestUploadPdf:
    async def test_400_when_too_many_pages(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        def _raise(*_args, **_kwargs):
            raise PdfValidationError(
                "Document has 24 pages. Max allowed is 10 pages.", 400
            )

        monkeypatch.setattr(upload.pdf_validator, "validate", _raise)

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("test.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 400
        assert "Max allowed" in response.json()["detail"]

    async def test_400_when_no_images(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        def _raise(*_args, **_kwargs):
            raise PdfValidationError(
                "PDF does not contain any images. This app is designed for visual manuals.",
                400,
            )

        monkeypatch.setattr(upload.pdf_validator, "validate", _raise)

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("test.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 400
        assert "does not contain any images" in response.json()["detail"]

    async def test_400_when_invalid_pdf(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        def _raise(*_args, **_kwargs):
            raise PdfValidationError("Invalid PDF file.", 400)

        monkeypatch.setattr(upload.pdf_validator, "validate", _raise)

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("test.pdf", b"not a pdf", "application/pdf")},
            )
        assert response.status_code == 400
        assert "Invalid PDF file" in response.json()["detail"]


class TestUploadSuccess:
    async def test_returns_task_id_and_status_on_valid_upload(
        self,
        db_session: AsyncSession,
        make_test_token,
        monkeypatch,
        patched_rate_limiter,
        minio_service,
        stub_process_pdf,
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        monkeypatch.setattr(upload.pdf_validator, "validate_size", lambda *_a, **_k: None)
        monkeypatch.setattr(
            upload.pdf_validator,
            "validate",
            lambda *_a, **_k: PdfValidationResult(page_count=5, image_count=8),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("test.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["task_id"] == "celery-task-id-xyz"
        assert data["status"] == "queued"
        assert data["page_count"] == 5
        assert data["image_count"] == 8
        assert data["message"]


class TestUploadDocumentId:
    async def test_200_response_includes_document_id_and_task_id(
        self,
        db_session: AsyncSession,
        make_test_token,
        monkeypatch,
        patched_rate_limiter,
        minio_service,
        stub_process_pdf,
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        monkeypatch.setattr(upload.pdf_validator, "validate_size", lambda *_a, **_k: None)
        monkeypatch.setattr(
            upload.pdf_validator,
            "validate",
            lambda *_a, **_k: PdfValidationResult(page_count=3, image_count=4),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("doc.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 200
        data = response.json()
        assert "document_id" in data
        assert uuid.UUID(data["document_id"])
        assert isinstance(data["task_id"], str)
        assert data["task_id"]


class TestUploadRateLimit:
    async def test_429_when_over_hourly_limit(
        self,
        db_session: AsyncSession,
        make_test_token,
        monkeypatch,
        patched_rate_limiter: RedisClient,
        minio_service,
        stub_process_pdf,
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token(github_id="rate-user")

        monkeypatch.setattr(upload.pdf_validator, "validate_size", lambda *_a, **_k: None)
        monkeypatch.setattr(
            upload.pdf_validator,
            "validate",
            lambda *_a, **_k: PdfValidationResult(page_count=2, image_count=1),
        )

        user = User(github_id="rate-user", email="r@e.com", name="R")
        db_session.add(user)
        await db_session.commit()

        for _ in range(settings.max_uploads_per_hour):
            await patched_rate_limiter.increment_with_ttl(
                f"upload_count:{user.id}", ttl=3600
            )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("a.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 429
        assert "Upload limit reached" in response.json()["detail"]
        assert response.headers.get("Retry-After")
        assert int(response.headers["Retry-After"]) > 0


class TestUploadQuota:
    async def test_403_when_user_has_three_documents(
        self,
        db_session: AsyncSession,
        make_test_token,
        monkeypatch,
        patched_rate_limiter,
        minio_service,
        stub_process_pdf,
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token(github_id="quota-user")

        monkeypatch.setattr(upload.pdf_validator, "validate_size", lambda *_a, **_k: None)
        monkeypatch.setattr(
            upload.pdf_validator,
            "validate",
            lambda *_a, **_k: PdfValidationResult(page_count=2, image_count=1),
        )

        user = User(github_id="quota-user", email="q@e.com", name="Q")
        db_session.add(user)
        await db_session.flush()
        for i in range(settings.max_documents_per_user):
            db_session.add(
                Document(
                    user_id=user.id,
                    filename=f"e-{i}.pdf",
                    page_count=1,
                    status="completed",
                    minio_path=f"temp/{user.id}/{i}/e.pdf",
                )
            )
        await db_session.commit()

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("over.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 403
        assert "quota" in response.json()["detail"].lower()


class TestUploadMinioFailure:
    async def test_500_when_minio_save_fails(
        self,
        db_session: AsyncSession,
        make_test_token,
        monkeypatch,
        patched_rate_limiter,
        minio_service,
        stub_process_pdf,
    ):
        _svc, mock_client = minio_service
        mock_response = MagicMock()
        mock_client.put_object.side_effect = S3Error(
            response=mock_response,
            code="AccessDenied",
            message="denied",
            resource=None,
            request_id=None,
            host_id=None,
        )

        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token(github_id="fail-user")

        monkeypatch.setattr(upload.pdf_validator, "validate_size", lambda *_a, **_k: None)
        monkeypatch.setattr(
            upload.pdf_validator,
            "validate",
            lambda *_a, **_k: PdfValidationResult(page_count=2, image_count=1),
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("fail.pdf", b"%PDF-1.4 fake", "application/pdf")},
            )
        assert response.status_code == 500
        assert "Failed to store upload" in response.json()["detail"]
