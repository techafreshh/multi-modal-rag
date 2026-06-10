# Plan: Graceful Error Handling and Edge Case Coverage (STORY-22)

## Summary

Standardize error responses end-to-end so users see clear, actionable messages in every failure scenario, and operators get machine-readable error codes in monitoring. The backend switches from a single `{"detail": "..."}` envelope to a structured `{"detail": "...", "code": "...", "retry_after": null}` shape delivered through both an HTTP response body and a new global exception handler. The frontend gains a centralized `ErrorContext` + `ErrorBanner` system that replaces the ad-hoc inline `text-red-600` strings, plus a Next.js root `error.tsx` boundary for server-side failures. All HTTP error paths additionally log to Langfuse via a new `record_http_error` method on the existing monitor.

## User Story

> As a user, I want clear, consistent error messages for every failure scenario, so that I know what went wrong and how to fix it. As an operator, I want machine-readable error codes in monitoring, so that I can alert on specific failure classes.

## Metadata

| Field | Value |
|-------|-------|
| Type | ENHANCEMENT |
| Complexity | MEDIUM |
| Systems Affected | Backend (new shared errors module, 5 service error classes, 1 global handler, 1 main.py update, 1 deps update, 1 langfuse update); Frontend (rename error class, new ErrorContext + ErrorBanner, new global-error.tsx, 5 component updates, api-client updates); Tests (new shared envelope tests, updated assertions) |
| Jira Issue | STORY-22 |

---

## Patterns to Follow

### Service error class with `status_code` field
```python
# SOURCE: backend/app/services/upload_service.py:17-27
class UploadServiceError(Exception):
    def __init__(
        self,
        message: str,
        status_code: int,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after
```

### Service error → HTTPException with Retry-After header
```python
# SOURCE: backend/app/routers/upload.py:43-49
except UploadServiceError as e:
    headers = {"Retry-After": str(e.retry_after)} if e.retry_after else None
    raise HTTPException(
        status_code=e.status_code,
        detail=e.message,
        headers=headers,
    ) from e
```

### Singleton service with module-level instance
```python
# SOURCE: backend/app/services/langfuse_monitor.py:119
langfuse_monitor = LangfuseMonitor()
```

### Langfuse event with metadata
```python
# SOURCE: backend/app/services/langfuse_monitor.py:93-116
def record_task_error(
    self,
    task_name: str,
    document_id: str,
    exc: BaseException,
    *,
    metadata: dict[str, Any] | None = None,
) -> None:
    if not settings.langfuse_task_error_enabled:
        return
    client = self._ensure_connected()
    if client is None:
        return
    payload: dict[str, Any] = {
        "document_id": document_id,
        "exception_type": type(exc).__name__,
        "exception_message": str(exc),
    }
    if metadata:
        payload.update(metadata)
    try:
        client.create_event(name=f"{task_name}_error", metadata=payload)
    except Exception:
        logger.warning("Langfuse error event failed", exc_info=True)
```

### Auth raises plain HTTPException with same detail string
```python
# SOURCE: backend/app/dependencies.py:15-27
if not authorization.startswith("Bearer "):
    raise HTTPException(status_code=401, detail="Invalid or expired authentication token")
...
except JWTError:
    raise HTTPException(status_code=401, detail="Invalid or expired authentication token")
...
if not github_id:
    raise HTTPException(status_code=401, detail="Invalid or expired authentication token")
```

### Frontend error class with status + detail
```typescript
// SOURCE: frontend/lib/api-client.ts:32-40
export class UploadError extends Error {
  constructor(
    public status: number,
    public detail: string,
  ) {
    super(detail);
    this.name = "UploadError";
  }
}
```

### Frontend repeated `instanceof UploadError` discrimination
```tsx
// SOURCE: frontend/components/UploadPanel.tsx:38-44
} catch (e) {
  if (e instanceof UploadError) {
    setError(e.detail);
  } else {
    setError("Upload failed. Please try again.");
  }
}
```

### Test HTTP error response with httpx.AsyncClient + ASGITransport
```python
# SOURCE: backend/tests/test_upload_router.py:91-100
app = _create_test_app(db_session)
transport = ASGITransport(app=app)
async with AsyncClient(transport=transport, base_url="http://test") as client:
    response = await client.post(
        "/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("test.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
assert response.status_code == 413
assert "Max size" in response.json()["detail"]
```

### Test Retry-After header on rate limit
```python
# SOURCE: backend/tests/test_upload_router.py:286-289
assert response.status_code == 429
assert "Upload limit reached" in response.json()["detail"]
assert response.headers.get("Retry-After")
assert int(response.headers["Retry-After"]) > 0
```

### ChatEnabledContext pattern (client context provider)
```tsx
// SOURCE: frontend/components/ChatEnabledContext.tsx (full file)
"use client";
import { createContext, useContext, useState, ReactNode } from "react";

interface ChatEnabledState {
  chatEnabled: boolean;
  setChatEnabled: (enabled: boolean) => void;
}

const ChatEnabledContext = createContext<ChatEnabledState | null>(null);

export function ChatEnabledProvider({ children, initial }: { children: ReactNode; initial: boolean }) {
  const [chatEnabled, setChatEnabled] = useState(initial);
  return (
    <ChatEnabledContext.Provider value={{ chatEnabled, setChatEnabled }}>
      {children}
    </ChatEnabledContext.Provider>
  );
}

export function useChatEnabled() {
  const ctx = useContext(ChatEnabledContext);
  if (!ctx) throw new Error("useChatEnabled must be used within a ChatEnabledProvider");
  return ctx;
}
```

