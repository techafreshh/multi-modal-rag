import uuid

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.engine import get_session
from app.dependencies import get_current_user
from app.routers import upload
from app.services.pdf_validator import PdfValidationError, PdfValidationResult

from .conftest import TEST_NEXTAUTH_SECRET


def _create_test_app(db_session: AsyncSession) -> FastAPI:
    app = FastAPI()

    async def _mock_session():
        yield db_session

    app.dependency_overrides[get_session] = _mock_session
    app.include_router(upload.router)
    return app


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
        self, db_session: AsyncSession, make_test_token, monkeypatch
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
        assert uuid.UUID(data["task_id"], version=4)
        assert data["status"] == "queued"
        assert data["page_count"] == 5
        assert data["image_count"] == 8
        assert data["message"]
