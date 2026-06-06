import uuid
from unittest.mock import MagicMock

import pytest
from minio.error import S3Error
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Document, User
from app.services.redis_client import RedisClient
from app.services.upload_service import UploadAccepted, UploadService, UploadServiceError


@pytest.fixture(autouse=True)
def _wire_rate_limiter(monkeypatch, redis_client: RedisClient):
    monkeypatch.setattr("app.services.rate_limiter.redis_client", redis_client)


@pytest.fixture
def upload_service() -> UploadService:
    return UploadService()


@pytest.fixture
def fake_async_result():
    result = MagicMock()
    result.id = "celery-task-id-abc123"
    return result


@pytest.fixture
def patched_process_pdf(monkeypatch, fake_async_result):
    delay_mock = MagicMock(return_value=fake_async_result)

    class _Stub:
        delay = delay_mock

    monkeypatch.setattr("app.workers.tasks.process_pdf", _Stub)
    return delay_mock


async def _make_user(db_session: AsyncSession, github_id: str = "u-1") -> User:
    user = User(github_id=github_id, email=f"{github_id}@e.com", name="Tester")
    db_session.add(user)
    await db_session.flush()
    return user


class TestRateLimit:
    async def test_429_when_over_hourly_limit(
        self,
        upload_service: UploadService,
        db_session: AsyncSession,
        redis_client: RedisClient,
        minio_service,
        patched_process_pdf,
    ):
        user = await _make_user(db_session)
        for _ in range(settings.max_uploads_per_hour):
            await redis_client.increment_with_ttl(f"upload_count:{user.id}", ttl=3600)

        with pytest.raises(UploadServiceError) as exc_info:
            await upload_service.accept_upload(
                session=db_session,
                user=user,
                filename="a.pdf",
                data=b"%PDF-1.4 fake",
                page_count=3,
                image_count=2,
            )
        assert exc_info.value.status_code == 429
        assert exc_info.value.retry_after is not None
        assert exc_info.value.retry_after > 0


class TestQuota:
    async def test_403_when_user_has_three_documents(
        self,
        upload_service: UploadService,
        db_session: AsyncSession,
        minio_service,
        patched_process_pdf,
    ):
        user = await _make_user(db_session)
        for i in range(settings.max_documents_per_user):
            db_session.add(
                Document(
                    user_id=user.id,
                    filename=f"existing-{i}.pdf",
                    page_count=1,
                    status="completed",
                    minio_path=f"temp/{user.id}/{i}/existing.pdf",
                )
            )
        await db_session.flush()

        with pytest.raises(UploadServiceError) as exc_info:
            await upload_service.accept_upload(
                session=db_session,
                user=user,
                filename="new.pdf",
                data=b"%PDF-1.4 fake",
                page_count=3,
                image_count=2,
            )
        assert exc_info.value.status_code == 403
        assert "quota" in exc_info.value.message.lower()

    async def test_allowed_when_user_has_two_documents(
        self,
        upload_service: UploadService,
        db_session: AsyncSession,
        minio_service,
        patched_process_pdf,
    ):
        user = await _make_user(db_session)
        for i in range(settings.max_documents_per_user - 1):
            db_session.add(
                Document(
                    user_id=user.id,
                    filename=f"existing-{i}.pdf",
                    page_count=1,
                    status="completed",
                    minio_path=f"temp/{user.id}/{i}/existing.pdf",
                )
            )
        await db_session.flush()

        result = await upload_service.accept_upload(
            session=db_session,
            user=user,
            filename="new.pdf",
            data=b"%PDF-1.4 fake",
            page_count=3,
            image_count=2,
        )
        assert isinstance(result, UploadAccepted)
        assert isinstance(result.document_id, uuid.UUID)
        assert result.task_id == "celery-task-id-abc123"