### Module-level settings (Pydantic Settings)
```python
# SOURCE: backend/app/config.py (existing pattern)
class Settings(BaseSettings):
    ...
    langfuse_task_error_enabled: bool = True
```

### `api-client.ts` fetch error throw pattern (repeated 6 times)
```typescript
// SOURCE: frontend/lib/api-client.ts:72-77
const data = await response.json();
if (!response.ok) {
  throw new UploadError(response.status, data.detail || "Upload failed");
}
return data as UploadResponse;
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/errors.py` | CREATE | New `AppError` base + `ErrorCode` enum + helper `http_exception_for` |
| `backend/app/main.py` | UPDATE | Register `AppError` exception handler via `add_exception_handler` |
| `backend/app/dependencies.py` | UPDATE | Replace 3 plain `HTTPException(401, ...)` with typed `AppError`s using distinct codes |
| `backend/app/services/pdf_validator.py` | UPDATE | Inherit `AppError`; add distinct `code` values (4 raise sites) |
| `backend/app/services/upload_service.py` | UPDATE | Inherit `AppError`; add distinct `code` values (4 raise sites) |
| `backend/app/services/upload_status_service.py` | UPDATE | Inherit `AppError`; add distinct `code` values (2 raise sites) |
| `backend/app/services/document_service.py` | UPDATE | Inherit `AppError`; add distinct `code` values (3 raise sites) |
| `backend/app/services/chat_service.py` | UPDATE | Inherit `AppError`; add `code` values (2 raise sites) |
| `backend/app/routers/upload.py` | UPDATE | Remove manual `HTTPException` for `UploadServiceError` (handler takes over) |
| `backend/app/routers/documents.py` | UPDATE | Remove manual `HTTPException` for `DocumentServiceError` (handler takes over) |
| `backend/app/routers/chat.py` | UPDATE | Use `ChatServiceError` for empty-message check; update SSE error event JSON to include `code` + `retry_after` |
| `backend/app/services/langfuse_monitor.py` | UPDATE | Add `record_http_error(...)` method |
| `backend/app/routers/health.py` | UPDATE | Route raises stay as inline `HTTPException` (status-only, no service); no change needed unless adding codes |
| `backend/tests/test_errors.py` | CREATE | Unit tests for `AppError`, `ErrorCode`, `http_exception_for` |
| `backend/tests/test_upload_router.py` | UPDATE | Update assertions to check `code` field in error body; update Retry-After test to also assert body field |
| `backend/tests/test_documents_router.py` | UPDATE | Update assertions to check `code` field |
| `backend/tests/test_chat_router.py` | UPDATE | Update SSE error test to check `code` field in error event JSON |
| `backend/tests/test_auth.py` | UPDATE | Update 401 tests to assert on distinct `code` per failure case |
| `backend/tests/test_langfuse_monitor.py` | CREATE | Test new `record_http_error` method |
| `frontend/lib/api-client.ts` | UPDATE | Rename `UploadError` → `ApiError`; add `code` + `retryAfter` fields; add `getErrorMessage(err, fallback)` helper |
| `frontend/lib/api-client-server.ts` | UPDATE | Use renamed `ApiError` |
| `frontend/components/ErrorContext.tsx` | CREATE | New `ErrorProvider` + `useError()` hook for global transient error display |
| `frontend/components/ErrorBanner.tsx` | CREATE | Reusable banner component using soft-card Tailwind palette |
| `frontend/app/global-error.tsx` | CREATE | Next.js root error boundary (handles server-side `getUploadSummary` failures) |
| `frontend/app/error.tsx` | CREATE | Next.js route-segment error boundary for client render errors |
| `frontend/app/layout.tsx` | UPDATE | Wrap children in `ErrorProvider`; mount `ErrorBanner` in the sidebar via `ChatShell` |
| `frontend/components/ChatShell.tsx` | UPDATE | Render `ErrorBanner` at the top; pass through `useError` context if needed |
| `frontend/components/UploadPanel.tsx` | UPDATE | Replace local `error` state with `useError().showError` |
| `frontend/components/UploadProgress.tsx` | UPDATE | Handle all `ApiError` statuses (not just 404); use `useError` for failures |
| `frontend/components/DocumentList.tsx` | UPDATE | Replace local `error` state with `useError` |
| `frontend/components/Header.tsx` | UPDATE | Wrap `signOut` in try/catch using `useError` |
| `frontend/lib/copilotkit/agent.ts` | UPDATE | Throw `ApiError` from non-2xx instead of plain `Error` so chat errors flow through unified system |

**Totals**: 6 new files, 19 updated files, ~20 new tests, 0 new top-level dependencies, 0 new env vars.

---

## Design Decisions

### 1. `AppError` base class with a `code` enum

Centralized in `backend/app/errors.py`. A string `code` field gives operators a stable identifier for alerting (e.g., `RATE_LIMITED`, `QUOTA_EXCEEDED`). The class keeps `message` as a human-readable string. The `retry_after` field is the only existing per-error field that's not always set; we keep it `int | None`.

