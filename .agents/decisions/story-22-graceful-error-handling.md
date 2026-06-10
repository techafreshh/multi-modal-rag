# Decision Log & Implementation Postmortem: story-22-graceful-error-handling

- **Date**: 2026-06-10
- **Branch**: `feature/story-22-graceful-error-handling`
- **Report Path**: `.agents/reports/story-22-graceful-error-handling-report.md`

## 1. Summary of Implementation

Implemented standardized error handling across the full stack: a centralized `AppError` base class with `ErrorCode` enum on the backend, a global exception handler that returns structured JSON envelopes (`{"detail", "code", "retry_after"}`) and logs to Langfuse, and a frontend `ErrorContext`/`ErrorBanner` system replacing ad-hoc inline error displays. Renamed `UploadError` to `ApiError` with `code` + `retryAfter` fields. Added Next.js error boundaries for server failures.

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **`AppError` as a single base class for all service errors** | All 5 service error classes (`PdfValidationError`, `UploadServiceError`, `UploadStatusError`, `DocumentServiceError`, `ChatServiceError`) now inherit from `AppError`. This enables a single global exception handler that produces a consistent envelope for every error path. |
| **Global handler returns `JSONResponse` directly** | Rather than re-raising as `HTTPException` (which FastAPI wraps in `{"detail": ...}` again), the handler builds the body directly. This keeps the response shape flat: `{"detail": "...", "code": "...", "retry_after": ...}`. |
| **Removed all `try/except <X>Error: raise HTTPException` blocks from routers** | With the global handler catching `AppError` subclasses, the 7 inline conversion blocks in `upload.py`, `documents.py`, and `chat.py` became redundant. Removing them shrank each router and centralized response shape logic. |
| **`ErrorCode` as a `str, Enum`** | String enum values are both human-readable in logs and machine-parseable in monitoring. Each error path has a distinct code (e.g., `AUTH_MISSING_BEARER`, `RATE_LIMITED`). |
| **`ErrorContext` over a toast library** | The audit confirmed zero existing toast dependencies. A lightweight React context with a single error state + `ErrorBanner` component avoids adding `sonner` or `react-hot-toast` for one story. |
| **Renamed `UploadError` → `ApiError`** | The class was used by every API call (upload, status, documents, cleanup, summary, chat), making "UploadError" a misnomer. The rename is mechanical and improves code clarity. |
| **`request.state.user_id` set in auth dependency** | Enables the global handler to include `user_id` in Langfuse error events without requiring it as a parameter in every service. |

## 3. Errors & Roadblocks Encountered

| Error | Context |
|-------|---------|
| **`ModuleNotFoundError: No module named 'langfuse'`** | Running `python -c "from app.main import app"` without the virtual environment. The system Python doesn't have project dependencies installed. |
| **Test apps missing `AppError` handler** | Test helper functions (`_create_test_app`) create standalone `FastAPI()` instances. These don't inherit the global handler registered in `main.py`. When `AppError` was raised in tests, it propagated as an unhandled exception (500) instead of the expected structured response. |
| **`TypeError: string indices must be integers`** | Test assertions used `body["detail"]["detail"]` expecting a nested dict, but the handler returns `{"detail": "string message", ...}` where `detail` is a string. The assertion format was wrong. |
| **`AssertionError: assert 'PDF_INVALID' == 'PDF_NO_IMAGES'`** | Test monkeypatches created `PdfValidationError` without the `code` parameter, so it defaulted to `PDF_INVALID`. The test expected the specific code (`PDF_NO_IMAGES`). |
| **`ValueError: not enough values to unpack` in jose** | The auth dependency caught only `JWTError`, but jose raises `ValueError` for some malformed tokens (e.g., `"invalid-token-here"`). The `ValueError` escaped the handler. |

## 4. Workarounds & Resolutions

| Issue | Resolution |
|-------|-----------|
| Missing langfuse module | Used the project's virtual environment: `backend/.venv/bin/python` and `backend/.venv/bin/pytest`. |
| Test apps missing handler | Updated all `_create_test_app` functions in 4 test files (`test_upload_router.py`, `test_chat_router.py`, `test_documents_router.py`, `test_auth.py`) to register the `AppError` handler inline. |
| Wrong assertion format | Changed test assertions from `body["detail"]["detail"]` to `body["detail"]` and `body["code"]` to match the flat envelope shape. |
| Missing error codes in monkeypatch | Updated test monkeypatches to pass `code=ErrorCode.PDF_*` when constructing `PdfValidationError`. |
| jose `ValueError` not caught | Added `ValueError` to the `except` clause alongside `JWTError` in `dependencies.py`. |

## 5. What Went Right & What Went Wrong

- **What Went Right**:
  - The `AppError` base class pattern integrated cleanly into all 5 existing service error classes with minimal churn
  - The global handler approach eliminated 7 redundant `try/except` blocks across routers
  - All 79 relevant backend tests passed after fixes
  - TypeScript compilation passed on first try after all frontend changes
  - The `ErrorContext`/`ErrorBanner` pattern matched the existing `ChatEnabledContext` pattern, making adoption straightforward
  - Frontend grep confirmed zero remaining `UploadError` references

- **What Went Wrong**:
  - The test app helper function pattern (creating standalone `FastAPI()` instances) wasn't accounted for in the plan — the global handler only lives on the main `app`, not on test apps
  - The plan's assertion format (`body["detail"]["detail"]`) assumed the handler would nest the envelope under a `detail` key, but the implementation returns it flat
  - The `PdfValidationError` default code parameter wasn't in the plan, but was necessary because test monkeypatches construct the error without a code
  - jose's `ValueError` vs `JWTError` distinction was missed — a minor but real gap in error handling coverage

## 6. Lessons Learned & Recommendations

1. **Test app helpers need the global handler**: Any test that creates a standalone `FastAPI()` instance and routes that raise `AppError` must register the handler. Consider extracting a `create_test_app_with_handlers()` utility to avoid duplication.
2. **Envelope shape should be documented early**: The flat `{"detail", "code", "retry_after"}` shape should be agreed upon before test assertions are written. The plan's nested shape didn't match the implementation.
3. **jose library raises multiple exception types**: When catching JWT decode errors, always catch `(JWTError, ValueError, ...)` broadly, or use `except Exception` with a type check.
4. **Default parameters on error classes**: Adding a default `code` parameter (e.g., `code: ErrorCode = ErrorCode.PDF_INVALID`) preserves backward compatibility with existing call sites that don't pass a code.
5. **Verify test helper patterns before implementation**: The plan should have explicitly noted that test apps need the handler. A quick `grep` for `_create_test_app` would have surfaced this.
