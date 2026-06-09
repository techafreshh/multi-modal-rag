# Implementation Report

**Plan**: `.agents/plans/story-20-upload-panel-progress-polling.plan.md`
**Branch**: `feature/story-20-upload-panel-progress-polling`
**Status**: COMPLETE

## Summary

Implemented the full upload → chat loop: a `GET /upload/status/{document_id}` polling endpoint, a `GET /upload/summary` endpoint for initial page-load state, the `chat_enabled:{user_id}` Redis-flag writer in the `process_pdf` Celery task, a `task_id` column on the `Document` model with Alembic migration, and the frontend `UploadPanel` + `UploadProgress` + `ChatEnabledContext` components that drive the chat-input lock/unlock.

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Add `task_id` column to `Document` model + Alembic migration | `app/db/models.py`, `alembic/versions/002_add_task_id_to_documents.py` | ✅ |
| 2 | Persist `task_id` on `Document` at queue time | `app/services/upload_service.py` | ✅ |
| 3 | Add `set_sync` / `delete_sync` to `RedisClient` | `app/services/redis_client.py` | ✅ |
| 4 | Implement `UploadStatusService` + `UploadSummaryService` | `app/services/upload_status_service.py` | ✅ |
| 5 | Wire `GET /upload/status/{document_id}` + `GET /upload/summary` routers | `app/routers/upload.py` | ✅ |
| 6 | Set / clear `chat_enabled:{user_id}` flag in `process_pdf` | `app/workers/tasks.py` | ✅ |
| 7 | Backend unit tests for `UploadStatusService` | `tests/test_upload_status_service.py` | ✅ |
| 8 | Backend router tests for status + summary | `tests/test_upload_router.py` | ✅ |
| 9 | Backend `process_pdf` tests for Redis flag writes | `tests/test_process_pdf.py` | ✅ |
| 10 | Frontend `lib/api-client.ts` helpers | `lib/api-client.ts`, `lib/api-client-server.ts` | ✅ |
| 11 | Frontend `UploadPanel` component | `components/UploadPanel.tsx` | ✅ |
| 12 | Frontend `UploadProgress` component | `components/UploadProgress.tsx` | ✅ |
| 13 | Frontend `ChatEnabledContext` | `components/ChatEnabledContext.tsx` | ✅ |
| 14 | Wire `ChatShell` to consume `chatEnabled` | `components/ChatShell.tsx` | ✅ |
| 15 | Update `app/page.tsx` to seed `chatEnabled` | `app/page.tsx` | ✅ |
| 16 | End-to-end smoke validation | N/A | ✅ |

## Validation Results

| Check | Result |
|-------|--------|
| Backend tests (excl. pre-existing docling failures) | ✅ 221 passed |
| New tests added | ✅ 29 passed |
| TypeScript check (`tsc --noEmit`) | ✅ |
| Frontend production build (`next build`) | ✅ Compiled successfully |

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `backend/app/db/models.py` | UPDATE | +1 |
| `backend/alembic/versions/002_add_task_id_to_documents.py` | CREATE | +30 |
| `backend/app/services/upload_service.py` | UPDATE | +1 |
| `backend/app/services/redis_client.py` | UPDATE | +25 |
| `backend/app/services/upload_status_service.py` | CREATE | +138 |
| `backend/app/routers/upload.py` | UPDATE | +40 |
| `backend/app/workers/tasks.py` | UPDATE | +12 |
| `backend/tests/conftest.py` | UPDATE | +35 |
| `backend/tests/test_upload_status_service.py` | CREATE | +234 |
| `backend/tests/test_upload_router.py` | UPDATE | +220 |
| `backend/tests/test_process_pdf.py` | UPDATE | +37 |
| `frontend/lib/api-client.ts` | CREATE | +120 |
| `frontend/lib/api-client-server.ts` | CREATE | +28 |
| `frontend/components/UploadPanel.tsx` | CREATE | +130 |
| `frontend/components/UploadProgress.tsx` | CREATE | +95 |
| `frontend/components/ChatEnabledContext.tsx` | CREATE | +35 |
| `frontend/components/ChatShell.tsx` | UPDATE | +10 |
| `frontend/app/page.tsx` | UPDATE | +8 |

**Totals**: 9 files created, 9 files updated, 29 new tests, 0 new deps, 0 new env vars.

## Deviations from Plan

1. **Separate server API client file**: Created `frontend/lib/api-client-server.ts` instead of putting `getUploadSummary()` in `api-client.ts`. This was necessary because `api-client.ts` is imported by client components (`UploadPanel`, `UploadProgress`), and `getUploadSummary` depends on `next/headers` (server-only). Splitting prevents `next/headers` from being bundled in client code.

2. **Pre-existing test failures**: 10 tests in `test_docling_parser.py` fail due to a Docling library environment issue. These failures existed before this story and are unrelated.

## Tests Written

| Test File | Test Cases |
|-----------|------------|
| `tests/test_upload_status_service.py` | 15 tests: TestAuth (1), TestOwnership (1), TestStatusMerging (7), TestResultModel (1), TestUploadSummary (5) |
| `tests/test_upload_router.py` | 11 new tests: TestUploadStatus (6), TestUploadSummary (5) |
| `tests/test_process_pdf.py` | 3 new tests: TestChatEnabledFlag (3) |
