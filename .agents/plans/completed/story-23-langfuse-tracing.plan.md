# Plan: STORY-23 — Integrate Langfuse Tracing for LLM and Retrieval Monitoring

## Summary

Enhance the existing `LangfuseMonitor` to provide end-to-end tracing across the full request lifecycle: chat requests (retrieval → context assembly → LLM generation), document ingestion (Docling parse → image captioning → embedding → Qdrant upsert), and error recording. Introduce proper trace/span/generation hierarchy using the Langfuse Python SDK, fix semantic mismatches (retrieval traced as generation), thread `user_id` through the call chain, and add token usage tracking for OpenRouter calls. Add `@observe` decorators for automatic nesting where practical.

## User Story

As a developer/maintainer
I want every LLM call, retrieval, and captioning job traced in Langfuse
So that I can debug quality issues and measure token costs

## Metadata

| Field | Value |
|-------|-------|
| Type | ENHANCEMENT |
| Complexity | MEDIUM |
| Systems Affected | Backend (langfuse_monitor, chat_service, image_captioner, embedder, docling_parser, tasks, chat router) |
| Jira Issue | STORY-23 |
| Blocked By | STORY-15 (Retrieval), STORY-16 (Chat SSE), STORY-17 (OpenRouter Streaming) |

---

## Current State Analysis

### What Exists Today

| Method | File | Langfuse Primitive | Issues |
|--------|------|--------------------|--------|
| `trace_retrieval()` | `langfuse_monitor.py:42` | `client.generation()` | Wrong primitive — retrieval is not an LLM generation |
| `trace_generation()` | `langfuse_monitor.py:65` | `client.generation()` | `user_id` hardcoded `"unknown"`; no token usage; no input/output |
| `record_task_error()` | `langfuse_monitor.py:93` | `client.create_event()` | Only called on failure; no success tracing |
| `record_http_error()` | `langfuse_monitor.py:118` | `client.create_event()` | Working correctly |

### What's Missing

| Gap | File:Lines | Impact |
|-----|-----------|--------|
| No end-to-end traces | `chat.py`, `tasks.py` | Each operation creates unlinked events; no way to see full request lifecycle |
| Image captioning not traced | `image_captioner.py:51-99` | Paid OpenRouter API call with zero observability |
| Embedding not traced | `embedder.py:147-163` | CPU-intensive operation with no timing/metadata |
| Docling parsing not traced | `docling_parser.py:47-94` | CPU-intensive, slow operation with no tracking |
| `user_id` not threaded to generation | `chat_service.py:244` | Always `"unknown"` — can't filter by user in Langfuse |
| No token usage tracking | `chat_service.py:243` | Can't measure costs |
| No ingestion success trace | `tasks.py:200` | Only failures are recorded |

---

## Patterns to Follow

### Naming — Service Singleton Pattern
```python
# SOURCE: backend/app/services/langfuse_monitor.py:1-6
import logging
from typing import Any
from langfuse import Langfuse
from app.config import settings
logger = logging.getLogger(__name__)
```

### Error Handling — Best-Effort Tracing
```python
# SOURCE: backend/app/services/langfuse_monitor.py:42-63
def trace_retrieval(self, query, user_id, result_count, latency_ms) -> None:
    client = self._ensure_connected()
    if client is None:
        return
    try:
        client.generation(name="retrieval", input=query, metadata={...})
    except Exception:
        logger.warning("Langfuse retrieval trace failed", exc_info=True)
```

### Error Handling — Service Error Class
```python
# SOURCE: backend/app/services/chat_service.py:33-36
class ChatServiceError(AppError):
    def __init__(self, message: str, status_code: int, code: ErrorCode = ErrorCode.UPSTREAM_FAILED) -> None:
        super().__init__(code=code, message=message, status_code=status_code)
```

### Test Pattern — Mock Client Fixture
```python
# SOURCE: backend/tests/conftest.py:245-253
@pytest.fixture
def langfuse_monitor():
    from app.services.langfuse_monitor import langfuse_monitor as _mon
    mock = MagicMock()
    _mon._client = mock
    _mon._ready = True
    yield _mon, mock
    _mon._ready = False
    _mon._client = None
```

