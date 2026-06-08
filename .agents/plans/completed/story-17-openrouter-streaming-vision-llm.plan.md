# Plan: Integrate OpenRouter Streaming with Vision LLM (STORY-17)

## Summary

The core OpenRouter streaming with vision LLM support is already implemented in `chat_service.py:88-158`. This story focuses on three hardening gaps: (1) adding Langfuse tracing for LLM generation calls so every chat interaction is observable, (2) adding a retry mechanism for transient OpenRouter errors during streaming, and (3) adding dedicated unit tests for `stream_llm_response` to verify multimodal message construction, SSE parsing, error handling, and retry behavior.

## User Story

As a user, I want the chat to use a vision-capable LLM so that it can reason over both text and retrieved images from my manual.

## Metadata

| Field | Value |
|-------|-------|
| Type | ENHANCEMENT |
| Complexity | MEDIUM |
| Systems Affected | `chat_service.py`, `langfuse_monitor.py`, `test_chat_service.py` |
| Jira Issue | STORY-17 |

---

## Current State Analysis

### What Already Works

- `chat_service.py:88-158` — `stream_llm_response()` constructs multimodal messages with `text` and `image_url` content blocks, streams via `httpx.AsyncClient`, parses SSE `data:` lines
- `chat_service.py:49-86` — `assemble_context()` splits results into text/image types, formats context with page numbers
- `routers/chat.py:81-155` — SSE endpoint with `StreamingResponse`, error events, message persistence
- `tests/test_chat_router.py` — Tests for auth, guard, streaming format, tool calls, persistence, error events

### What's Missing

1. **Langfuse tracing** — No `trace_generation()` or `trace_retrieval()` methods in `langfuse_monitor.py`. Chat LLM calls are unmonitored.
2. **Retry for transient errors** — `image_captioner.py` has 3-retry with exponential backoff; `stream_llm_response` has none. If OpenRouter returns 429/5xx mid-stream, it fails immediately.
3. **Dedicated `stream_llm_response` tests** — Current tests mock the entire method. No tests verify the actual message construction, SSE parsing logic, or retry behavior.

---

## Patterns to Follow

### Error Handling (Service Exception Pattern)
```python
# SOURCE: backend/app/services/chat_service.py:25-29
class ChatServiceError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
```

### Retry with Exponential Backoff
```python
# SOURCE: backend/app/services/image_captioner.py:62-96
MAX_RETRIES = 3
INITIAL_BACKOFF_SECONDS = 1.0
BACKOFF_FACTOR = 2.0

for attempt in range(1, MAX_RETRIES + 1):
    try:
        # ... call API ...
        if response.status_code >= 500 or response.status_code in (408, 429):
            # transient — retry
            last_exc = ...
        else:
            response.raise_for_status()
            return result
    except httpx.TransportError as exc:
        last_exc = ...
    if attempt < MAX_RETRIES:
        time.sleep(INITIAL_BACKOFF_SECONDS * (BACKOFF_FACTOR ** (attempt - 1)))
```

### Langfuse Event Recording
```python
# SOURCE: backend/app/services/langfuse_monitor.py:42-65
def record_task_error(self, task_name, document_id, exc, *, metadata=None):
    client = self._ensure_connected()
    if client is None:
        return
    try:
        client.create_event(name=f"{task_name}_error", metadata=payload)
    except Exception:
        logger.warning("Langfuse error event failed", exc_info=True)
```

### Test Fixtures (monkeypatch pattern)
```python
# SOURCE: backend/tests/test_chat_router.py:69-75
@pytest.fixture
def mock_stream_llm_response(monkeypatch):
    async def _stream(*args, **kwargs):
        yield "Hello "
        yield "world!"
    monkeypatch.setattr(chat.chat_service, "stream_llm_response", _stream)
```

### Test Async Streaming
```python
# SOURCE: backend/tests/test_chat_router.py:183-201
async with client.stream("POST", "/chat", ...) as response:
    assert response.status_code == 200
    chunks = []
    async for chunk in response.aiter_text():
        chunks.append(chunk)
    full_text = "".join(chunks)
    assert "event: text_message_chunk" in full_text
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/langfuse_monitor.py` | UPDATE | Add `trace_generation()` and `trace_retrieval()` methods for chat observability |
| `backend/app/services/chat_service.py` | UPDATE | Add retry logic for transient OpenRouter errors in `stream_llm_response`, integrate Langfuse tracing |
| `backend/tests/test_chat_service.py` | CREATE | Dedicated unit tests for `stream_llm_response`, `assemble_context`, and `check_chat_enabled` |

---

## Tasks

### Task 1: Add Langfuse Generation and Retrieval Tracing Methods

- **File**: `backend/app/services/langfuse_monitor.py`
- **Action**: UPDATE
- **Implement**: Add two new methods to `LangfuseMonitor`:
  - `trace_retrieval(query, user_id, result_count, latency_ms)` — records a span for Qdrant retrieval
  - `trace_generation(user_id, model, prompt_tokens=None, completion_tokens=None, latency_ms=None, error=None)` — records a generation event for LLM calls
  - Both methods follow the same guard pattern as `record_task_error`: check `_ensure_connected()`, wrap in try/except, log warning on failure
- **Mirror**: `backend/app/services/langfuse_monitor.py:42-65` — follow the `record_task_error` pattern exactly
- **Validate**: `cd backend && python -c "from app.services.langfuse_monitor import langfuse_monitor; print('ok')"`

