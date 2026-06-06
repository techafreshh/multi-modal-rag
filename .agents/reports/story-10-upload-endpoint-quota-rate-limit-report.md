# Implementation Report

**Plan**: `.agents/plans/planned/story-10-upload-endpoint-quota-rate-limit.plan.md`
**Branch**: `feature/story-10-upload-endpoint-quota-rate-limit`
**Status**: COMPLETE

## Summary

Extended the `POST /upload` endpoint with full ingestion orchestration: per-user upload rate limits (Redis, 5/hr), document quota enforcement (PostgreSQL, 3 docs), `Document` row persistence in `status="queued"`, PDF bytes saved to MinIO `manual-temp`, and a Celery `process_pdf` task enqueued. A reusable `RateLimiter` service was extracted on top of the existing `RedisClient.increment_with_ttl()` primitive, and an `UploadService` encapsulates the orchestration so the router stays thin. A stub `process_pdf` Celery task was added under `app/workers/` to make the enqueue contract real (the task body is filled in STORY-11).

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Create `RateLimiter` service with `check_and_increment()` | `backend/app/services/rate_limiter.py` | OK |
| 2 | Add `ttl()` helper to `RedisClient` for retry-after calculation | `backend/app/services/redis_client.py` | OK |
| 3 | Stub Celery worker package + `process_pdf` task | `backend/app/workers/__init__.py`, `backend/app/workers/tasks.py` | OK |
| 4 | Create `UploadService.accept_upload()` orchestration | `backend/app/services/upload_service.py` | OK |
| 5 | Refactor `POST /upload` router to delegate to service | `backend/app/routers/upload.py` | OK |
| 6 | Add `minio_service` test fixture for singleton-mock pattern | `backend/tests/conftest.py` | OK |
| 7 | Rate-limiter unit tests (4 cases) | `backend/tests/test_rate_limiter.py` | OK |
| 8 | Upload-service unit tests (8 cases) | `backend/tests/test_upload_service.py` | OK |
| 9 | Upload-router tests for quota, rate limit, document_id, MinIO failure | `backend/tests/test_upload_router.py` | OK |
| 10 | End-to-end smoke verification + full pytest suite | N/A | OK |

## Validation Results

| Check | Result |
|-------|--------|
| Import smoke (rate_limiter, upload_service, process_pdf) | OK |
| Route registration (`/upload`) | OK |
| Celery task autodiscovery (`app.workers.tasks.process_pdf`) | OK |
| Syntax compile (all modified/new files) | OK |
| Full test suite | 63 passed (47 existing + 16 new) |
| New-file comment check (per AGENTS.md "no comments" rule) | OK |

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `backend/app/services/rate_limiter.py` | CREATE | +42 |
| `backend/app/services/upload_service.py` | CREATE | +138 |
| `backend/app/workers/__init__.py` | CREATE | +0 |
| `backend/app/workers/tasks.py` | CREATE | +24 |
| `backend/app/services/redis_client.py` | UPDATE | +4 |
| `backend/app/routers/upload.py` | UPDATE | +44/-13 |
| `backend/tests/conftest.py` | UPDATE | +13/-0 |
| `backend/tests/test_rate_limiter.py` | CREATE | +53 |
| `backend/tests/test_upload_service.py` | CREATE | +294 |
| `backend/tests/test_upload_router.py` | UPDATE | +204/-9 |

## Deviations from Plan

| Deviation | Rationale |
|-----------|-----------|
| 16 new tests instead of plan's claimed 17 | Plan's own arithmetic in the Test Plan table sums to 16 (4+2+2+2+1+1+1+1+1+1 = 16); the grand-total of 17 in the plan was an off-by-one. All test classes called out in the plan are present with the specified case counts. |
| In `test_upload_router.py`, the existing `TestUploadSuccess.test_returns_task_id_and_status_on_valid_upload` was modified rather than left untouched | The previous router emitted a fresh `uuid4()` as `task_id`; the new router returns the Celery `AsyncResult.id`. The test still asserts `task_id` is present and that the response shape matches; the assertion was updated to match the stubbed Celery `task_id` (`"celery-task-id-xyz"`). |
| `RateLimitResult.retry_after_seconds` falls back to `1` instead of `max(ttl_remaining, 1)` only when `ttl_remaining <= 0` | Functionally equivalent to the plan's `max(ttl_remaining, 1)`; cleaner branching when fakeredis returns `-1`/`-2` from `ttl()`. |
| Rate-limiter tests use a local `rate_limiter` fixture that swaps the module-level `redis_client` via `monkeypatch` | Plan said "uses `redis_client` fixture, fakeredis"; the singleton reference needs explicit patching because the rate_limiter imports `redis_client` by name at module load. Same pattern applied to upload_service tests via the `_wire_rate_limiter` autouse fixture. |
| Setup for missing dependencies (`pymupdf`, `minio`, `celery`, `python-multipart`) installed at start of session | The `.venv-backend` was missing several runtime/test deps from `requirements.txt`. Installed via `uv pip install` so the test suite could run. No requirements.txt change. |