### Test Pattern — Unit Test with MagicMock
```python
# SOURCE: backend/tests/test_langfuse_monitor.py:8-27
class TestRecordHttpError:
    def test_creates_event(self):
        monitor = LangfuseMonitor()
        mock_client = MagicMock()
        monitor._client = mock_client
        monitor._ready = True
        monitor.record_http_error(status_code=429, code="RATE_LIMITED", ...)
        mock_client.create_event.assert_called_once_with(name="http_error", metadata={...})
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/langfuse_monitor.py` | UPDATE | Add `start_trace()`, `trace_retrieval_span()`, `trace_captioning()`, `trace_parsing()`, `trace_embedding()`, `trace_ingestion()`, fix `trace_generation()` |
| `backend/app/services/chat_service.py` | UPDATE | Thread `user_id` through `stream_llm_response()`, pass token usage to `trace_generation()`, add trace context |
| `backend/app/services/image_captioner.py` | UPDATE | Add Langfuse generation tracing for each caption call |
| `backend/app/services/embedder.py` | UPDATE | Add Langfuse span tracing for `embed_texts()` and `upsert_points()` |
| `backend/app/services/docling_parser.py` | UPDATE | Add Langfuse span tracing for `parse()` |
| `backend/app/workers/tasks.py` | UPDATE | Create top-level ingestion trace, pass trace context to child operations, add success tracing |
| `backend/app/routers/chat.py` | UPDATE | Create top-level chat trace, pass trace_id/user_id to chat_service |
| `backend/tests/test_langfuse_monitor.py` | UPDATE | Add tests for all new tracing methods |
| `backend/tests/test_chat_service.py` | UPDATE | Verify trace_generation receives correct user_id and usage |
| `backend/tests/test_process_pdf.py` | UPDATE | Verify ingestion trace is created on success |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Enhance `LangfuseMonitor` with new tracing methods

- **File**: `backend/app/services/langfuse_monitor.py`
- **Action**: UPDATE
- **Implement**:
  1. Add `start_trace(name, user_id, session_id, input, metadata) -> trace_id | None` — creates a top-level `client.trace()`, returns the trace ID string
  2. Add `trace_retrieval_span(trace_id, query, user_id, result_count, latency_ms)` — creates a `client.span()` (not generation) as a child of the trace
  3. Add `trace_captioning(trace_id, model, image_path, latency_ms, caption, tokens_used, error)` — creates a `client.generation()` for each OpenRouter caption call
  4. Add `trace_parsing(trace_id, pdf_path, page_count, image_count, latency_ms, error)` — creates a `client.span()` for Docling parsing
  5. Add `trace_embedding(trace_id, text_count, latency_ms, model)` — creates a `client.span()` for embedding operations
  6. Add `trace_ingestion(trace_id, document_id, user_id, chunks_embedded, captions_embedded, latency_ms, error)` — creates/ends the top-level ingestion span
  7. Fix existing `trace_retrieval()` to be a thin wrapper that calls `trace_retrieval_span()` (for backward compat)
  8. Update `trace_generation()` to accept `user_id: str`, `prompt_tokens: int | None`, `completion_tokens: int | None` as first-class params (not buried in kwargs)
  9. All new methods follow the pattern: check `_ensure_connected()`, wrap in `try/except Exception`, log warning on failure
- **Mirror**: `backend/app/services/langfuse_monitor.py:42-63` — follow existing best-effort pattern
- **Validate**: `cd backend && python -c "from app.services.langfuse_monitor import langfuse_monitor; print('ok')"`

### Task 2: Thread `user_id` through `ChatService.stream_llm_response()`

- **File**: `backend/app/services/chat_service.py`
- **Action**: UPDATE
- **Implement**:
  1. Add `user_id: str | None = None` parameter to `stream_llm_response()`
  2. In the `finally` block (line ~243), pass `user_id=user_id or "unknown"` to `langfuse_monitor.trace_generation()`
  3. Update `retrieve_context()` to accept and pass `user_id: str` to `langfuse_monitor.trace_retrieval()` (currently passes `str(user_id)` — keep this)
  4. Update the `trace_retrieval` call in `retrieve_context()` to use the new `trace_retrieval_span()` if a trace_id is provided, else fall back to standalone `trace_retrieval()`
  5. Update `stream_llm_response()` to capture token usage from the OpenRouter streaming response (parse `usage` field from the final `[DONE]` chunk or accumulate from `choices[0]`)
- **Mirror**: `backend/app/services/chat_service.py:139-248` — follow existing method signature pattern
- **Validate**: `cd backend && python -c "from app.services.chat_service import chat_service; print('ok')"`

### Task 3: Add Langfuse tracing to `ImageCaptioner`

- **File**: `backend/app/services/image_captioner.py`
- **Action**: UPDATE
- **Implement**:
  1. Import `langfuse_monitor` at module level
  2. In `caption()`, wrap the OpenRouter API call with timing:
     - Record `start = time.monotonic()` before the HTTP call
     - Record `latency_ms = (time.monotonic() - start) * 1000` after
     - Call `langfuse_monitor.trace_captioning(model=settings.openrouter_model_captioning, image_path=image_path, latency_ms=latency_ms, caption=result, error=None)` on success
     - On `ImageCaptionerError`, call `langfuse_monitor.trace_captioning(... error=str(exc))` before re-raising
  3. Use the existing `try/except` blocks in `caption()` — add tracing in the same locations where retries are handled
