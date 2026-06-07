# Decision Log & Implementation Postmortem: story-16-sse-chat-endpoint

- **Date**: 2026-06-07
- **Branch**: `feature/story-16-sse-chat-endpoint`
- **Report Path**: `.agents/reports/story-16-sse-chat-endpoint-report.md`

## 1. Summary of Implementation

Implemented a `POST /chat` SSE streaming chat endpoint with context assembly from Qdrant, OpenRouter vision LLM streaming, and PostgreSQL message persistence. The endpoint guards against users with no processed documents via a Redis `chat_enabled:{user_id}` flag. Four files were created/updated: `chat_service.py`, `chat.py` (router), `main.py` (registration), and `test_chat_router.py` (10 tests).

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Singleton ChatService pattern** | Mirrors the existing `UploadService` singleton pattern used throughout the codebase (`upload_service = UploadService()`). Services are created as module-level singletons and consumed directly by routers. |
| **SSE format follows CopilotKit AG-UI protocol** | The plan specifies CopilotKit compatibility for STORY-18. Events use `text_message_chunk`, `tool_call_start`, and `tool_call_args` event types with JSON data payloads containing `messageId`, `delta`, etc. |
| **Message persistence in generator's `finally` block** | Rather than using `BackgroundTasks` (which adds complexity and requires mutable state sharing), persistence runs in the SSE generator's `finally` block. This ensures messages are persisted even if streaming errors occur, and the DB session is available since FastAPI keeps dependencies alive for the streaming response duration. |
| **Tool call events emitted after text stream completes** | Image reference tool calls (`show_image`) are emitted as SSE events after all text deltas, not interleaved during streaming. This simplifies the stream architecture and lets the client render images after the response text is complete. |
| **`httpx.AsyncClient` for OpenRouter streaming** | Aligns with the existing `httpx.Client` usage in `image_captioner.py`. Using `async with client.stream("POST", ...)` enables line-by-line streaming of SSE from OpenRouter's `/chat/completions` endpoint. |
| **Context truncation at ~16K characters** | Mitigates the risk of large contexts exceeding LLM token limits (~4000 tokens ≈ 16000 chars). Truncation appends a `[Context truncated due to length]` marker. |
| **Helper functions at module level in router** | `_format_text_chunk`, `_format_tool_call`, `_format_error_event` are module-level functions rather than class methods, keeping the router clean and reusable. |

## 3. Errors & Roadblocks Encountered

| Error | Context | Root Cause |
|-------|---------|------------|
| `RuntimeError: Redis client not connected` | `TestChatGuard::test_403_when_chat_not_enabled` | The guard test didn't mock `check_chat_enabled`, so the real implementation called `redis_client.exists()` which threw because no Redis fixture was provided. |
| `AssertionError: 'text/event-stream; charset=utf-8' != 'text/event-stream'` | `TestChatStreaming::test_returns_sse_stream_with_text_chunks` | Starlette's `StreamingResponse` appends `; charset=utf-8` to the media_type, but the test used strict equality. |
| `TypeError: 'async for' requires an object with __aiter__ method, got coroutine` | `TestChatErrorHandling::test_openrouter_failure_gives_sse_error_event` | The mock `_mock_stream_error` was defined as `async def` without `yield`, making it a coroutine instead of an async generator. `async for` cannot iterate a coroutine. |
| `'next' is not recognized` | Frontend lint (`npm run lint`) | Running from a WSL shell on a UNC path causes CMD.EXE to be invoked instead of the Linux shell. Pre-existing environment issue. |
| `ModuleNotFoundError: No module named 'docling'` | 10 docling_parser tests | Pre-existing — the `docling` package is not installed in the development `.venv`. These tests require Docker or manual installation. |

## 4. Workarounds & Resolutions

| Problem | Resolution |
|---------|------------|
| Redis guard test crashes | Added `monkeypatch.setattr(chat.chat_service, "check_chat_enabled", _mock_disabled)` in the test to return `False` without touching Redis. |
| Content-type mismatch | Changed strict equality `== "text/event-stream"` to `"text/event-stream" in response.headers.get("content-type", "")`. |
| Mock coroutine not iterable (Python 3.14) | Added `yield  # pragma: no cover` after the `raise` statement. Even though unreachable, the `yield` keyword makes the function an async generator rather than a coroutine, which is required for `async for` iteration. |
| Frontend lint (WSL UNC path) | Skipped — pre-existing environmental issue not related to this implementation. Verified backend tests and imports pass cleanly. |
| Docling parser failures | Skipped — pre-existing dependency issue (`docling` not in `.venv`). All 179 other tests (including 10 new chat tests) pass. |

## 5. What Went Right & What Went Wrong

- **What Went Right**:
  - The existing codebase patterns (UploadService → UploadServiceError, router → APIRouter + Depends + HTTPException) were easy to mirror and kept the implementation consistent.
  - The test infrastructure (in-memory SQLite, FakeRedis, ASGITransport, monkeypatch fixtures) made it straightforward to write comprehensive tests without external services.
  - SSE streaming with `StreamingResponse` and `httpx.AsyncClient.stream()` worked as expected without any issues.
  - Context assembly logic (separating text vs. image_caption results, building context with page references, generating sources for persistence) aligned cleanly with the plan's specification.

- **What Went Wrong**:
  - Three test failures on first run due to subtle issues: one missing mock (guard test), one overly strict assertion (content-type), one Python async generator semantics (coroutine vs. async generator). All were quickly identified and fixed.
  - Frontend typecheck/lint could not be run due to pre-existing WSL/environment issues; only backend validation was completed.
  - The `_mock_stream_error` async generator issue in Python 3.14 was subtle — in Python <3.14, `async def` without `yield` that only `raise`s might work differently, but 3.14 strictly requires `yield` for async generators.

## 6. Lessons Learned & Recommendations

1. **Always test mock functions for correct type**: When mocking async generators, verify the mock is actually an `AsyncGenerator`, not a `Coroutine`. Add a dummy `yield` if the function only raises.
2. **Content-type assertions should use `in` not `==`**: Frameworks like Starlette/FastAPI may append charset to media types. Use `"text/event-stream" in content_type` instead of strict equality.
3. **Pre-existing test failures should be documented**: 10 docling_parser tests fail due to missing `docling` module. Recommend either: (a) installing the full dependency set in `.venv`, or (b) marking those tests with `@pytest.mark.skipif` when the module is absent.
4. **Frontend validation**: The WSL/UNC path issue for `npm run lint`/`npm run typecheck` should be addressed (e.g., by ensuring the frontend is on a Linux filesystem path or fixing the WSL interop configuration).
5. **The SSE streaming architecture is clean**: Having the router own SSE formatting (`_format_*` helpers) and the service own LLM streaming (`stream_llm_response`) provides good separation of concerns. The generator's `finally` block for persistence is robust against streaming errors.
