import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document, User
from app.services.upload_status_service import (
    UploadStatusError,
    UploadStatusService,
    UploadSummary,
)


@pytest.fixture
def status_service() -> UploadStatusService:
    return UploadStatusService()


async def _make_user(db_session: AsyncSession, github_id: str = "u-1") -> User:
    user = User(github_id=github_id, email=f"{github_id}@e.com", name="Tester")
    db_session.add(user)
    await db_session.flush()
    return user


async def _make_document(
    db_session: AsyncSession,
    user: User,
    *,
    status: str = "queued",
    task_id: str | None = None,
    filename: str = "test.pdf",
) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        user_id=user.id,
        filename=filename,
        page_count=1,
        status=status,
        minio_path=f"temp/{user.id}/{uuid.uuid4()}/{filename}",
        task_id=task_id,
    )
    db_session.add(doc)
    await db_session.flush()
    return doc


class TestAuth:
    async def test_404_when_document_not_found(self, db_session: AsyncSession, status_service: UploadStatusService):
        user = await _make_user(db_session)
        with pytest.raises(UploadStatusError) as exc_info:
            await status_service.get_status(
                document_id=uuid.uuid4(),
                user_id=user.id,
                session=db_session,
            )
        assert exc_info.value.status_code == 404
        assert "not found" in exc_info.value.message.lower()


class TestOwnership:
    async def test_403_when_document_owned_by_other_user(self, db_session: AsyncSession, status_service: UploadStatusService):
        user = await _make_user(db_session, github_id="owner")
        other_user = await _make_user(db_session, github_id="other")
        doc = await _make_document(db_session, user, status="completed")
        with pytest.raises(UploadStatusError) as exc_info:
            await status_service.get_status(
                document_id=doc.id,
                user_id=other_user.id,
                session=db_session,
            )
        assert exc_info.value.status_code == 403
        assert "not authorized" in exc_info.value.message.lower()


class TestStatusMerging:
    async def test_queued_pending(self, db_session: AsyncSession, status_service: UploadStatusService, mock_celery_result_backend):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, task_id="task-1")
        mock_celery_result_backend["task-1"] = {"status": "PENDING", "info": None}
        result = await status_service.get_status(
            document_id=doc.id,
            user_id=user.id,
            session=db_session,
        )
        assert result.status == "queued"
        assert result.progress is None
        assert result.error is None

    async def test_progress_captioning_images(self, db_session: AsyncSession, status_service: UploadStatusService, mock_celery_result_backend):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, task_id="task-2")
        mock_celery_result_backend["task-2"] = {
            "status": "PROGRESS",
            "info": {
                "step": "captioning_images",
                "current": 3,
                "total": 5,
                "image_count": 4,
                "captioned": 2,
            },
        }
        result = await status_service.get_status(
            document_id=doc.id,
            user_id=user.id,
            session=db_session,
        )
        assert result.status == "captioning_images"
        assert result.progress is not None
        assert result.progress.current == 3
        assert result.progress.total == 5
        assert result.progress.details["captioned"] == 2
        assert result.progress.details["image_count"] == 4
        assert result.error is None

    async def test_retry(self, db_session: AsyncSession, status_service: UploadStatusService, mock_celery_result_backend):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, task_id="task-3")
        mock_celery_result_backend["task-3"] = {
            "status": "RETRY",
            "info": {"step": "retrying", "error": "transient"},
        }
        result = await status_service.get_status(
            document_id=doc.id,
            user_id=user.id,
            session=db_session,
        )
        assert result.status == "retrying"
        assert result.error == "transient"
        assert result.progress is None

    async def test_failure(self, db_session: AsyncSession, status_service: UploadStatusService, mock_celery_result_backend):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, task_id="task-4")
        mock_celery_result_backend["task-4"] = {
            "status": "FAILURE",
            "info": "Docling crashed",
        }
        result = await status_service.get_status(
            document_id=doc.id,
            user_id=user.id,
            session=db_session,
        )
        assert result.status == "failed"
        assert result.error == "Docling crashed"
        assert result.progress is None

    async def test_success(self, db_session: AsyncSession, status_service: UploadStatusService, mock_celery_result_backend):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, task_id="task-5", status="completed")
        mock_celery_result_backend["task-5"] = {"status": "SUCCESS", "info": None}
        result = await status_service.get_status(
            document_id=doc.id,
            user_id=user.id,
            session=db_session,
        )
        assert result.status == "completed"
        assert result.progress is None
        assert result.error is None

    async def test_pending_with_terminal_doc(self, db_session: AsyncSession, status_service: UploadStatusService, mock_celery_result_backend):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, task_id="task-6", status="completed")
        mock_celery_result_backend["task-6"] = {"status": "PENDING", "info": None}
        result = await status_service.get_status(
            document_id=doc.id,
            user_id=user.id,
            session=db_session,
        )
        assert result.status == "completed"

    async def test_task_id_null(self, db_session: AsyncSession, status_service: UploadStatusService, mock_celery_result_backend):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, task_id=None, status="completed")
        result = await status_service.get_status(
            document_id=doc.id,
            user_id=user.id,
            session=db_session,
        )
        assert result.status == "completed"
        assert result.task_id is None
        assert result.progress is None


class TestResultModel:
    async def test_filename_task_id_created_at_populated(self, db_session: AsyncSession, status_service: UploadStatusService, mock_celery_result_backend):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, task_id="task-7", filename="manual.pdf")
        mock_celery_result_backend["task-7"] = {"status": "PENDING", "info": None}
        result = await status_service.get_status(
            document_id=doc.id,
            user_id=user.id,
            session=db_session,
        )
        assert result.filename == "manual.pdf"
        assert result.task_id == "task-7"
        assert result.created_at == doc.created_at


class TestUploadSummary:
    async def test_empty_user(self, db_session: AsyncSession, status_service: UploadStatusService):
        user = await _make_user(db_session)
        with patch("app.services.upload_status_service.redis_client.exists", new_callable=AsyncMock, return_value=False):
            summary = await status_service.get_summary(user_id=user.id, session=db_session)
        assert summary.chat_enabled is False
        assert summary.latest_document_id is None
        assert summary.latest_status is None
        assert summary.latest_filename is None

    async def test_with_completed_doc(self, db_session: AsyncSession, status_service: UploadStatusService):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, status="completed")
        with patch("app.services.upload_status_service.redis_client.exists", new_callable=AsyncMock, return_value=True):
            summary = await status_service.get_summary(user_id=user.id, session=db_session)
        assert summary.chat_enabled is True
        assert summary.latest_document_id == str(doc.id)
        assert summary.latest_status == "completed"
        assert summary.latest_filename == "test.pdf"

    async def test_with_failed_doc(self, db_session: AsyncSession, status_service: UploadStatusService):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, status="failed")
        with patch("app.services.upload_status_service.redis_client.exists", new_callable=AsyncMock, return_value=False):
            summary = await status_service.get_summary(user_id=user.id, session=db_session)
        assert summary.chat_enabled is False
        assert summary.latest_status == "failed"

    async def test_with_in_progress_doc(self, db_session: AsyncSession, status_service: UploadStatusService):
        user = await _make_user(db_session)
        doc = await _make_document(db_session, user, status="parsing")
        with patch("app.services.upload_status_service.redis_client.exists", new_callable=AsyncMock, return_value=False):
            summary = await status_service.get_summary(user_id=user.id, session=db_session)
        assert summary.latest_status == "parsing"

    async def test_401_no_token(self, db_session: AsyncSession, status_service: UploadStatusService):
        # This test is for router level, not service. We'll skip for now.
        pass