### Task 2: Add Retry Logic to `stream_llm_response`

- **File**: `backend/app/services/chat_service.py`
- **Action**: UPDATE
- **Implement**:
  - Add constants at module level: `STREAM_MAX_RETRIES = 3`, `STREAM_INITIAL_BACKOFF = 1.0`, `STREAM_BACKOFF_FACTOR = 2.0`
  - Wrap the `httpx.AsyncClient` streaming call in a retry loop (matching `image_captioner.py:62-96` pattern but async)
  - Retry on: `httpx.TimeoutException`, `httpx.TransportError`, and HTTP 429/5xx responses
  - On HTTP 4xx (except 429/408): raise `ChatServiceError` immediately (permanent failure)
  - Use `asyncio.sleep()` for backoff between retries
  - Log each retry attempt with `logger.warning()`
  - After all retries exhausted, raise `ChatServiceError` with the last exception message
- **Mirror**: `backend/app/services/image_captioner.py:62-96` — same retry logic but async
- **Validate**: `cd backend && python -m pytest tests/test_chat_service.py -v`

### Task 3: Integrate Langfuse Tracing into Chat Flow

- **File**: `backend/app/services/chat_service.py`
- **Action**: UPDATE
- **Implement**:
  - In `stream_llm_response()`: after the streaming loop completes or errors, call `langfuse_monitor.trace_generation()` with model name, latency, and any error
  - In `retrieve_context()`: wrap the retriever call, measure latency, call `langfuse_monitor.trace_retrieval()` with query, user_id, result count, and latency
  - Import `langfuse_monitor` at the top of the file
  - Ensure Langfuse failures never block the chat flow (the monitor methods already handle this internally)
- **Mirror**: `backend/app/workers/tasks.py:213-218` — how `langfuse_monitor.record_task_error` is called
- **Validate**: `cd backend && python -m pytest tests/test_chat_service.py -v`

### Task 4: Create Dedicated Unit Tests for Chat Service

- **File**: `backend/tests/test_chat_service.py`
- **Action**: CREATE
- **Implement**: Test the following scenarios:
  1. **`test_assemble_context_text_only`** — text results produce correct `[Page N]` format
  2. **`test_assemble_context_with_images`** — image_caption results appended with `[Image: ...]` format
  3. **`test_assemble_context_truncation`** — context exceeding `MAX_CONTEXT_CHARS` is truncated
  4. **`test_stream_llm_response_yields_deltas`** — mock `httpx.AsyncClient.stream` to yield SSE lines, verify deltas are yielded
  5. **`test_stream_llm_response_multimodal_messages`** — verify message payload includes `image_url` content blocks for image results
  6. **`test_stream_llm_response_handles_openrouter_error`** — non-200 status raises `ChatServiceError(502)`
  7. **`test_stream_llm_response_handles_timeout`** — `httpx.TimeoutException` raises `ChatServiceError(502)`
  8. **`test_stream_llm_response_handles_transport_error`** — `httpx.TransportError` raises `ChatServiceError(502)`
  9. **`test_stream_llm_response_retries_on_transient_error`** — mock 500 response on first call, 200 on second, verify retry succeeds
  10. **`test_stream_llm_response_retries_on_timeout`** — mock timeout on first call, success on second
  11. **`test_stream_llm_response_exhausts_retries`** — all 3 attempts fail, raises `ChatServiceError`
  12. **`test_check_chat_enabled`** — verify Redis key check (mock `redis_client.exists`)
  13. **`test_persist_messages_creates_two_rows`** — verify user + assistant `ChatMessage` rows created
- **Mirror**: `backend/tests/test_chat_router.py` — follow the same fixture and assertion patterns
- **Use**: `conftest.py` fixtures: `db_session`, `make_test_token`
- **Validate**: `cd backend && python -m pytest tests/test_chat_service.py -v`

---

## Validation

```bash
# Type check
cd backend && python -c "import app.services.chat_service; import app.services.langfuse_monitor; print('imports ok')"

# Run all backend tests
cd backend && python -m pytest tests/ -v

# Run only the new tests
cd backend && python -m pytest tests/test_chat_service.py -v

# Run existing chat router tests (ensure no regression)
cd backend && python -m pytest tests/test_chat_router.py -v

# Lint (if configured)
cd backend && python -m flake8 app/services/chat_service.py app/services/langfuse_monitor.py
```

---

## Acceptance Criteria

- [ ] Given a chat prompt with text and image URLs, when sent to OpenRouter, then the model returns a coherent answer referencing both modalities (already works — verify via test)
- [ ] Given the model is GPT-4o, when streaming, then each chunk is yielded to the SSE stream in real-time (already works — verify via test)
- [ ] Given an image URL in the prompt, when the model responds, then it can describe or reference the image content accurately (multimodal message format — verify via test)
- [ ] Given OpenRouter returns an error mid-stream, when it happens, then the stream closes gracefully with an error event (already works — verify via test)
- [ ] Given a transient 5xx/429 error, when streaming, then the service retries up to 3 times before failing
- [ ] Given a chat interaction completes, when checked in Langfuse, then a generation trace exists with model, latency, and token counts
- [ ] Given Langfuse is unreachable, when a chat is made, then it succeeds without blocking (graceful degradation)
- [ ] All existing `test_chat_router.py` tests pass without modification
- [ ] New `test_chat_service.py` tests cover: multimodal message construction, SSE parsing, retry logic, error handling