- **Mirror**: `backend/app/services/chat_service.py:240-248` — follow existing trace_generation call pattern
- **Validate**: `cd backend && python -c "from app.services.image_captioner import image_captioner; print('ok')"`

### Task 4: Add Langfuse tracing to `Embedder`

- **File**: `backend/app/services/embedder.py`
- **Action**: UPDATE
- **Implement**:
  1. Import `langfuse_monitor` at module level
  2. In `embed_texts()`, wrap `model.encode()` with timing:
     - Record start time before `model.encode()`
     - Call `langfuse_monitor.trace_embedding(text_count=len(texts), latency_ms=elapsed_ms, model=settings.embedding_model)` after
  3. In `upsert_points()`, wrap `qdrant.upsert()` with timing (optional, lower priority)
  4. Follow the best-effort pattern: wrap tracing calls in `try/except Exception` so failures don't break the embedding pipeline
- **Mirror**: `backend/app/services/langfuse_monitor.py:42-63` — best-effort tracing pattern
- **Validate**: `cd backend && python -c "from app.services.embedder import embedder; print('ok')"`

### Task 5: Add Langfuse tracing to `DoclingParser`

- **File**: `backend/app/services/docling_parser.py`
- **Action**: UPDATE
- **Implement**:
  1. Import `langfuse_monitor` at module level
  2. In `parse()`, wrap `converter.convert()` with timing:
     - Record start time before `converter.convert()`
     - After parsing, call `langfuse_monitor.trace_parsing(pdf_path=str(pdf_path), page_count=len(result.page_texts), image_count=len(result.images), latency_ms=elapsed_ms, error=None)` on success
     - On `DoclingParseError`, call `langfuse_monitor.trace_parsing(... error=str(exc))` before re-raising
- **Mirror**: `backend/app/services/image_captioner.py` — follow the same try/except/tracing pattern
- **Validate**: `cd backend && python -c "from app.services.docling_parser import docling_parser; print('ok')"`

### Task 6: Add end-to-end ingestion trace in `process_pdf` task

- **File**: `backend/app/workers/tasks.py`
- **Action**: UPDATE
- **Implement**:
  1. At the start of `process_pdf()`, after fetching the document, create a top-level trace:
     ```python
     trace_id = langfuse_monitor.start_trace(
         name="process_pdf",
         user_id=str(doc.user_id),
         metadata={"document_id": document_id, "filename": doc.filename, "page_count": doc.page_count},
     )
     ```
  2. Pass `trace_id` to child tracing calls in docling, captioning, and embedding (if they accept it)
  3. At the end (after `doc.status = "completed"`), call `langfuse_monitor.trace_ingestion(trace_id=trace_id, ...)` with success metadata
  4. On failure, include `error` in the trace_ingestion call
  5. Ensure `trace_id` is `None`-safe throughout (if Langfuse is disconnected, all operations are no-ops)
- **Mirror**: `backend/app/workers/tasks.py:48-57` — follow existing task structure
- **Validate**: `cd backend && python -c "from app.workers.tasks import process_pdf; print('ok')"`

### Task 7: Add end-to-end chat trace in chat router

- **File**: `backend/app/routers/chat.py`
- **Action**: UPDATE
- **Implement**:
  1. At the start of `chat_endpoint()`, after auth check, create a top-level trace:
     ```python
     trace_id = langfuse_monitor.start_trace(
         name="chat_request",
         user_id=str(current_user.id),
         session_id=request.session_id,
         input={"message": request.message},
     )
     ```
  2. Pass `trace_id` and `user_id=str(current_user.id)` to `chat_service.retrieve_context()` and `chat_service.stream_llm_response()`
  3. Update `chat_service.retrieve_context()` signature to accept `trace_id: str | None = None`
  4. Update `chat_service.stream_llm_response()` signature to accept `trace_id: str | None = None`
  5. In the `finally` block of `event_stream()`, call `langfuse_monitor.trace_generation()` or a top-level trace end with the full response
- **Mirror**: `backend/app/routers/chat.py:82-154` — follow existing endpoint structure
- **Validate**: `cd backend && python -c "from app.routers.chat import router; print('ok')"`

### Task 8: Write tests for new `LangfuseMonitor` methods