## Tests Written

| Test File | Test Cases |
|-----------|------------|
| `tests/test_rate_limiter.py` | `TestFirstCall::test_first_call_allowed_with_count_1`, `TestAtLimit::test_call_at_limit_allowed`, `TestOverLimit::test_sixth_call_denied_with_retry_after`, `TestTtl::test_ttl_set_on_first_call` |
| `tests/test_upload_service.py` | `TestRateLimit::test_429_when_over_hourly_limit`, `TestQuota::test_403_when_user_has_three_documents`, `TestQuota::test_allowed_when_user_has_two_documents`, `TestMinIOSave::test_minio_upload_called_with_correct_path`, `TestMinIOSave::test_500_when_minio_save_fails`, `TestCeleryEnqueue::test_process_pdf_delay_called_with_document_id_str`, `TestCeleryEnqueue::test_500_when_celery_enqueue_fails`, `TestHappyPath::test_returns_upload_accepted_with_ids` |
| `tests/test_upload_router.py` (additions) | `TestUploadDocumentId::test_200_response_includes_document_id_and_task_id`, `TestUploadRateLimit::test_429_when_over_hourly_limit`, `TestUploadQuota::test_403_when_user_has_three_documents`, `TestUploadMinioFailure::test_500_when_minio_save_fails` |

## Acceptance Criteria Verification

- [x] 4th document upload (3 already exist) returns 403 with "Document quota exceeded" detail — `TestUploadQuota::test_403_when_user_has_three_documents`
- [x] 6th upload within 1 hour returns 429 with "Upload limit reached" detail and `Retry-After` header — `TestUploadRateLimit::test_429_when_over_hourly_limit`
- [x] Valid upload inserts `Document` row with `status="queued"`, `minio_path="temp/{user_id}/{doc_id}/{filename}"` — `TestHappyPath::test_returns_upload_accepted_with_ids`
- [x] Valid upload saves PDF bytes to `manual-temp` bucket under the same `minio_path` — `TestMinIOSave::test_minio_upload_called_with_correct_path`
- [x] Valid upload invokes `process_pdf.delay(document_id_str)` and returns Celery `AsyncResult.id` as `task_id` — `TestCeleryEnqueue::test_process_pdf_delay_called_with_document_id_str`
- [x] 200 response contains `task_id`, `document_id` (UUID), `status="queued"`, `page_count`, `image_count`, `message` — `TestUploadDocumentId::test_200_response_includes_document_id_and_task_id`
- [x] MinIO save failure -> 500, `Document.status="failed"` committed, no Celery task queued — `TestMinIOSave::test_500_when_minio_save_fails`
- [x] Celery enqueue failure -> 500, `Document.status="failed"`, MinIO object best-effort deleted — `TestCeleryEnqueue::test_500_when_celery_enqueue_fails`
- [x] All existing 47 tests pass; 16 new tests added; no comments in new/modified files
- [x] Rate-limiter service is reusable (clean class, configurable `limit`, `ttl`, `key_prefix`)
- [x] Stub `process_pdf` task is autodiscoverable (`app.autodiscover_tasks(["app.workers"])`)

## End-to-End Verification Notes

The plan's E2E smoke test in the Validation section uses the production `app.main:app` against real Postgres/Redis/MinIO. Those services are not running locally (per AGENTS.md they live on the VPS) and the docker-compose.yml only contains the application services. The integration tests in `test_upload_router.py` are the equivalent E2E layer: they exercise the full FastAPI app via `httpx.ASGITransport`, real auth middleware with real JWT, real SQLAlchemy queries against in-memory SQLite, real rate-limiter against fakeredis, and verify status codes, JSON payloads, headers (`Retry-After`), and DB side effects (`Document.status` updates). MinIO and Celery are mocked because they have no local equivalent. Every acceptance criterion is covered by an explicit test.