class TestMinIOSave:
    async def test_minio_upload_called_with_correct_path(
        self,
        upload_service: UploadService,
        db_session: AsyncSession,
        minio_service,
        patched_process_pdf,
    ):
        _svc, mock_client = minio_service
        user = await _make_user(db_session)
        data = b"%PDF-1.4 fake-bytes"

        result = await upload_service.accept_upload(
            session=db_session,
            user=user,
            filename="report.pdf",
            data=data,
            page_count=4,
            image_count=2,
        )

        mock_client.put_object.assert_called_once()
        kwargs = mock_client.put_object.call_args.kwargs
        assert kwargs["bucket_name"] == settings.minio_bucket_temp
        assert kwargs["object_name"] == f"temp/{user.id}/{result.document_id}/report.pdf"
        assert kwargs["length"] == len(data)

    async def test_500_when_minio_save_fails(
        self,
        upload_service: UploadService,
        db_session: AsyncSession,
        minio_service,
        patched_process_pdf,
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
        user = await _make_user(db_session)

        with pytest.raises(UploadServiceError) as exc_info:
            await upload_service.accept_upload(
                session=db_session,
                user=user,
                filename="x.pdf",
                data=b"%PDF",
                page_count=1,
                image_count=1,
            )
        assert exc_info.value.status_code == 500

        result = await db_session.execute(
            select(Document).where(Document.user_id == user.id)
        )
        doc = result.scalar_one()
        assert doc.status == "failed"


class TestCeleryEnqueue:
    async def test_process_pdf_delay_called_with_document_id_str(
        self,
        upload_service: UploadService,
        db_session: AsyncSession,
        minio_service,
        patched_process_pdf,
    ):
        user = await _make_user(db_session)
        result = await upload_service.accept_upload(
            session=db_session,
            user=user,
            filename="ok.pdf",
            data=b"%PDF",
            page_count=1,
            image_count=1,
        )
        patched_process_pdf.assert_called_once_with(str(result.document_id))

    async def test_500_when_celery_enqueue_fails(
        self,
        upload_service: UploadService,
        db_session: AsyncSession,
        minio_service,
        monkeypatch,
    ):
        _svc, mock_client = minio_service

        class _Boom:
            @staticmethod
            def delay(_):
                raise RuntimeError("broker down")

        monkeypatch.setattr("app.workers.tasks.process_pdf", _Boom)
        user = await _make_user(db_session)

        with pytest.raises(UploadServiceError) as exc_info:
            await upload_service.accept_upload(
                session=db_session,
                user=user,
                filename="fail.pdf",
                data=b"%PDF",
                page_count=1,
                image_count=1,
            )
        assert exc_info.value.status_code == 500

        mock_client.remove_object.assert_called_once()
        kwargs = mock_client.remove_object.call_args.kwargs
        assert kwargs["bucket_name"] == settings.minio_bucket_temp
        assert "fail.pdf" in kwargs["object_name"]

        result = await db_session.execute(
            select(Document).where(Document.user_id == user.id)
        )
        doc = result.scalar_one()
        assert doc.status == "failed"


class TestHappyPath:
    async def test_returns_upload_accepted_with_ids(
        self,
        upload_service: UploadService,
        db_session: AsyncSession,
        minio_service,
        patched_process_pdf,
    ):
        user = await _make_user(db_session)
        result = await upload_service.accept_upload(
            session=db_session,
            user=user,
            filename="happy.pdf",
            data=b"%PDF-1.4 ok",
            page_count=5,
            image_count=8,
        )
        assert isinstance(result.document_id, uuid.UUID)
        assert isinstance(result.task_id, str)
        assert result.task_id
        assert result.page_count == 5
        assert result.image_count == 8

        doc_lookup = await db_session.execute(
            select(Document).where(Document.id == result.document_id)
        )
        doc = doc_lookup.scalar_one()
        assert doc.status == "queued"
        assert doc.minio_path == f"temp/{user.id}/{result.document_id}/happy.pdf"