### 2. Backward-compatible envelope via `FastAPI.add_exception_handler`

We use a single global handler for `AppError` that builds the response body as:
```json
{"detail": "<message>", "code": "<CODE>", "retry_after": <int|null>}
```
The handler also sets the `Retry-After` HTTP header when `retry_after` is not `None`, preserving HTTP-spec compliance. The body field is the new source of truth (header stays for clients that read it).

Existing tests that assert `response.json()["detail"]` as a string need to read `response.json()["detail"]["detail"]` (or update to use the new shape). To minimize breakage, the handler's `detail` is a **dict** (not a string), and tests are updated in lockstep. This is an intentional breaking change to the contract, scoped to a single story, with the frontend updated in the same PR.

### 3. Inline `HTTPException` calls in routers get cleaned up

Once the global handler exists, the seven `except <X>Error as e: raise HTTPException(...)` blocks become redundant. We delete them and let the handler do the work. This shrinks each router by ~5 lines and centralizes the response shape.

### 4. Worker-internal errors stay unchanged

`DoclingParseError`, `EmbedderError`, `ImageCaptionerError` are not converted to `HTTPException` — they crash the Celery worker, which is observed via polling. We add a `code` field to them for Langfuse machine-readability but don't change their propagation path.

### 5. Frontend: `ErrorContext` over a toast library

The audit confirmed zero existing toast dependency. We add a small `ErrorContext` provider mounted in `ChatShell` that owns a single error state. `ErrorBanner` renders that state at the top of the sidebar. Components call `useError().showError(message)` instead of `setError(message)`. This keeps the existing inline-styling aesthetic and avoids adding `sonner`/`react-hot-toast` for one story.

### 6. Next.js root error boundary for server failures

`app/page.tsx` calls `getUploadSummary()` (a server-side fetch) with no try/catch. A 500 there currently renders Next.js's generic error page. We add `frontend/app/global-error.tsx` (root boundary) and `frontend/app/error.tsx` (route boundary) so the user sees an app-styled fallback.

### 7. Renaming `UploadError` → `ApiError`

The class is used by every API call (upload, status, documents, cleanup, summary, chat). "UploadError" is a misnomer. Renaming is mechanical and improves code clarity. We keep the constructor signature (and add `code` + `retryAfter`).

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Create shared `AppError` base + `ErrorCode` enum

- **File**: `backend/app/errors.py`
- **Action**: CREATE
- **Implement**:
  ```python
  from enum import Enum
  from fastapi import HTTPException

  class ErrorCode(str, Enum):
      AUTH_MISSING_BEARER = "AUTH_MISSING_BEARER"
      AUTH_INVALID_TOKEN = "AUTH_INVALID_TOKEN"
      AUTH_MISSING_CLAIM = "AUTH_MISSING_CLAIM"
      PDF_FILE_TOO_LARGE = "PDF_FILE_TOO_LARGE"
      PDF_INVALID = "PDF_INVALID"
      PDF_TOO_MANY_PAGES = "PDF_TOO_MANY_PAGES"
      PDF_NO_IMAGES = "PDF_NO_IMAGES"
      RATE_LIMITED = "RATE_LIMITED"
      QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
      STORAGE_FAILED = "STORAGE_FAILED"
      ENQUEUE_FAILED = "ENQUEUE_FAILED"
      DOCUMENT_NOT_FOUND = "DOCUMENT_NOT_FOUND"
      NOT_AUTHORIZED = "NOT_AUTHORIZED"
      DOCUMENT_STILL_PROCESSING = "DOCUMENT_STILL_PROCESSING"
      CHAT_NOT_ENABLED = "CHAT_NOT_ENABLED"
      CHAT_MESSAGE_EMPTY = "CHAT_MESSAGE_EMPTY"
      UPSTREAM_FAILED = "UPSTREAM_FAILED"

  class AppError(Exception):
      def __init__(
          self,
          code: ErrorCode,
          message: str,
          status_code: int,
          retry_after: int | None = None,
      ) -> None:
          super().__init__(message)
          self.code = code
          self.message = message
          self.status_code = status_code
          self.retry_after = retry_after

  def http_exception_for(exc: AppError) -> HTTPException:
      detail = {
          "detail": exc.message,
          "code": exc.code.value,
          "retry_after": exc.retry_after,
      }
      headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
      return HTTPException(status_code=exc.status_code, detail=detail, headers=headers)
  ```
- **Mirror**: `backend/app/services/upload_service.py:17-27` (constructor shape).
- **Validate**: `cd backend && python -c "from app.errors import AppError, ErrorCode, http_exception_for; print('OK')"`

### Task 2: Register global `AppError` exception handler

- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**:
  1. Add `from app.errors import AppError, http_exception_for` to imports.
  2. Add handler registration after `app = FastAPI(...)`:
     ```python
     @app.exception_handler(AppError)
     async def _app_error_handler(request, exc: AppError):
         http_exc = http_exception_for(exc)
         return await app.exception_handlers.get(HTTPException, ...)(request, http_exc)
     ```
     Simpler alternative: re-raise as `HTTPException` from the handler:
     ```python
     from fastapi.responses import JSONResponse
     @app.exception_handler(AppError)
     async def _app_error_handler(request, exc: AppError):
         body = {
             "detail": exc.message,
             "code": exc.code.value,
             "retry_after": exc.retry_after,
         }
         headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else {}
         return JSONResponse(status_code=exc.status_code, content=body, headers=headers)
     ```
  3. Add Langfuse observability call in the same handler:
     ```python
     from app.services.langfuse_monitor import langfuse_monitor
     try:
         langfuse_monitor.record_http_error(
             status_code=exc.status_code,
             code=exc.code.value,
             message=exc.message,
             path=str(request.url.path),
             user_id=str(request.state.user_id) if hasattr(request.state, "user_id") else None,
         )
     except Exception:
         logger.warning("Langfuse HTTP error logging failed", exc_info=True)
     ```
     `request.state.user_id` must be set by `get_current_user` dependency (added in Task 3).
- **Mirror**: `backend/app/services/langfuse_monitor.py:93-116` (try/except pattern around Langfuse calls).
- **Validate**: `cd backend && python -c "from app.main import app; print([type(h).__name__ for h in app.exception_handlers.values()])"` should include `_app_error_handler`.

### Task 3: Set `request.state.user_id` in auth dependency

- **File**: `backend/app/dependencies.py`
- **Action**: UPDATE
- **Implement**: Add `request: Request = ...` parameter and set `request.state.user_id = user.id` before returning the user. This requires the function signature to accept `Request` — FastAPI supports this natively.
- **Mirror**: `backend/app/dependencies.py:11-14` (existing signature).
- **Validate**: Manual inspection.

### Task 4: Refactor `PdfValidationError` to inherit `AppError`

- **File**: `backend/app/services/pdf_validator.py`
- **Action**: UPDATE
- **Implement**: Change constructor to accept `code: ErrorCode`; pass to `super().__init__(message, code, status_code)`. Update 4 raise sites to pass specific codes:
  - Line 23 (file too large) → `ErrorCode.PDF_FILE_TOO_LARGE`, 413
  - Line 32 (invalid PDF) → `ErrorCode.PDF_INVALID`, 400
  - Line 39 (too many pages) → `ErrorCode.PDF_TOO_MANY_PAGES`, 400
  - Line 49 (no images) → `ErrorCode.PDF_NO_IMAGES`, 400
- **Mirror**: `backend/app/services/upload_service.py:17-27`.
- **Validate**: `cd backend && pytest tests/test_pdf_validator.py -v`

### Task 5: Refactor `UploadServiceError` to inherit `AppError`

- **File**: `backend/app/services/upload_service.py`
- **Action**: UPDATE
- **Implement**: Replace `UploadServiceError(Exception)` with `UploadServiceError(AppError)`. Update constructor signature to `(self, code: ErrorCode, message: str, status_code: int, retry_after: int | None = None)`. Update 4 raise sites:
  - Line 53-60 → `ErrorCode.RATE_LIMITED`, 429, `retry_after=rate_result.retry_after_seconds`
  - Line 67-73 → `ErrorCode.QUOTA_EXCEEDED`, 403
  - Line 100-103 → `ErrorCode.STORAGE_FAILED`, 500
  - Line 124-127 → `ErrorCode.ENQUEUE_FAILED`, 500
- **Mirror**: `backend/app/services/upload_service.py:17-27`.
- **Validate**: `cd backend && pytest tests/test_upload_service.py -v`

### Task 6: Refactor `UploadStatusError` to inherit `AppError`

- **File**: `backend/app/services/upload_status_service.py`
- **Action**: UPDATE
- **Implement**: Same pattern. Update 2 raise sites:
  - Line 55 → `ErrorCode.DOCUMENT_NOT_FOUND`, 404
  - Line 57 → `ErrorCode.NOT_AUTHORIZED`, 403
- **Validate**: `cd backend && pytest tests/test_upload_status_service.py -v`

### Task 7: Refactor `DocumentServiceError` to inherit `AppError`

- **File**: `backend/app/services/document_service.py`
- **Action**: UPDATE
- **Implement**: Same pattern. Update 3 raise sites:
  - Line 94 → `ErrorCode.DOCUMENT_NOT_FOUND`, 404
  - Line 96 → `ErrorCode.NOT_AUTHORIZED`, 403
  - Line 98 → `ErrorCode.DOCUMENT_STILL_PROCESSING`, 409
- **Validate**: `cd backend && pytest tests/test_document_service.py -v`

### Task 8: Refactor `ChatServiceError` to inherit `AppError`

- **File**: `backend/app/services/chat_service.py`
- **Action**: UPDATE
- **Implement**: Same pattern. Update 2 raise sites:
  - Line 119-122 → `ErrorCode.UPSTREAM_FAILED`, 502
  - Line 230-233 → `ErrorCode.UPSTREAM_FAILED`, 502
- **Validate**: `cd backend && pytest tests/test_chat_service.py -v`

### Task 9: Replace 401 raises in auth with distinct `AppError` codes

- **File**: `backend/app/dependencies.py`
- **Action**: UPDATE
- **Implement**:
  - Line 16 (missing Bearer) → `raise AppError(ErrorCode.AUTH_MISSING_BEARER, "Authorization header is missing or malformed", 401)` (or keep message; this changes the detail but the global handler now sets the body shape)
  - Line 23 (JWT decode) → `ErrorCode.AUTH_INVALID_TOKEN`
  - Line 27 (missing claim) → `ErrorCode.AUTH_MISSING_CLAIM`
  - **Note**: The global handler converts `AppError` → `JSONResponse` directly, so we don't need to re-raise as `HTTPException`. The handler reads `exc.status_code`, `exc.message`, `exc.code`.
  - **Wait**: The dependencies function is a regular dependency; FastAPI's `Depends` calls it. When it raises `AppError`, the global handler catches it. ✓
