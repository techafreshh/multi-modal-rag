# Decision Log & Implementation Postmortem: story-20-upload-panel-progress-polling

- **Date**: 2025-06-09
- **Branch**: `feature/story-20-upload-panel-progress-polling`
- **Report Path**: `.agents/reports/story-20-upload-panel-progress-polling-report.md`

## 1. Summary of Implementation

Implemented the full upload → chat loop for STORY-20: backend `GET /upload/status/{document_id}` and `GET /upload/summary` polling endpoints, `chat_enabled:{user_id}` Redis-flag writer in the `process_pdf` Celery task, a `task_id` column on the `Document` model with Alembic migration, and frontend `UploadPanel` + `UploadProgress` + `ChatEnabledContext` components that drive chat-input lock/unlock. 9 files created, 9 updated, 29 new tests, 0 new dependencies.

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Separate `api-client-server.ts`** | `getUploadSummary()` depends on `next/headers` (server-only). Putting it in `api-client.ts` caused client bundles to import `next/headers`, breaking `next build`. Splitting into a server-only file prevents this. |
| **`asyncio.to_thread` for Celery result backend** | Celery's `AsyncResult` uses blocking I/O. FastAPI is async, so wrapping in `asyncio.to_thread` prevents event loop blocking. |
| **Sync Redis client (`set_sync`/`delete_sync`)** | Celery workers run in prefork mode (sync). The existing async `redis.asyncio` client cannot be used in sync Celery tasks. Added a lazily-initialized `redis.Redis` sync client sharing the same connection URL. |
| **`task_id` nullable + index** | Nullable for backward compatibility with existing documents. Indexed for efficient lookups during status polling. |
| **`chat_enabled` Redis flag with 24h TTL** | Cheap EXISTS check on every page load. TTL ensures stale flags expire. Cleared on permanent failure to prevent false positives. |
| **`useRef` guard for overlapping polls** | Prevents multiple `setInterval` callbacks from firing concurrent requests if the previous poll hasn't resolved yet. |
| **`ChatEnabledProvider` with `initial` prop** | Server-side fetches summary on page load, seeds the context. Client-side polling updates via `setChatEnabled`. Avoids extra client round-trip for initial state. |

## 3. Errors & Roadblocks Encountered

### Error 1: `UnboundLocalError: cannot access local variable 'exc'`
- **Location**: `backend/app/workers/tasks.py` in the `process_pdf` exception handler
- **Cause**: Inner `except Exception as exc:` (for Redis `delete_sync`) shadowed the outer `exc` variable. In Python 3, exception variables are deleted after the `except` block exits, so the outer `exc` was unbound when referenced later in `langfuse_monitor.record_task_error(exc, ...)`.
- **Impact**: All `TestFailure` tests in `test_process_pdf.py` failed (4 tests).

### Error 2: `RuntimeError: Redis client not connected`
- **Location**: `tests/test_upload_status_service.py` — `TestUploadSummary` tests
- **Cause**: The `redis_client` fixture creates a new `RedisClient` instance with a fake Redis, but `upload_status_service` imports the module-level singleton `redis_client`. The fixture didn't patch the singleton.
- **Impact**: 4 summary tests failed.

### Error 3: Frontend build failure — `next/headers` in client bundle
- **Location**: `frontend/lib/api-client.ts` → `getUploadSummary()` → `@/lib/session` → `next/headers`
- **Cause**: `UploadPanel.tsx` imports from `api-client.ts`, which also exports `getUploadSummary`. Webpack resolved the dynamic import and bundled `next/headers` into client code.
- **Impact**: `next build` failed with "You're importing a component that needs 'next/headers'".

### Error 4: Pre-existing `test_docling_parser.py` failures
- **Location**: `backend/tests/test_docling_parser.py` — 10 tests
- **Cause**: Docling library environment issue (likely missing system dependency or version mismatch).
- **Impact**: 10 tests failed; verified pre-existing by stashing changes and re-running.

## 4. Workarounds & Resolutions

| Error | Resolution |
|-------|------------|
| `UnboundLocalError: exc` | Renamed inner variable to `redis_exc` to avoid shadowing the outer exception variable. |
| Redis client not connected | Replaced `redis_client` fixture usage with `unittest.mock.patch("app.services.upload_status_service.redis_client.exists", ...)` to directly mock the singleton's method. |
| `next/headers` in client bundle | Created `frontend/lib/api-client-server.ts` for server-only `getUploadSummary()`. Updated `page.tsx` to import from the server file. Removed `getUploadSummary` from the shared `api-client.ts`. |
| Pre-existing docling failures | Verified by `git stash` → run tests → `git stash pop`. Confirmed 10 failures existed before changes. Documented in report as out-of-scope. |

## 5. What Went Right & What Went Wrong

### What Went Right
- Backend architecture (thin router / fat service / singleton pattern) made adding new endpoints straightforward
- Existing `fakeredis` and test infrastructure scaled well for new test classes
- Celery `update_state` / `AsyncResult` pattern worked as expected for status polling
- `ChatEnabledProvider` server-side seeding pattern avoided extra client round-trips
- All 29 new tests passed on first run after fixes
- TypeScript and frontend build succeeded after the `api-client-server.ts` split

### What Went Wrong
- Python 3 exception variable scoping is a subtle gotcha that caused cascading test failures
- Server/client code boundary in Next.js required restructuring the API client mid-implementation
- `redis_client` singleton pattern required careful mocking (fixture creates new instance, not patching singleton)
- No automated way to detect pre-existing test failures before running full suite

## 6. Lessons Learned & Recommendations

1. **Python 3 exception scoping**: When nesting `try/except` blocks, always use distinct variable names for caught exceptions (e.g., `redis_exc` instead of `exc`). The outer exception variable is deleted when the inner `except` block exits.

2. **Next.js server/client boundaries**: Server-only functions (using `next/headers`, `cookies()`, etc.) must be in separate files from client-imported modules. Use dynamic imports or dedicated server files to prevent bundling server code into client bundles.

3. **Singleton mocking**: When a module exports a singleton instance, patches must target the singleton's methods (e.g., `module.singleton.method`), not create new instances. The `redis_client` fixture pattern works for tests that import the fixture, but not for code that imports the singleton directly.

4. **Pre-existing failure isolation**: Always verify whether test failures existed before your changes. Use `git stash` → run tests → `git stash pop` to confirm. Document pre-existing failures in reports to avoid false attribution.

5. **Redis sync/async coexistence**: The `redis` Python package supports both sync and async clients from the same URL. In Celery prefork workers (sync), use `redis.Redis.from_url()` for sync operations. The async `redis.asyncio` client is for FastAPI's async context.
