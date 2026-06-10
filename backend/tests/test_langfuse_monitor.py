from unittest.mock import MagicMock

from app.services.langfuse_monitor import LangfuseMonitor


class TestRecordHttpError:
    def test_creates_event(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.record_http_error(
            status_code=429,
            code="RATE_LIMITED",
            message="rate limited",
            path="/upload",
            user_id="123",
        )

        mock_client.create_event.assert_called_once_with(
            name="http_error",
            metadata={
                "status_code": 429,
                "code": "RATE_LIMITED",
                "message": "rate limited",
                "path": "/upload",
                "user_id": "123",
            },
        )

    def test_omits_user_id_when_none(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.record_http_error(
            status_code=400,
            code="PDF_INVALID",
            message="bad pdf",
            path="/upload",
            user_id=None,
        )

        call_kwargs = mock_client.create_event.call_args
        assert "user_id" not in call_kwargs.kwargs["metadata"]

    def test_swallows_client_failure(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        mock_client.create_event.side_effect = RuntimeError("langfuse down")
        monitor._client = mock_client
        monitor._ready = True

        monitor.record_http_error(
            status_code=500,
            code="STORAGE_FAILED",
            message="storage error",
            path="/upload",
        )

    def test_noop_when_disconnected(self):
        monitor = LangfuseMonitor()
        monitor._ready = False

        monitor.record_http_error(
            status_code=500,
            code="STORAGE_FAILED",
            message="storage error",
            path="/upload",
        )