- **Validate**: `cd backend && pytest tests/test_auth.py -v`

### Task 10: Remove redundant `HTTPException` blocks in routers

- **Files**: `backend/app/routers/upload.py`, `documents.py`, `chat.py`
- **Action**: UPDATE
- **Implement**: The 7 `except <X>Error as e: raise HTTPException(...)` blocks (in upload.py:31-32, 43-49, 73-74, 87-88 and documents.py:27-28, 41-42, 55-56) are replaced with **no try/except at all** — the global handler converts `AppError` subclasses to the envelope automatically. The 4-arg `HTTPException` with `headers={"Retry-After": ...}` becomes unnecessary because the global handler reads `exc.retry_after` directly.
  - For `routers/upload.py`: remove `except PdfValidationError`, `except UploadServiceError`, `except UploadStatusError` blocks. Keep the rest.
  - For `routers/documents.py`: remove the 3 `except DocumentServiceError` blocks.
  - For `routers/chat.py`: keep the inline `HTTPException(400, "Message cannot be empty")` at line 88 — convert to `AppError(ErrorCode.CHAT_MESSAGE_EMPTY, "Message cannot be empty", 400)`. Convert the inline `HTTPException(403, "No processed documents...")` at line 92-95 to `AppError(ErrorCode.CHAT_NOT_ENABLED, "...", 403)`. Keep the `except HTTPException: raise` re-raise at line 104. Update `_format_error_event` (line 73-78) to accept a `code` parameter and include it in the SSE event JSON.
- **Validate**: `cd backend && pytest tests/test_upload_router.py tests/test_documents_router.py tests/test_chat_router.py -v`

### Task 11: Add `record_http_error` to LangfuseMonitor

- **File**: `backend/app/services/langfuse_monitor.py`
- **Action**: UPDATE
- **Implement**: Add a new method:
  ```python
  def record_http_error(
      self,
      status_code: int,
      code: str,
      message: str,
      path: str,
      user_id: str | None = None,
  ) -> None:
      client = self._ensure_connected()
      if client is None:
          return
      payload: dict[str, Any] = {
          "status_code": status_code,
          "code": code,
          "message": message,
          "path": path,
      }
      if user_id:
          payload["user_id"] = user_id
      try:
          client.create_event(name="http_error", metadata=payload)
      except Exception:
          logger.warning("Langfuse HTTP error event failed", exc_info=True)
  ```
- **Mirror**: `backend/app/services/langfuse_monitor.py:93-116` (`record_task_error`).
- **Validate**: `cd backend && python -c "from app.services.langfuse_monitor import langfuse_monitor; assert hasattr(langfuse_monitor, 'record_http_error'); print('OK')"`

### Task 12: Backend unit tests for shared error module

- **File**: `backend/tests/test_errors.py`
- **Action**: CREATE
- **Implement**:
  - `test_app_error_stores_all_fields`: Construct `AppError(ErrorCode.RATE_LIMITED, "msg", 429, retry_after=60)`, assert `.code`, `.message`, `.status_code`, `.retry_after`.
  - `test_app_error_retry_after_optional`: Construct without `retry_after`, assert `None`.
  - `test_http_exception_for_builds_envelope`: Call `http_exception_for(AppError(...))`, assert returned `HTTPException` has `detail={"detail": "...", "code": "...", "retry_after": ...}` and `headers={"Retry-After": ...}`.
  - `test_http_exception_for_omits_header_when_no_retry`: Same as above but without `retry_after`, assert `headers is None`.
  - `test_error_codes_are_unique`: Assert no duplicate values in `ErrorCode` enum.
- **Validate**: `cd backend && pytest tests/test_errors.py -v`

### Task 13: Update router tests to assert on new envelope

