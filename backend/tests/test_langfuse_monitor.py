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


class TestStartTrace:
    def test_creates_trace_with_metadata(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        mock_trace = MagicMock()
        mock_trace.id = "trace-abc-123"
        mock_client.trace.return_value = mock_trace
        monitor._client = mock_client
        monitor._ready = True

        result = monitor.start_trace(
            name="process_pdf",
            user_id="user-1",
            session_id="sess-1",
            input={"message": "hello"},
            metadata={"doc_id": "d1"},
        )

        mock_client.trace.assert_called_once_with(
            name="process_pdf",
            user_id="user-1",
            session_id="sess-1",
            input={"message": "hello"},
            metadata={"doc_id": "d1"},
        )
        assert result == "trace-abc-123"

    def test_returns_trace_id(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        mock_trace = MagicMock()
        mock_trace.id = "trace-xyz"
        mock_client.trace.return_value = mock_trace
        monitor._client = mock_client
        monitor._ready = True

        result = monitor.start_trace(name="test")
        assert result == "trace-xyz"

    def test_noop_when_disconnected(self):
        monitor = LangfuseMonitor()
        monitor._ready = False

        result = monitor.start_trace(name="test")
        assert result is None

    def test_swallows_client_failure(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        mock_client.trace.side_effect = RuntimeError("langfuse down")
        monitor._client = mock_client
        monitor._ready = True

        result = monitor.start_trace(name="test")
        assert result is None


class TestTraceRetrievalSpan:
    def test_creates_span_under_trace(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_retrieval_span(
            trace_id="trace-1",
            query="how to assemble",
            user_id="user-1",
            result_count=5,
            latency_ms=123.4,
        )

        mock_client.span.assert_called_once_with(
            name="retrieval",
            trace_id="trace-1",
            input="how to assemble",
            metadata={
                "user_id": "user-1",
                "result_count": 5,
                "latency_ms": 123.4,
            },
        )

    def test_includes_metadata(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_retrieval_span(
            trace_id=None,
            query="test query",
            user_id="u-2",
            result_count=3,
            latency_ms=50.0,
        )

        call_kwargs = mock_client.span.call_args.kwargs
        assert call_kwargs["metadata"]["result_count"] == 3
        assert call_kwargs["metadata"]["latency_ms"] == 50.0

    def test_noop_when_disconnected(self):
        monitor = LangfuseMonitor()
        monitor._ready = False

        monitor.trace_retrieval_span(
            trace_id=None, query="q", user_id="u", result_count=0, latency_ms=0
        )

    def test_swallows_client_failure(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        mock_client.span.side_effect = RuntimeError("down")
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_retrieval_span(
            trace_id=None, query="q", user_id="u", result_count=0, latency_ms=0
        )


class TestTraceCaptioning:
    def test_creates_generation(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_captioning(
            model="qwen/vl",
            image_path="/tmp/img.png",
            latency_ms=500.0,
            caption="a diagram",
        )

        mock_client.generation.assert_called_once_with(
            name="image_captioning",
            trace_id=None,
            model="qwen/vl",
            input={"image_path": "/tmp/img.png"},
            output={"caption": "a diagram"},
            usage=None,
            metadata={"latency_ms": 500.0},
            error=None,
        )

    def test_records_error(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_captioning(
            model="qwen/vl",
            image_path="/tmp/img.png",
            latency_ms=100.0,
            error="timeout",
        )

        call_kwargs = mock_client.generation.call_args.kwargs
        assert call_kwargs["error"] == "timeout"
        assert call_kwargs["output"] is None

    def test_includes_trace_id(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_captioning(
            model="qwen/vl",
            image_path="/tmp/img.png",
            latency_ms=100.0,
            trace_id="trace-abc",
        )

        assert mock_client.generation.call_args.kwargs["trace_id"] == "trace-abc"

    def test_noop_when_disconnected(self):
        monitor = LangfuseMonitor()
        monitor._ready = False

        monitor.trace_captioning(model="m", image_path="p", latency_ms=0)

    def test_swallows_client_failure(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        mock_client.generation.side_effect = RuntimeError("down")
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_captioning(model="m", image_path="p", latency_ms=0)


class TestTraceParsing:
    def test_creates_span(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_parsing(
            pdf_path="/tmp/doc.pdf",
            page_count=5,
            image_count=3,
            latency_ms=2000.0,
        )

        mock_client.span.assert_called_once_with(
            name="docling_parsing",
            trace_id=None,
            input={"pdf_path": "/tmp/doc.pdf"},
            metadata={
                "page_count": 5,
                "image_count": 3,
                "latency_ms": 2000.0,
            },
            error=None,
        )

    def test_includes_page_and_image_counts(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_parsing(pdf_path="p", page_count=10, image_count=7, latency_ms=100.0)

        call_kwargs = mock_client.span.call_args.kwargs
        assert call_kwargs["metadata"]["page_count"] == 10
        assert call_kwargs["metadata"]["image_count"] == 7

    def test_records_error(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_parsing(pdf_path="p", error="corrupt pdf")

        assert mock_client.span.call_args.kwargs["error"] == "corrupt pdf"

    def test_noop_when_disconnected(self):
        monitor = LangfuseMonitor()
        monitor._ready = False

        monitor.trace_parsing(pdf_path="p")

    def test_swallows_client_failure(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        mock_client.span.side_effect = RuntimeError("down")
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_parsing(pdf_path="p")


class TestTraceEmbedding:
    def test_creates_span(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_embedding(
            text_count=42,
            latency_ms=300.0,
            model="nomic-embed",
        )

        mock_client.span.assert_called_once_with(
            name="embedding",
            trace_id=None,
            metadata={
                "text_count": 42,
                "model": "nomic-embed",
                "latency_ms": 300.0,
            },
        )

    def test_includes_text_count(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_embedding(text_count=100, latency_ms=50.0, model="m")

        assert mock_client.span.call_args.kwargs["metadata"]["text_count"] == 100

    def test_noop_when_disconnected(self):
        monitor = LangfuseMonitor()
        monitor._ready = False

        monitor.trace_embedding(text_count=0, latency_ms=0, model="m")

    def test_swallows_client_failure(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        mock_client.span.side_effect = RuntimeError("down")
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_embedding(text_count=0, latency_ms=0, model="m")


class TestTraceIngestion:
    def test_creates_event_with_success_metadata(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_ingestion(
            document_id="doc-1",
            user_id="user-1",
            chunks_embedded=10,
            captions_embedded=3,
            latency_ms=5000.0,
        )

        mock_client.span.assert_called_once_with(
            name="ingestion",
            trace_id=None,
            metadata={
                "document_id": "doc-1",
                "user_id": "user-1",
                "chunks_embedded": 10,
                "captions_embedded": 3,
                "latency_ms": 5000.0,
                "status": "completed",
            },
            error=None,
        )

    def test_includes_error_on_failure(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_ingestion(
            document_id="doc-1",
            user_id="user-1",
            chunks_embedded=0,
            captions_embedded=0,
            latency_ms=100.0,
            error="parsing failed",
        )

        call_kwargs = mock_client.span.call_args.kwargs
        assert call_kwargs["error"] == "parsing failed"
        assert call_kwargs["metadata"]["status"] == "failed"

    def test_noop_when_disconnected(self):
        monitor = LangfuseMonitor()
        monitor._ready = False

        monitor.trace_ingestion(
            document_id="d", user_id="u", chunks_embedded=0,
            captions_embedded=0, latency_ms=0,
        )

    def test_swallows_client_failure(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        mock_client.span.side_effect = RuntimeError("down")
        monitor._client = mock_client
        monitor._ready = True

        monitor.trace_ingestion(
            document_id="d", user_id="u", chunks_embedded=0,
            captions_embedded=0, latency_ms=0,
        )
