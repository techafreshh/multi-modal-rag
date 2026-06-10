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
from app.services.upload_status_service import (
    UploadStatusError,
    UploadStatusResult,
    UploadSummary,
    upload_status_service,
)

from .conftest import TEST_NEXTAUTH_SECRET


def _create_test_app(db_session: AsyncSession) -> FastAPI:
    from app.errors import AppError, http_exception_for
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
            from app.errors import ErrorCode
            raise PdfValidationError("File too large. Max size is 100MB.", 413, code=ErrorCode.PDF_FILE_TOO_LARGE)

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
        body = response.json()
        assert "Max size" in body["detail"]
        assert body["code"] == "PDF_FILE_TOO_LARGE"


class TestUploadPdf:
    async def test_400_when_too_many_pages(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        def _raise(*_args, **_kwargs):
            from app.errors import ErrorCode
            raise PdfValidationError(
                "Document has 24 pages. Max allowed is 10 pages.", 400,
                code=ErrorCode.PDF_TOO_MANY_PAGES,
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
        body = response.json()
        assert "Max allowed" in body["detail"]
        assert body["code"] == "PDF_TOO_MANY_PAGES"

    async def test_400_when_no_images(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        def _raise(*_args, **_kwargs):
            from app.errors import ErrorCode
            raise PdfValidationError(
                "PDF does not contain any images. This app is designed for visual manuals.",
                400,
                code=ErrorCode.PDF_NO_IMAGES,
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
        body = response.json()
        assert "does not contain any images" in body["detail"]
        assert body["code"] == "PDF_NO_IMAGES"

    async def test_400_when_invalid_pdf(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        def _raise(*_args, **_kwargs):
            from app.errors import ErrorCode
            raise PdfValidationError("Invalid PDF file.", 400, code=ErrorCode.PDF_INVALID)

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
        body = response.json()
        assert "Invalid PDF file" in body["detail"]
        assert body["code"] == "PDF_INVALID"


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
        body = response.json()
        assert "Upload limit reached" in body["detail"]
        assert body["code"] == "RATE_LIMITED"
        assert body["retry_after"] is not None
        assert body["retry_after"] > 0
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
        body = response.json()
        assert "quota" in body["detail"].lower()
        assert body["code"] == "QUOTA_EXCEEDED"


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
        body = response.json()
        assert "Failed to store upload" in body["detail"]
        assert body["code"] == "STORAGE_FAILED"


class TestUploadStatus:
    async def test_200_with_progress(self, db_session: AsyncSession, make_test_token, monkeypatch):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        user = User(github_id="u1", email="u1@e.com", name="User1")
        db_session.add(user)
        await db_session.flush()
        doc = Document(
            id=uuid.uuid4(),
            user_id=user.id,
            filename="test.pdf",
            page_count=1,
            status="parsing",
            minio_path="temp/u1/doc/test.pdf",
            task_id="task-123",
        )
        db_session.add(doc)
        await db_session.flush()
        result = UploadStatusResult(
            document_id=doc.id,
            task_id="task-123",
            filename="test.pdf",
            status="parsing",
            progress=None,
            error=None,
            created_at=doc.created_at,
        )
        async def mock_get_status(*, document_id, user_id, session):
            return result
        monkeypatch.setattr(upload_status_service, "get_status", mock_get_status)
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/upload/status/{doc.id}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "parsing"
        assert data["document_id"] == str(doc.id)

    async def test_404_when_document_not_found(self, db_session: AsyncSession, make_test_token, monkeypatch):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        async def mock_get_status(*, document_id, user_id, session):
            raise UploadStatusError("Document not found", 404)
        monkeypatch.setattr(upload_status_service, "get_status", mock_get_status)
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/upload/status/{uuid.uuid4()}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 404
        body = response.json()
        assert "not found" in body["detail"].lower()
        assert body["code"] == "DOCUMENT_NOT_FOUND"

    async def test_403_when_document_owned_by_other_user(self, db_session: AsyncSession, make_test_token, monkeypatch):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token(github_id="other")
        async def mock_get_status(*, document_id, user_id, session):
            raise UploadStatusError("Not authorized", 403)
        monkeypatch.setattr(upload_status_service, "get_status", mock_get_status)
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/upload/status/{uuid.uuid4()}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 403

    async def test_401_no_token(self, db_session: AsyncSession):
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(f"/upload/status/{uuid.uuid4()}")
        assert response.status_code in (401, 422)

    async def test_400_bad_uuid(self, db_session: AsyncSession, make_test_token):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/upload/status/not-a-uuid",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 422  # FastAPI validation error

    async def test_task_id_null_graceful(self, db_session: AsyncSession, make_test_token, monkeypatch):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        user = User(github_id="u2", email="u2@e.com", name="User2")
        db_session.add(user)
        await db_session.flush()
        doc = Document(
            id=uuid.uuid4(),
            user_id=user.id,
            filename="old.pdf",
            page_count=1,
            status="completed",
            minio_path="temp/u2/doc/old.pdf",
            task_id=None,
        )
        db_session.add(doc)
        await db_session.flush()
        result = UploadStatusResult(
            document_id=doc.id,
            task_id=None,
            filename="old.pdf",
            status="completed",
            progress=None,
            error=None,
            created_at=doc.created_at,
        )
        async def mock_get_status(*, document_id, user_id, session):
            return result
        monkeypatch.setattr(upload_status_service, "get_status", mock_get_status)
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/upload/status/{doc.id}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "completed"
        assert data["task_id"] is None


class TestUploadSummary:
    async def test_200_empty_user(self, db_session: AsyncSession, make_test_token, monkeypatch):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        summary = UploadSummary(chat_enabled=False, latest_document_id=None, latest_status=None, latest_filename=None)
        async def mock_get_summary(*, user_id, session):
            return summary
        monkeypatch.setattr(upload_status_service, "get_summary", mock_get_summary)
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/upload/summary",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["chat_enabled"] is False
        assert data["latest_document_id"] is None

    async def test_200_with_completed_doc(self, db_session: AsyncSession, make_test_token, monkeypatch):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        summary = UploadSummary(chat_enabled=True, latest_document_id="some-id", latest_status="completed", latest_filename="manual.pdf")
        async def mock_get_summary(*, user_id, session):
            return summary
        monkeypatch.setattr(upload_status_service, "get_summary", mock_get_summary)
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/upload/summary",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["chat_enabled"] is True
        assert data["latest_status"] == "completed"

    async def test_200_with_failed_doc(self, db_session: AsyncSession, make_test_token, monkeypatch):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        summary = UploadSummary(chat_enabled=False, latest_document_id="some-id", latest_status="failed", latest_filename="bad.pdf")
        async def mock_get_summary(*, user_id, session):
            return summary
        monkeypatch.setattr(upload_status_service, "get_summary", mock_get_summary)
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/upload/summary",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["latest_status"] == "failed"

    async def test_200_with_in_progress_doc(self, db_session: AsyncSession, make_test_token, monkeypatch):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()
        summary = UploadSummary(chat_enabled=False, latest_document_id="some-id", latest_status="parsing", latest_filename="in.pdf")
        async def mock_get_summary(*, user_id, session):
            return summary
        monkeypatch.setattr(upload_status_service, "get_summary", mock_get_summary)
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/upload/summary",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["latest_status"] == "parsing"

    async def test_401_no_token(self, db_session: AsyncSession):
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/upload/summary")
        assert response.status_code in (401, 422)