- **Files**: `backend/tests/test_upload_router.py`, `test_documents_router.py`, `test_chat_router.py`, `test_auth.py`
- **Action**: UPDATE
- **Implement**: For every `assert "X" in response.json()["detail"]` (or `==`), change to:
  ```python
  body = response.json()
  assert "X" in body["detail"]["detail"]
  assert body["detail"]["code"] == "EXPECTED_CODE"
  ```
  Update the `Retry-After` test in `test_upload_router.py:286-289` to also assert `body["detail"]["retry_after"]` is a positive int.
  Update `test_auth.py` to assert distinct codes per 401 case:
  - `AUTH_MISSING_BEARER` for the missing-header 422 test (note: missing header still returns 422 because it's a Pydantic Header validation, not the dependency)
  - `AUTH_INVALID_TOKEN` for the invalid-token 401 test
  - `AUTH_MISSING_CLAIM` for the missing-claim 401 test
  Update `test_chat_router.py` SSE test (`TestChatErrorHandling::test_openrouter_failure_gives_sse_error_event`) to assert `code` field in the SSE event JSON.
- **Validate**: `cd backend && pytest tests/ -v`

### Task 14: Langfuse HTTP error test

- **File**: `backend/tests/test_langfuse_monitor.py`
- **Action**: CREATE
- **Implement**:
  - `test_record_http_error_creates_event`: Patch `langfuse_monitor._client` with `MagicMock`; call `record_http_error(429, "RATE_LIMITED", "msg", "/upload", user_id="123")`; assert `client.create_event` called once with `name="http_error"`, `metadata={"status_code": 429, ...}`.
  - `test_record_http_error_omits_user_id_when_none`: Same, with `user_id=None`; assert metadata has no `user_id` key.
  - `test_record_http_error_swallows_client_failure`: Make `client.create_event` raise; assert no exception escapes.
  - `test_record_http_error_noop_when_disconnected`: Set `_ready=False`; call method; assert `create_event` not called.
- **Validate**: `cd backend && pytest tests/test_langfuse_monitor.py -v`

### Task 15: Rename `UploadError` → `ApiError` in api-client and add fields

- **File**: `frontend/lib/api-client.ts`
- **Action**: UPDATE
- **Implement**:
  1. Rename `class UploadError` → `class ApiError`. Add `public code: string` and `public retryAfter: number | null` fields. Constructor: `(status: number, detail: string, code: string, retryAfter: number | null)`. Update all 6 throw sites to pass the new fields from `data.detail.code` and `data.detail.retry_after` (with safe fallbacks `code: "UNKNOWN"`, `retryAfter: null`).
  2. Add a `getErrorMessage(err: unknown, fallback: string)` helper:
     ```typescript
     export function getErrorMessage(err: unknown, fallback: string): string {
       if (err instanceof ApiError) return err.detail;
       if (err instanceof Error) return err.message || fallback;
       return fallback;
     }
     ```
  3. Add a `getErrorContext(err: unknown, fallback: string)` helper returning `{ message, code, retryAfter }` for components that want to display retry timers.
- **Mirror**: `frontend/lib/api-client.ts:32-40` (existing class).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 16: Update server-side api-client

- **File**: `frontend/lib/api-client-server.ts`
- **Action**: UPDATE
- **Implement**: Replace `UploadError` with `ApiError` in the import and the throw. Pass `code` and `retryAfter` from the response body.
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 17: Create `ErrorContext` provider

- **File**: `frontend/components/ErrorContext.tsx`
- **Action**: CREATE
- **Implement**:
  ```tsx
  "use client";
  import { createContext, useCallback, useContext, useState, ReactNode } from "react";

  export interface ErrorState {
    message: string;
    code: string | null;
    retryAfter: number | null;
  }

  interface ErrorContextValue {
    error: ErrorState | null;
    showError: (message: string, code?: string | null, retryAfter?: number | null) => void;
    clearError: () => void;
  }

  const ErrorContext = createContext<ErrorContextValue | null>(null);

  export function ErrorProvider({ children }: { children: ReactNode }) {
    const [error, setError] = useState<ErrorState | null>(null);

    const showError = useCallback(
      (message: string, code: string | null = null, retryAfter: number | null = null) => {
        setError({ message, code, retryAfter });
      },
      []
    );
    const clearError = useCallback(() => setError(null), []);

    return (
      <ErrorContext.Provider value={{ error, showError, clearError }}>
        {children}
      </ErrorContext.Provider>
    );
  }

  export function useError() {
    const ctx = useContext(ErrorContext);
    if (!ctx) throw new Error("useError must be used within an ErrorProvider");
    return ctx;
  }
  ```
- **Mirror**: `frontend/components/ChatEnabledContext.tsx` (existing context pattern).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 18: Create `ErrorBanner` component

- **File**: `frontend/components/ErrorBanner.tsx`
- **Action**: CREATE
- **Implement**:
  ```tsx
  "use client";
  import { useError } from "./ErrorContext";

  export function ErrorBanner() {
    const { error, clearError } = useError();
    if (!error) return null;
    return (
      <div className="mx-4 mt-2 rounded-lg border border-red-200 bg-red-50 p-3">
        <div className="flex items-start justify-between gap-2">
          <div className="flex-1">
            <p className="text-sm font-semibold text-red-700">Something went wrong</p>
            <p className="mt-1 text-sm text-red-600">{error.message}</p>
            {error.retryAfter !== null && error.retryAfter > 0 && (
              <p className="mt-1 text-xs text-red-500">
                Retry in approximately {Math.ceil(error.retryAfter / 60)} minutes.
              </p>
            )}
          </div>
          <button
            onClick={clearError}
            className="rounded p-1 text-red-400 hover:bg-red-100"
            aria-label="Dismiss error"
          >
            <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
      </div>
    );
  }
  ```
- **Mirror**: `frontend/components/ImageRenderer.tsx:16-24` (soft red card palette).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 19: Create Next.js root error boundaries

- **File**: `frontend/app/global-error.tsx`
- **Action**: CREATE
- **Implement**:
  ```tsx
  "use client";

  export default function GlobalError({
    error,
    reset,
  }: {
    error: Error & { digest?: string };
    reset: () => void;
  }) {
    return (
      <html>
        <body>
          <div className="flex min-h-screen flex-col items-center justify-center p-8">
            <h2 className="text-xl font-semibold text-red-700">Application error</h2>
            <p className="mt-2 text-sm text-gray-600">
              {error.message || "An unexpected error occurred. Please try again."}
            </p>
            <button
              onClick={reset}
              className="mt-4 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
            >
              Try again
            </button>
          </div>
        </body>
      </html>
    );
  }
  ```
- **File**: `frontend/app/error.tsx`
- **Action**: CREATE
- **Implement**: Same component minus the `<html><body>` wrapper (Next.js auto-wraps in the root layout).
- **Validate**: `cd frontend && npx tsc --noEmit && npm run build`

### Task 20: Mount `ErrorProvider` and `ErrorBanner` in layout

- **File**: `frontend/app/layout.tsx`
- **Action**: UPDATE
- **Implement**: Wrap `{children}` in `<ErrorProvider>`. Add `<ErrorBanner />` as a sibling rendered above the main content (or inside `ChatShell` — see Task 21).
- **Mirror**: `frontend/app/layout.tsx:14-27` (existing CopilotKit/SessionProvider nesting).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 21: Mount `ErrorBanner` in `ChatShell`

- **File**: `frontend/components/ChatShell.tsx`
- **Action**: UPDATE
- **Implement**: Import `ErrorBanner` and render it at the top of the sidebar children slot, above `<DocumentList />`:
  ```tsx
  {() => (
    <>
      <ErrorBanner />
      <DocumentList />
      <UploadPanel />
      <ImageRenderer />
    </>
  )}
  ```
- **Mirror**: `frontend/components/ChatShell.tsx:21-27` (existing children slot).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 22: Refactor `UploadPanel` to use `useError`

- **File**: `frontend/components/UploadPanel.tsx`
- **Action**: UPDATE
- **Implement**:
  1. Remove `useState<string | null>(null)` for `error`.
  2. Import `useError` and `getErrorMessage` from `@/lib/api-client` and `./ErrorContext`.
  3. Replace all `setError(...)` with `showError(...)`. For ApiError cases, pass the `code` and `retryAfter` from the caught error.
  4. Remove the local error render block (`{error && <p...>}`) since the global banner shows errors.
  5. Validation pre-check (`validateFile`) keeps its local string but calls `showError` with it.
- **Mirror**: `frontend/components/UploadPanel.tsx:14, 29-44, 78-81, 127-129`.
- **Validate**: `cd frontend && npx tsc --noEmit && npm run build`

### Task 23: Refactor `UploadProgress` to handle all `ApiError` statuses

- **File**: `frontend/components/UploadProgress.tsx`
- **Action**: UPDATE
- **Implement**:
  1. Remove the `if (e instanceof UploadError && e.status === 404)` special case.
  2. Catch any `ApiError` and call `onFailed(...)` with the parsed `detail`. Also handle generic `Error` (network, parse failures) with a fallback.
  3. Update the failure render at line 87-91 to use the soft-card style from `ErrorBanner` for consistency (or leave the inline `text-red-600` for backwards compat — the choice is to leave it; this component's failure is brief and inline).
  4. Use `getErrorMessage` from api-client for the fallback string.
- **Mirror**: `frontend/components/UploadProgress.tsx:24-41, 87-91`.
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 24: Refactor `DocumentList` to use `useError`

- **File**: `frontend/components/DocumentList.tsx`
- **Action**: UPDATE
- **Implement**:
  1. Remove `useState<string | null>(null)` for `error`.
  2. Replace all `setError(...)` with `showError(...)` (passing `code` and `retryAfter` for ApiError cases).
  3. Remove the inline error render (`{error && <p>}` at line 112-114).
- **Mirror**: `frontend/components/DocumentList.tsx:30, 36, 44-48, 60, 70-74, 112-114`.
- **Validate**: `cd frontend && npx tsc --noEmit && npm run build`

### Task 25: Wrap `Header.signOut` in try/catch

- **File**: `frontend/components/Header.tsx`
- **Action**: UPDATE
- **Implement**: Add `const { showError } = useError();` and wrap the existing `signOut()` call:
  ```tsx
  try {
    await signOut({ callbackUrl: "/login" });
  } catch (e) {
    showError(getErrorMessage(e, "Sign out failed. Please try again."));
  }
  ```
  Make the existing handler `async` (currently it's a sync arrow). Import `getErrorMessage` from `@/lib/api-client`.
- **Mirror**: `frontend/components/Header.tsx:18` (current `signOut` call).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 26: Make chat agent throw `ApiError` instead of plain `Error`

- **File**: `frontend/lib/copilotkit/agent.ts`
- **Action**: UPDATE
- **Implement**:
  1. Import `ApiError` from `@/lib/api-client`.
  2. Replace the non-2xx throw at lines 38-43 with `subscriber.error(new ApiError(res.status, \`FastAPI returned ${res.status}: ${res.statusText}\`, "UPSTREAM_FAILED", null))`. (Backend SSE event will already carry the code from the server; if the server is down, this fallback code is fine.)
  3. Keep the other plain `Error` throws (no body, network) as `ApiError(res.status ?? 0, "No response body", "NO_RESPONSE", null)` or similar.
- **Mirror**: `frontend/lib/api-client.ts:32-40`.
- **Validate**: `cd frontend && npx tsc --noEmit && npm run build`

### Task 27: End-to-end validation

- **Action**: Validation
- **Implement**:
  1. `cd backend && pytest -v` — all existing + new tests pass; updated assertions reflect new envelope.
  2. `cd frontend && npx tsc --noEmit && npm run build` — TypeScript + production build.
  3. Manually verify: import a router in a REPL and check `app.exception_handlers` contains the `AppError` handler.
  4. `python -c "from app.main import app; from app.errors import AppError; print('AppError handler registered:', AppError in app.exception_handlers)"`
- **Validate**: All checks pass.

---

## Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| Renaming `UploadError` → `ApiError` breaks imports in 4 files (`api-client.ts`, `api-client-server.ts`, `UploadPanel.tsx`, `UploadProgress.tsx`, `DocumentList.tsx`) | Update all imports in the same commit; grep for `UploadError` first to confirm count |
| `add_exception_handler` for `AppError` catches subclasses — but FastAPI dependency exceptions propagate through the dependency resolver, not the request handler. Verified that the global handler IS called for exceptions raised in dependencies. | Manually test a 401 path with `curl -H "Authorization: invalid" /documents` after deploy |
| The `Retry-After` header is set in two places (the old inline `headers=...` in `routers/upload.py:44` and the new global handler). Removing the inline block is mandatory. | Task 10 explicitly removes the inline block |
| New `request.state.user_id` requires that `get_current_user` runs before any handler that reads it. Auth is on every protected route, so this is fine. | Manual test of a 4xx response that hits the global handler |
| `ErrorBanner` is rendered inside `ChatShell` (which is inside `CopilotKit`), so the banner is only visible when the sidebar is open. If the user closes the sidebar, an error is invisible. | Acceptable for MVP — the sidebar is the only surface where the user takes actions. Errors from `Header.signOut` would also be invisible since they happen outside the sidebar. Optional follow-up: move `ErrorBanner` to root layout for full visibility. |
| SSE `code` field in chat errors requires the backend to pass `code` through `_format_error_event`. The current code passes only `detail`. | Task 10 updates `_format_error_event` to accept and include `code` + `retry_after` |
| `AppError` raised from `get_current_user` will trigger the global handler — but `Request` is not currently in the dependency signature. The global handler doesn't need `Request` from the dependency; it gets `Request` automatically as the first handler arg. | No change to `get_current_user` signature needed for the handler itself. Task 3 adds `Request` to populate `state.user_id` for Langfuse. |
| The "soft-card" error style from `ImageRenderer` (used for failed `<img>`) is different from the inline `text-red-600` style used by 3 components. Task 22-24 remove the inline style in favor of the banner. Existing component tests don't exist (no frontend tests), so visual regression is manual. | Document the visual change in the report |
| `record_http_error` is called from the global handler which runs for every 4xx/5xx. This could spam Langfuse if a misbehaving client retries. | Langfuse already has built-in sampling; the `try/except` around the call ensures failures don't block responses. Acceptable for MVP. |

---

## Validation

```bash
# Backend
cd backend
pytest -v
python -c "from app.main import app; from app.errors import AppError; assert AppError in app.exception_handlers; print('OK')"
python -c "from app.errors import AppError, ErrorCode, http_exception_for; e = AppError(ErrorCode.RATE_LIMITED, 'test', 429, 60); h = http_exception_for(e); print(h.detail, h.headers)"

# Frontend
cd frontend
npx tsc --noEmit
npm run build
grep -r "UploadError" frontend/  # should return 0 matches
grep -r "ApiError" frontend/     # should show new usages
```

---

## Acceptance Criteria

- [ ] All API errors return `{"detail": "<msg>", "code": "<CODE>", "retry_after": <int|null>}` envelope
- [ ] All 4xx/5xx errors carry a non-null `code` string
- [ ] `Retry-After` HTTP header is set when `retry_after` is not null (preserved HTTP-spec compliance)
- [ ] `Retry-After` is also present in the response body (`retry_after` field)
- [ ] 401 errors carry distinct codes: `AUTH_MISSING_BEARER`, `AUTH_INVALID_TOKEN`, `AUTH_MISSING_CLAIM`
- [ ] Rate limit (429) carries code `RATE_LIMITED` and `retry_after`
- [ ] Quota exceeded (403) carries code `QUOTA_EXCEEDED`
- [ ] Chat SSE error events include `code` field
- [ ] All HTTP errors are logged to Langfuse as `http_error` events (best-effort, no blocking)
- [ ] Frontend `UploadError` is renamed to `ApiError` with `code` + `retryAfter` fields
- [ ] `getErrorMessage(err, fallback)` helper centralizes error → string conversion
- [ ] `ErrorContext` provider + `ErrorBanner` component replace ad-hoc inline error displays
- [ ] All 3 components (`UploadPanel`, `DocumentList`, `UploadProgress`) use `useError` instead of local `error` state
- [ ] `Header.signOut` is wrapped in try/catch with `useError`
- [ ] Chat agent throws `ApiError` (not plain `Error`) so chat errors flow through unified system
- [ ] `frontend/app/global-error.tsx` exists and renders app-styled fallback
- [ ] `frontend/app/error.tsx` exists for client render errors
- [ ] All existing backend tests pass with updated assertions
- [ ] ~20 new tests added (errors module + langfuse monitor + updated router assertions)
- [ ] `npx tsc --noEmit` passes
- [ ] `npm run build` succeeds
- [ ] No new top-level dependencies
- [ ] No code comments in new/modified files
