# Implementation Report

**Plan**: `.agents/plans/story-22-graceful-error-handling.plan.md`
**Branch**: `feature/story-22-graceful-error-handling`
**Status**: COMPLETE

## Summary

Standardized error responses end-to-end with a structured `{"detail": "...", "code": "...", "retry_after": ...}` envelope. Backend gains a centralized `AppError` base class, `ErrorCode` enum, and global exception handler that logs to Langfuse. Frontend gains `ErrorContext` + `ErrorBanner` for global transient error display, renamed `UploadError` → `ApiError` with `code` + `retryAfter` fields, and Next.js error boundaries for server failures.

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Create shared `AppError` base + `ErrorCode` enum | `backend/app/errors.py` | ✅ |
| 2 | Register global `AppError` exception handler | `backend/app/main.py` | ✅ |
| 3 | Set `request.state.user_id` in auth dependency | `backend/app/dependencies.py` | ✅ |
| 4 | Refactor `PdfValidationError` to inherit `AppError` | `backend/app/services/pdf_validator.py` | ✅ |
| 5 | Refactor `UploadServiceError` to inherit `AppError` | `backend/app/services/upload_service.py` | ✅ |
| 6 | Refactor `UploadStatusError` to inherit `AppError` | `backend/app/services/upload_status_service.py` | ✅ |
| 7 | Refactor `DocumentServiceError` to inherit `AppError` | `backend/app/services/document_service.py` | ✅ |
| 8 | Refactor `ChatServiceError` to inherit `AppError` | `backend/app/services/chat_service.py` | ✅ |
| 9 | Replace 401 raises in auth with distinct `AppError` codes | `backend/app/dependencies.py` | ✅ |
| 10 | Remove redundant `HTTPException` blocks in routers | `backend/app/routers/{upload,documents,chat}.py` | ✅ |
| 11 | Add `record_http_error` to LangfuseMonitor | `backend/app/services/langfuse_monitor.py` | ✅ |
| 12 | Backend unit tests for shared error module | `backend/tests/test_errors.py` | ✅ |
| 13 | Update router tests to assert on new envelope | `backend/tests/{test_upload_router,test_chat_router,test_documents_router,test_auth}.py` | ✅ |
| 14 | Langfuse HTTP error test | `backend/tests/test_langfuse_monitor.py` | ✅ |
| 15 | Rename `UploadError` → `ApiError` in api-client | `frontend/lib/api-client.ts` | ✅ |
| 16 | Update server-side api-client | `frontend/lib/api-client-server.ts` | ✅ |
| 17 | Create `ErrorContext` provider | `frontend/components/ErrorContext.tsx` | ✅ |
| 18 | Create `ErrorBanner` component | `frontend/components/ErrorBanner.tsx` | ✅ |
| 19 | Create Next.js root error boundaries | `frontend/app/global-error.tsx`, `frontend/app/error.tsx` | ✅ |
| 20 | Mount `ErrorProvider` in layout | `frontend/app/layout.tsx` | ✅ |
| 21 | Mount `ErrorBanner` in `ChatShell` | `frontend/components/ChatShell.tsx` | ✅ |
| 22 | Refactor `UploadPanel` to use `useError` | `frontend/components/UploadPanel.tsx` | ✅ |
| 23 | Refactor `UploadProgress` to handle all `ApiError` statuses | `frontend/components/UploadProgress.tsx` | ✅ |
| 24 | Refactor `DocumentList` to use `useError` | `frontend/components/DocumentList.tsx` | ✅ |
| 25 | Wrap `Header.signOut` in try/catch | `frontend/components/Header.tsx` | ✅ |
| 26 | Chat agent throws `ApiError` | `frontend/lib/copilotkit/agent.ts` | ✅ |

## Validation Results

| Check | Result |
|-------|--------|
| Type check (`tsc --noEmit`) | ✅ |
| Backend tests (`pytest`) | ✅ (79 passed) |
| `UploadError` grep | ✅ (0 matches in frontend source) |
| `ApiError` grep | ✅ (used in all expected files) |
| `AppError` handler registered | ✅ (verified via Python import) |

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `backend/app/errors.py` | CREATE | +53 |
| `backend/app/main.py` | UPDATE | +20 |
| `backend/app/dependencies.py` | REWRITE | +42 |
| `backend/app/services/pdf_validator.py` | REWRITE | +64 |
| `backend/app/services/upload_service.py` | UPDATE | +8/-8 |
| `backend/app/services/upload_status_service.py` | UPDATE | +6/-6 |
| `backend/app/services/document_service.py` | UPDATE | +8/-8 |
| `backend/app/services/chat_service.py` | UPDATE | +10/-10 |
| `backend/app/routers/upload.py` | REWRITE | +55 |
| `backend/app/routers/documents.py` | REWRITE | +42 |
| `backend/app/routers/chat.py` | REWRITE | +115 |
| `backend/app/services/langfuse_monitor.py` | UPDATE | +22 |
| `backend/tests/test_errors.py` | CREATE | +52 |
| `backend/tests/test_langfuse_monitor.py` | CREATE | +56 |
| `backend/tests/test_upload_router.py` | UPDATE | +30/-12 |
| `backend/tests/test_chat_router.py` | UPDATE | +20/-10 |
| `backend/tests/test_documents_router.py` | UPDATE | +12 |
| `backend/tests/test_auth.py` | UPDATE | +12 |
| `frontend/lib/api-client.ts` | REWRITE | +141 |
| `frontend/lib/api-client-server.ts` | REWRITE | +19 |
| `frontend/components/ErrorContext.tsx` | CREATE | +38 |
| `frontend/components/ErrorBanner.tsx` | CREATE | +30 |
| `frontend/app/global-error.tsx` | CREATE | +22 |
| `frontend/app/error.tsx` | CREATE | +18 |
| `frontend/app/layout.tsx` | UPDATE | +1 |
| `frontend/components/ChatShell.tsx` | UPDATE | +2 |
| `frontend/components/UploadPanel.tsx` | REWRITE | +139 |
| `frontend/components/UploadProgress.tsx` | REWRITE | +94 |
| `frontend/components/DocumentList.tsx` | REWRITE | +195 |
| `frontend/components/Header.tsx` | REWRITE | +24 |
| `frontend/lib/copilotkit/agent.ts` | UPDATE | +6/-4 |

## Deviations from Plan

- **Test assertion format**: The global handler returns `{"detail": "...", "code": "...", "retry_after": ...}` directly (not nested under another `detail` key). Tests were updated to match this simpler shape.
- **PdfValidationError constructor**: Default `code` parameter added (defaults to `PDF_INVALID`) so existing test monkeypatches that don't pass a code still work.
- **`JWTError` catching**: Also catches `ValueError` in auth dependency since jose raises `ValueError` for some malformed tokens.

## Tests Written

| Test File | Test Cases |
|-----------|------------|
| `backend/tests/test_errors.py` | `test_stores_all_fields`, `test_retry_after_optional`, `test_message_as_str`, `test_builds_envelope`, `test_omits_header_when_no_retry`, `test_codes_are_unique` |
| `backend/tests/test_langfuse_monitor.py` | `test_creates_event`, `test_omits_user_id_when_none`, `test_swallows_client_failure`, `test_noop_when_disconnected` |

## Jira

Updated STORY-22: transitioned to In Review, added implementation comment.
