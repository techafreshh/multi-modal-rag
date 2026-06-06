import uuid
from unittest.mock import MagicMock

import pytest
from minio.error import S3Error
from sqlalchemy import select

from app.db.models import Document, User
from app.workers import tasks
from app.workers.tasks import process_pdf


@pytest.fixture(autouse=True)
def _no_backend_update_state():
    def _noop(*args, **kwargs):
        return None
    original = process_pdf.update_state
    process_pdf.update_state = _noop
    yield
    process_pdf.update_state = original


@pytest.fixture
def patched_engine(monkeypatch, sync_engine):
    monkeypatch.setattr(tasks, "_build_sync_engine", lambda: sync_engine)
    return sync_engine


@pytest.fixture
def make_document(sync_db_session):
    def _make(github_id: str = "u-1", status: str = "queued") -> Document:
        user = User(github_id=github_id, email=f"{github_id}@e.com", name="T")
        sync_db_session.add(user)
        sync_db_session.flush()
        doc = Document(
            user_id=user.id,
            filename="t.pdf",
            page_count=2,
            status=status,
            minio_path=f"temp/{user.id}/{uuid.uuid4()}/t.pdf",
        )
        sync_db_session.add(doc)
        sync_db_session.commit()
        return doc

    return _make


class TestRetryConfig:
    def test_max_retries_is_three(self):
        assert process_pdf.max_retries == 3

    def test_autoretry_for_includes_transient_errors(self):
        type_names = {t.__name__ for t in process_pdf.autoretry_for}
        assert "S3Error" in type_names
        assert "ConnectionError" in type_names
        assert "OSError" in type_names

    def test_retry_backoff_enabled(self):
        assert process_pdf.retry_backoff is True


class TestHappyPath:
    def test_marks_parsing_then_completed(
        self, celery_app, patched_engine, make_document, sync_db_session
    ):
        doc = make_document(status="queued")
        result = process_pdf.apply(args=[str(doc.id)]).get()

        assert result["status"] == "completed"
        assert result["document_id"] == str(doc.id)

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "completed"


class TestStateTransitions:
    def test_update_state_called_for_each_step(
        self, celery_app, patched_engine, make_document, monkeypatch
    ):
        calls = []

        def _record(*args, **kwargs):
            state = kwargs.get("state")
            meta = kwargs.get("meta")
            calls.append((state, meta))

        monkeypatch.setattr(process_pdf, "update_state", _record)

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        steps = [meta["step"] for _, meta in calls if meta and "step" in meta]
        assert steps[:5] == [
            "parsing",
            "parsing_pdf",
            "captioning",
            "embedding",
            "completed",
        ]


class TestFailure:
    def test_marks_failed_on_unexpected_exception(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        def _raise(*_args, **_kwargs):
            raise ValueError("boom")

        monkeypatch.setattr(tasks.time, "sleep", _raise)

        doc = make_document()
        with pytest.raises(ValueError, match="boom"):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "failed"

    def test_langfuse_error_event_emitted_on_failure(
        self,
        celery_app,
        patched_engine,
        make_document,
        sync_db_session,
        monkeypatch,
        langfuse_monitor,
    ):
        _mon, mock_client = langfuse_monitor

        def _raise(*_args, **_kwargs):
            raise ValueError("boom")

        monkeypatch.setattr(tasks.time, "sleep", _raise)

        doc = make_document()
        with pytest.raises(ValueError):
            process_pdf.apply(args=[str(doc.id)]).get()

        mock_client.create_event.assert_called_once()
        kwargs = mock_client.create_event.call_args.kwargs
        assert kwargs["name"] == "process_pdf_error"
        assert kwargs["metadata"]["exception_type"] == "ValueError"
        assert kwargs["metadata"]["status"] == "failed"
        assert kwargs["metadata"]["document_id"] == str(doc.id)

    def test_langfuse_outage_does_not_break_failure_handling(
        self,
        celery_app,
        patched_engine,
        make_document,
        sync_db_session,
        monkeypatch,
        langfuse_monitor,
    ):
        _mon, mock_client = langfuse_monitor
        mock_client.create_event.side_effect = ConnectionError("langfuse down")

        def _raise(*_args, **_kwargs):
            raise ValueError("boom")

        monkeypatch.setattr(tasks.time, "sleep", _raise)

        doc = make_document()
        with pytest.raises(ValueError):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "failed"


class TestNoLangfuse:
    def test_graceful_skip_when_keys_absent(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        from app.services.langfuse_monitor import langfuse_monitor as _mon

        _mon._ready = False
        _mon._client = None

        def _raise(*_args, **_kwargs):
            raise ValueError("boom")

        monkeypatch.setattr(tasks.time, "sleep", _raise)

        doc = make_document()
        with pytest.raises(ValueError):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "failed"


def _make_s3_error() -> S3Error:
    return S3Error(
        response=MagicMock(),
        code="NoSuchKey",
        message="missing",
        resource=None,
        request_id=None,
        host_id=None,
    )


@pytest.mark.slow
class TestAutoretry:
    def test_s3_error_does_not_immediately_mark_failed(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        def _raise_s3(*_args, **_kwargs):
            raise _make_s3_error()

        monkeypatch.setattr(tasks.time, "sleep", _raise_s3)

        doc = make_document()
        with pytest.raises(Exception):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "parsing"

    def test_s3_error_retries_three_times(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        from celery.exceptions import MaxRetriesExceededError, Retry

        def _raise_s3(*_args, **_kwargs):
            raise _make_s3_error()

        monkeypatch.setattr(tasks.time, "sleep", _raise_s3)

        original_retry = process_pdf.retry
        retry_attempts = {"n": 0}

        def _counting_retry(*args, **kwargs):
            try:
                return original_retry(*args, **kwargs)
            except MaxRetriesExceededError:
                raise
            except Retry:
                retry_attempts["n"] += 1
                raise

        monkeypatch.setattr(process_pdf, "retry", _counting_retry)

        doc = make_document()
        with pytest.raises(Exception):
            process_pdf.apply(args=[str(doc.id)]).get()

        assert retry_attempts["n"] == 3
