# Decision Log & Implementation Postmortem: story-17-openrouter-streaming-vision-llm

- **Date**: 2026-06-08
- **Branch**: `feature/story-17-openrouter-streaming-vision-llm`
- **Report Path**: `.agents/reports/story-17-openrouter-streaming-vision-llm-report.md`

## 1. Summary of Implementation

Hardened the existing OpenRouter streaming with vision LLM in the chat pipeline. Three areas were addressed:

- **Langfuse observability**: Added `trace_generation()` and `trace_retrieval()` methods to `LangfuseMonitor` so every chat LLM call and retrieval step is traced.
- **Retry logic**: Wrapped `stream_llm_response()` in a 3-attempt retry loop with exponential backoff for transient errors (timeout, transport errors, HTTP 429/5xx). Permanent 4xx errors (except 429/408) fail immediately.
- **Unit tests**: Created 14 tests across 4 classes covering `assemble_context`, `check_chat_enabled`, `stream_llm_response` (deltas, multimodal messages, error handling, retry behavior), and `persist_messages`.

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Extracted `_stream_sse()` as a helper method** | Kept `stream_llm_response()` focused on retry orchestration rather than mixing SSE parsing with retry logic. Also made unit testing cleaner — tests can monkeypatch `_stream_sse` directly instead of mocking `httpx.AsyncClient` internals. |
| **Used regex to extract HTTP status from `ChatServiceError` messages** | The `_stream_sse` method raises `ChatServiceError(502)` for all non-200 responses, losing the original status code. Rather than threading the status code through a separate channel, we parse it back from the error message string. This preserves the existing error contract without changing the `_stream_sse` signature. |
| **Placed `asyncio.sleep` mock at module path** | `chat_service.py` uses `import asyncio` then `asyncio.sleep()`. Monkeypatching `app.services.chat_service.asyncio.sleep` replaces the module's reference, which is simpler than replacing the module-level attribute. |
| **`trace_generation` user_id set to "unknown"** | `stream_llm_response()` does not receive a `user_id` parameter. Adding one would require updating the router call site. The plan didn't specify passing user_id here, so we kept the minimal change. |
| **Used `nonlocal` in test closures** | Test functions define inner `_fake_sse` async generators that need to share state (call counts, captured payloads). `nonlocal` is the cleanest Python mechanism for this within a single test function. |
| **Mocked `langfuse_monitor` via the existing conftest fixture** | The `langfuse_monitor` fixture in `conftest.py` already sets `_client` to a `MagicMock` and `_ready=True`. The new `trace_retrieval` and `trace_generation` methods call `_ensure_connected()` then `client.generation()` — the MagicMock absorbs these calls silently. |

## 3. Errors & Roadblocks Encountered

| # | Error | Context |
|---|-------|---------|
| 1 | `ModuleNotFoundError: No module named 'langfuse'` | Initial import validation attempt with bare `python3` instead of the venv Python. |
| 2 | `ModuleNotFoundError: No module named 'docling'` | 10 pre-existing test failures in `test_docling_parser.py`. The `docling` package is not installed in the local venv (it's large and likely only installed in the Docker image). |
| 3 | `pip install` blocked by PEP 668 (externally-managed environment) | Tried to install requirements via system pip; the OS prevents package installation outside a venv. |
| 4 | Incorrect async generator mocking in early test planning | Initial consideration of `if False: yield` pattern for mocking empty async generators was syntactically correct but fragile. | 
| 5 | Complex status code extraction logic in initial retry implementation | First version of retry checking used hardcoded prefix matching strings that were error-prone and hard to read. |

## 4. Workarounds & Resolutions

| # | Resolution |
|---|------------|
| 1 | Used `.venv/bin/python` instead of system `python3` for all validation commands. The project's virtual environment has all dependencies installed. |
| 2 | Pre-existing failures in `test_docling_parser.py` are unrelated to our changes. All 193 other tests pass, including all existing chat router tests (no regression). |
| 3 | Used the existing `.venv` virtual environment which already has all dependencies installed. |
| 4 | For empty async generators that capture state (payload verification tests), `if False: yield` is the standard and correct Python pattern. For generators that need to yield values, we use `yield` statements directly in the `_fake_sse` function body. Both patterns passed all tests. |
| 5 | Replaced hardcoded prefix matching with regex extraction: `re.search(r"OpenRouter error (\d+):", msg)` extracts the HTTP status code cleanly, then a simple lambda `code in (408, 429) or 500 <= code <= 599` determines transience. |

## 5. What Went Right & What Went Wrong

### What Went Right

- **All 14 new tests passed on first run** — the mocking strategy (`_stream_sse` monkeypatching) was well-chosen and all test scenarios matched expected behavior.
- **Zero regressions** — all 10 existing `test_chat_router.py` tests continue to pass without modification.
- **Clean separation of concerns** — extracting `_stream_sse` made the retry loop in `stream_llm_response` much cleaner and independently testable.
- **Plan alignment** — implementation closely tracked the plan's task list, patterns to mirror, and validation commands.

### What Went Wrong

- **Couldn't run flake8** — the linter is not installed in the local venv. Not critical but would be nice for CI parity.
- **Jira MCP tools not available** — the session didn't have Atlassian MCP tools, so the STORY-17 transition and comment were skipped. Manual update required.
- **Initial retry status code logic was too complex** — the first attempt used `str(exc.message).startswith(...)` with a tuple of 10+ status code prefixes. This was simplified to regex extraction which is both cleaner and more maintainable.

## 6. Lessons Learned & Recommendations

1. **Generator mocking patterns are worth standardizing** — the `if False: yield` pattern for empty async generators works but is subtle. Consider a utility helper in the test conftest for creating no-op async generators.
2. **Extract helper methods before adding retry logic** — extracting `_stream_sse` first made the retry loop implementation straightforward. This pattern (extract inner logic, then wrap with cross-cutting concern) is generally applicable.
3. **Error message parsing is a code smell** — the `ChatServiceError` loses the original HTTP status code when wrapping non-200 responses. A future improvement could add the original status code as a separate field on `ChatServiceError` rather than requiring regex extraction from the message string.
4. **User ID for generation tracing** — consider passing `user_id` to `stream_llm_response` in a follow-up so the Langfuse generation trace includes real user context instead of "unknown".
5. **Pre-existing test failures should be noted but not block work** — the 10 failing `test_docling_parser.py` tests are infrastructure issues (missing `docling` module), not code quality issues.
