# Implementation Report

**Plan**: `.agents/plans/story-09-pymupdf-pre-validation.plan.md`
**Branch**: `feature/story-09-pymupdf-pre-validation`
**Status**: COMPLETE

## Summary

Implemented `PdfValidator` service + `POST /upload` endpoint that authenticates the
caller, validates file size and PDF structure (page count, image presence) using
PyMuPDF, and returns the PRD-spec error responses (400/413) and a stub `task_id`
UUID4 on success. The router is registered on the FastAPI app.

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Create `PdfValidator` service (validator, exception, result, singleton) | `backend/app/services/pdf_validator.py` | DONE |
| 2 | Create routers package marker | `backend/app/routers/__init__.py` | DONE |
| 3 | Create `POST /upload` router | `backend/app/routers/upload.py` | DONE |
| 4 | Register upload router in FastAPI app | `backend/app/main.py` | DONE |
| 5 | `PdfValidator` unit tests (7 cases) | `backend/tests/test_pdf_validator.py` | DONE |
| 6 | Upload router tests (7 cases) | `backend/tests/test_upload_router.py` | DONE |
| 7 | End-to-end smoke + full pytest | n/a | DONE |

## Validation Results

| Check | Result |
|-------|--------|
| Import smoke (validator + router) | PASS |
| Router registered on `app.main` (`/upload` in `app.routes`) | PASS |
| Full test suite | PASS (47/47 — 33 pre-existing + 14 new) |
| E2E smoke test (5 scenarios) | PASS |

E2E smoke test results against the live FastAPI app via `httpx.ASGITransport`:

| Scenario | Expected | Actual |
|----------|----------|--------|
| POST /upload with no Authorization header | 401 or 422 | 422 |
| POST /upload with invalid Bearer token | 401 | 401 |
| POST /upload with > 100MB body | 413 + "Max size" detail | 413 + correct detail |
| POST /upload with non-PDF bytes | 400 + "Invalid PDF file" | 400 + correct detail |
| POST /upload with valid 3-page image PDF | 200 + task_id (UUID4) + page_count=3 + image_count=3 | 200 + correct payload |

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `backend/app/services/pdf_validator.py` | CREATE | +66 |
| `backend/app/routers/__init__.py` | CREATE | +0 |
| `backend/app/routers/upload.py` | CREATE | +33 |
| `backend/app/main.py` | UPDATE | +2 |
| `backend/tests/test_pdf_validator.py` | CREATE | +102 |
| `backend/tests/test_upload_router.py` | CREATE | +167 |

## Deviations from Plan

1. **`pymupdf.FileDataError` instead of bare exception in `PdfValidator.validate()`**
   - The plan said "On open exception → raise `PdfValidationError(...)`".
   - `pymupdf.open(stream=...)` raises `pymupdf.FileDataError` (a `RuntimeError` subclass)
     on malformed bytes. The implementation catches that specific exception to avoid
     silently swallowing unrelated errors (e.g., MemoryError). The acceptance criteria
     ("raises `PdfValidationError(status_code=400)` on malformed/truncated PDF bytes")
     are still met.

2. **Both `validate_size` and `validate` are wrapped in the router's `try/except`**
   - The plan's router code wrapped only `validate()`; the test contract (`test_413_when_file_exceeds_size_limit`)
     and the acceptance criterion ("`POST /upload` returns 413 with the PRD-spec message when file exceeds size limit")
     required mapping the size error to HTTP 413. The router wraps both calls in a single
     `try/except PdfValidationError` block to satisfy both.

3. **Truncation strategy in `test_raises_400_for_truncated_pdf`**
   - The plan said "truncate bytes". Naive `data[:len(data)//2]` is forgiving in PyMuPDF
     (it recovers pages from the readable portion and emits only a stderr warning).
     The test truncates to the first 50 bytes to force a deterministic `FileDataError`.

## Tests Written

| Test File | Test Cases |
|-----------|------------|
| `backend/tests/test_pdf_validator.py` | `test_raises_413_when_oversize`, `test_accepts_exact_limit_size`, `test_returns_page_count_and_image_count_for_valid_pdf`, `test_raises_400_for_too_many_pages`, `test_raises_400_for_no_images`, `test_raises_400_for_invalid_pdf_bytes`, `test_raises_400_for_truncated_pdf` |
| `backend/tests/test_upload_router.py` | `test_missing_header_raises_401_or_422`, `test_invalid_token_raises_401`, `test_413_when_file_exceeds_size_limit`, `test_400_when_too_many_pages`, `test_400_when_no_images`, `test_400_when_invalid_pdf`, `test_returns_task_id_and_status_on_valid_upload` |

## Notes

- Venv bootstrap: `pymupdf==1.27.2.3` and `python-multipart==0.0.32` were installed
  via `uv pip install` into `backend/.venv` to satisfy `import pymupdf` (declared in
  `requirements.txt:22`) and FastAPI's multipart requirement.
- No code comments were added to any new/modified file.
- The `task_id` returned in the success response is a fresh `uuid.uuid4()` stub.
  STORY-10 (quota/rate-limit/MinIO temp) and STORY-11 (Celery enqueue) will wire this
  UUID to a real Celery task.