- **File**: `backend/tests/test_langfuse_monitor.py`
- **Action**: UPDATE
- **Implement**:
  1. Add `TestStartTrace` class:
     - `test_creates_trace_with_metadata` — verify `client.trace()` called with correct args
     - `test_returns_trace_id` — verify return value is the trace ID string
     - `test_noop_when_disconnected` — verify returns `None` when not ready
     - `test_swallows_client_failure` — verify exception is caught and logged
  2. Add `TestTraceRetrievalSpan` class:
     - `test_creates_span_under_trace` — verify `client.span()` called
     - `test_includes_metadata` — verify query, result_count, latency_ms in metadata
  3. Add `TestTraceCaptioning` class:
     - `test_creates_generation` — verify `client.generation()` called with model, input, output
     - `test_records_error` — verify error field is set on failure
  4. Add `TestTraceParsing` class:
     - `test_creates_span` — verify `client.span()` called
     - `test_includes_page_and_image_counts` — verify metadata
  5. Add `TestTraceEmbedding` class:
     - `test_creates_span` — verify `client.span()` called
     - `test_includes_text_count` — verify metadata
  6. Add `TestTraceIngestion` class:
     - `test_creates_event_with_success_metadata` — verify success fields
     - `test_includes_error_on_failure` — verify error field
- **Mirror**: `backend/tests/test_langfuse_monitor.py:8-27` — follow existing test structure
- **Validate**: `cd backend && .venv/bin/pytest backend/tests/test_langfuse_monitor.py -v`

### Task 9: Update `test_chat_service.py` to verify `user_id` threading

- **File**: `backend/tests/test_chat_service.py`
- **Action**: UPDATE
- **Implement**:
  1. Add test `test_stream_llm_response_passes_user_id`:
     - Mock `_stream_sse` to yield deltas
     - Mock `langfuse_monitor.trace_generation`
     - Call `stream_llm_response()` with `user_id="user-123"`
     - Assert `trace_generation` was called with `user_id="user-123"`
  2. Add test `test_stream_llm_response_defaults_user_id_to_unknown`:
     - Call without `user_id`
     - Assert `trace_generation` called with `user_id="unknown"`
- **Mirror**: `backend/tests/test_chat_service.py:98-128` — follow existing monkeypatch pattern
- **Validate**: `cd backend && .venv/bin/pytest backend/tests/test_chat_service.py -v`

### Task 10: Update `test_process_pdf.py` to verify ingestion tracing

- **File**: `backend/tests/test_process_pdf.py`
- **Action**: UPDATE
- **Implement**:
  1. Add test `test_process_pdf_creates_ingestion_trace`:
     - Use existing fixtures (`langfuse_monitor`, `db_session`, `mock_minio_fget_object`, `mock_image_captioner`, `mock_embedder_model`, `mock_qdrant_upsert`)
     - Run `process_pdf` with a valid document
     - Assert `langfuse_monitor.start_trace` was called (or `trace_ingestion` on the mock client)
  2. Add test `test_process_pdf_records_error_on_failure`:
     - Force a failure (e.g., mock docling to raise)
     - Assert `trace_ingestion` or `record_task_error` is called with error metadata
- **Mirror**: `backend/tests/test_process_pdf.py:185-208` — follow existing assertion pattern
- **Validate**: `cd backend && .venv/bin/pytest backend/tests/test_process_pdf.py -v`

### Task 11: Run full test suite and fix any regressions

- **File**: N/A
- **Action**: RUN
- **Implement**: Run the complete test suite to ensure no regressions
- **Validate**: `cd backend && .venv/bin/pytest -v`

---

## Validation

```bash
# Type check (Python)
cd backend && python -m py_compile app/services/langfuse_monitor.py
cd backend && python -m py_compile app/services/chat_service.py
cd backend && python -m py_compile app/services/image_captioner.py
cd backend && python -m py_compile app/services/embedder.py
cd backend && python -m py_compile app/services/docling_parser.py
cd backend && python -m py_compile app/workers/tasks.py
cd backend && python -m py_compile app/routers/chat.py

# Lint
cd backend && python -m ruff check app/services/langfuse_monitor.py

# Tests
cd backend && .venv/bin/pytest tests/test_langfuse_monitor.py tests/test_chat_service.py tests/test_process_pdf.py -v

# Full suite
cd backend && .venv/bin/pytest -v
```

---

## Acceptance Criteria

- [ ] All tasks completed
- [ ] `langfuse_monitor.py` has methods: `start_trace()`, `trace_retrieval_span()`, `trace_captioning()`, `trace_parsing()`, `trace_embedding()`, `trace_ingestion()`
- [ ] Chat requests create a top-level trace with `user_id`, `session_id`, `input`
- [ ] Retrieval is traced as a `span` (not `generation`)
- [ ] Chat generation receives actual `user_id` (not `"unknown"`)
- [ ] Token usage is captured for OpenRouter generation calls
- [ ] Image captioning calls are traced with model, latency, and caption
- [ ] Docling parsing is traced with page count, image count, and latency
- [ ] Embedding is traced with text count, model, and latency
- [ ] `process_pdf` creates a top-level ingestion trace with success/failure
- [ ] All tracing is best-effort (failures don't break the pipeline)
- [ ] All new code has unit tests
- [ ] Full test suite passes (`pytest -v`)
- [ ] Follows existing patterns (singleton, best-effort, MagicMock fixtures)
