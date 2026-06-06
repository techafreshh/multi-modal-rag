# Plan: Build Upload Endpoint with Quota and Rate Limit Checks

## Summary

Extend the existing `POST /upload` endpoint (currently validation-only per STORY-09) to enforce per-user **upload rate limits** (Redis, 5/hr) and **document quotas** (PostgreSQL, 3 docs), persist a `Document` row in `status="queued"`, save the PDF bytes to MinIO `manual-temp`, and enqueue a Celery `process_pdf` task. A thin `upload_service.py` orchestrates the side effects; a new `rate_limiter.py` encapsulates the Redis INCR-with-TTL contract for reuse. A stub `process_pdf` Celery task is added so the enqueue is real and STORY-11 can fill in the body.

## User Story

> As a user
> I want upload quotas and rate limits enforced
> So that the system remains fair and my VPS resources are protected

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Backend upload service, Backend router, Celery bootstrap (stub), Backend tests |
| Jira Issue | STORY-10 |
| Blocked by | STORY-02, STORY-03, STORY-06, STORY-08, STORY-09 |
| Blocks | STORY-11, STORY-12, STORY-13 |

---

## Patterns to Follow

### Service singleton + guard (rate_limiter)
```python
# SOURCE: backend/app/services/redis_client.py:6-64
class RedisClient:
    def __init__(self) -> None:
        self._client: aioredis.Redis | None = None
        self._ready: bool = False
    ...
    async def increment_with_ttl(self, key: str, ttl: int = 3600) -> int:
        client = self._ensure_connected()
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, ttl)
        return count
```
Reuse `redis_client.increment_with_ttl()` for the atomic counter. The rate-limiter service adds domain logic (limit check, retry-after calculation) on top.

### Thumbnail of "thin router, fat service"
```python
# SOURCE: backend/app/routers/upload.py:12-29
@router.post("")
async def upload_pdf(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    data = await file.read()
    try:
        pdf_validator.validate_size(len(data))
        result = pdf_validator.validate(data)
    except PdfValidationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    return {...}
```
Router stays thin; orchestration moves to `upload_service.accept_upload()`.

### Error class with `status_code` -> `HTTPException`
```python
# SOURCE: backend/app/services/pdf_validator.py:7-11
class PdfValidationError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
```
Mirror with `UploadServiceError(message, status_code, retry_after=None)`. Router maps one class to `HTTPException`.

### Pydantic return value from service
```python
# SOURCE: backend/app/services/pdf_validator.py:14-16
class PdfValidationResult(BaseModel):
    page_count: int
    image_count: int
```
Use a `UploadAccepted` pydantic model for the service return.

### Auth dependency injection
```python
# SOURCE: backend/app/dependencies.py:11-37
async def get_current_user(authorization: str = Header(...), session: AsyncSession = Depends(get_session)) -> User:
```
Already in place; no changes needed.

### MinIO call from async via `to_thread`
- Story-08 decision: "callers wrap with `await asyncio.to_thread()`". Apply to `minio_service.upload_file()`.

### Per-test FastAPI app + `dependency_overrides` + `httpx.ASGITransport`
```python
# SOURCE: backend/tests/test_upload_router.py:17-25
def _create_test_app(db_session: AsyncSession) -> FastAPI:
    app = FastAPI()
    async def _mock_session(): yield db_session
    app.dependency_overrides[get_session] = _mock_session
    app.include_router(upload.router)
    return app
```

### Stub Celery task in a workers package
- Celery's `app.autodiscover_tasks(["app.workers"])` (in `celery_worker.py:22`) already scans `app/workers/`. Adding `app/workers/__init__.py` + `tasks.py` activates autodiscovery. STORY-11 fills the body.

### Config - all quotas already present
```python
# SOURCE: backend/app/config.py:25-28
max_documents_per_user: int = 3
max_pages_per_document: int = 10
max_file_size_mb: int = 100
max_uploads_per_hour: int = 5
```

### No code comments rule
Project-wide; per AGENTS.md: "DO NOT ADD ANY COMMENTS unless asked". All test names and method docstrings must convey intent without comments.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/rate_limiter.py` | CREATE | `RateLimiter` class with `check_and_increment(user_id, limit, ttl=3600) -> RateLimitResult` (allowed/count/retry_after). Singleton, no client state. |
| `backend/app/services/upload_service.py` | CREATE | Orchestration: `accept_upload(user, filename, data, page_count, image_count) -> UploadAccepted`. Handles quota check, `Document` insert, MinIO save (via `to_thread`), Celery enqueue. Raises `UploadServiceError`. |
| `backend/app/services/__init__.py` | UPDATE (no-op) | Confirms package marker (already exists, empty). |
| `backend/app/workers/__init__.py` | CREATE | Empty package marker for Celery autodiscovery. |
| `backend/app/workers/tasks.py` | CREATE | Stub `process_pdf(document_id: str)` task: sets `Document.status="parsing"`, sleeps 1s, returns. Real body in STORY-11. |
| `backend/app/routers/upload.py` | UPDATE | Replace inline `pdf_validator` calls with a single `upload_service.accept_upload(...)` call. Map `UploadServiceError` -> `HTTPException`. |
| `backend/app/main.py` | UPDATE | No-op change (rate limiter is stateless; no lifespan wiring needed). |
| `backend/tests/conftest.py` | UPDATE | Add `minio_service` fixture: bypass `connect()`, replace `minio_service._client` with `MagicMock`, set `_ready=True`. |
| `backend/tests/test_rate_limiter.py` | CREATE | Unit tests against `redis_client` fixture (fakeredis). |
| `backend/tests/test_upload_service.py` | CREATE | Unit tests with mocked `minio_service`, `Celery.send_task`, in-memory DB. |
| `backend/tests/test_upload_router.py` | UPDATE | Add 403 (quota), 429 (rate limit), 200-with-document-id cases; keep existing 7 cases. |

---

## Tasks

### Task 1: Create `RateLimiter` service
- **File**: `backend/app/services/rate_limiter.py`
- **Action**: CREATE
- **Implement**:
  - `class RateLimitResult(BaseModel)`: `allowed: bool`, `count: int`, `limit: int`, `retry_after_seconds: int`.
  - `class RateLimiter`:
    - `async def check_and_increment(self, user_id: uuid.UUID, limit: int, ttl: int = 3600, key_prefix: str = "upload_count") -> RateLimitResult`:
      - `key = f"{key_prefix}:{user_id}"`
      - `count = await redis_client.increment_with_ttl(key, ttl)` (uses `redis_client.py:36-41`).
      - If `count > limit`:
        - `ttl_remaining = await redis_client._client.ttl(key)` (private; or add `ttl()` helper if cleaner).
        - Return `RateLimitResult(allowed=False, count=count, limit=limit, retry_after_seconds=max(ttl_remaining, 1))`.
      - Else: `RateLimitResult(allowed=True, count=count, limit=limit, retry_after_seconds=0)`.
  - Module singleton: `rate_limiter = RateLimiter()`.
- **Validate**: `cd backend && python -c "from app.services.rate_limiter import rate_limiter; print('OK')"`

### Task 2: Add `ttl()` helper to `RedisClient` (if needed)
- **File**: `backend/app/services/redis_client.py`
- **Action**: UPDATE (additive only)
- **Implement**: Add `async def ttl(self, key: str) -> int` that wraps `client.ttl(key)`. Returns the seconds remaining, or `-2` if missing / `-1` if no expiry.
- **Validate**: `cd backend && pytest tests/test_redis_client.py -v`

### Task 3: Stub Celery worker package + task
- **File**: `backend/app/workers/__init__.py`
- **Action**: CREATE (empty)
- **Validate**: `ls backend/app/workers/`

- **File**: `backend/app/workers/tasks.py`
- **Action**: CREATE
- **Implement**:
  - `from celery_worker import app` (the Celery app instance).
  - `from sqlalchemy import select, update` and async session factory.
  - `@app.task(name="app.workers.tasks.process_pdf", bind=True, max_retries=0) def process_pdf(self, document_id: str) -> dict`:
    - Stub body: open an async session, `update(Document).where(Document.id == uuid.UUID(document_id)).values(status="parsing")`, commit, return `{"document_id": document_id, "status": "parsing"}`.
    - Note: real Docling->caption->embed pipeline lands in STORY-11/12/13/14. This stub only proves the contract works and exercises `Document.status` mutation.
  - Handle the async-in-sync-task case: define a private `asyncio.run(_async_update(...))` helper inside the task. STORY-11 will replace this with proper Celery async-bridge.
- **Validate**: `cd backend && python -c "from app.workers.tasks import process_pdf; print(process_pdf.name)"`

### Task 4: Create `UploadService` orchestration
- **File**: `backend/app/services/upload_service.py`
- **Action**: CREATE
- **Implement**:
  - `class UploadServiceError(Exception)`: `__init__(self, message, status_code, retry_after: int | None = None)`; expose `message`, `status_code`, `retry_after`.
  - `class UploadAccepted(BaseModel)`: `document_id: uuid.UUID`, `task_id: str`, `page_count: int`, `image_count: int`.
  - `class UploadService`:
    - `async def accept_upload(self, *, session: AsyncSession, user: User, filename: str, data: bytes, page_count: int, image_count: int) -> UploadAccepted`:
      1. **Rate limit** - `result = await rate_limiter.check_and_increment(user.id, settings.max_uploads_per_hour)`. If `not result.allowed`: raise `UploadServiceError(f"Upload limit reached: {settings.max_uploads_per_hour} uploads per hour exceeded. Retry in {result.retry_after_seconds // 60 + 1} minutes.", 429, retry_after=result.retry_after_seconds)`.
      2. **Quota** - `count_q = select(func.count()).select_from(Document).where(Document.user_id == user.id)`. If `count >= settings.max_documents_per_user`: raise `UploadServiceError("Document quota exceeded. Max 3 documents allowed. Delete an existing document first.", 403)`.
      3. **Persist Document** - `doc = Document(user_id=user.id, filename=filename, page_count=page_count, status="queued", minio_path=f"temp/{user.id}/{doc.id}/{filename}")`. `session.add(doc)`, `await session.flush()`.
      4. **Save to MinIO** - `await asyncio.to_thread(minio_service.upload_file, settings.minio_bucket_temp, doc.minio_path, data, len(data))`. On `S3Error`/`Exception`: update `doc.status="failed"`, commit, raise `UploadServiceError("Failed to store upload. Please retry.", 500)`.
      5. **Enqueue Celery** - `from app.workers.tasks import process_pdf; async_result = process_pdf.delay(str(doc.id))`. On `Exception`: update `doc.status="failed"`, attempt `minio_service.delete_object(...)` (best-effort, sync, no `await`), commit, raise `UploadServiceError("Failed to enqueue processing task.", 500)`.
      6. `await session.commit()`.
      7. Return `UploadAccepted(document_id=doc.id, task_id=async_result.id, page_count=page_count, image_count=image_count)`.
  - Module singleton: `upload_service = UploadService()`.
- **Mirror**: `backend/app/services/auth.py:7-28` (stateless singleton).
- **Validate**: `cd backend && python -c "from app.services.upload_service import upload_service; print('OK')"`

### Task 5: Refactor `POST /upload` router
- **File**: `backend/app/routers/upload.py`
- **Action**: UPDATE (replace body)
- **Implement**:
  - New imports: `from app.services.upload_service import UploadServiceError, upload_service`.
  - Handler body:
    - `data = await file.read()`
    - `try: pdf_validator.validate_size(len(data)); result = pdf_validator.validate(data)` (preserves size/page/image errors with 413/400).
    - Wrap the `accept_upload` call in `try/except UploadServiceError as e: raise HTTPException(status_code=e.status_code, detail=e.message, headers={"Retry-After": str(e.retry_after)} if e.retry_after else None)`.
    - `accepted = await upload_service.accept_upload(session=session, user=current_user, filename=file.filename or "document.pdf", data=data, page_count=result.page_count, image_count=result.image_count)`. Note: `session` injected via `Depends(get_session)`.
    - Return `{task_id: accepted.task_id, document_id: str(accepted.document_id), status: "queued", message: "Document accepted for processing.", page_count: accepted.page_count, image_count: accepted.image_count}`.
- **Validate**: `cd backend && python -c "from app.routers.upload import router; print('OK')"`

### Task 6: Add `minio_service` test fixture
- **File**: `backend/tests/conftest.py`
- **Action**: UPDATE (additive)
- **Implement**:
  ```python
  @pytest_asyncio.fixture
  async def minio_service():
      from app.services.minio_service import minio_service as _svc
      mock = MagicMock()
      _svc._client = mock
      _svc._ready = True
      yield _svc, mock
      _svc._ready = False
      _svc._client = None
  ```
- **Validate**: `cd backend && pytest tests/test_minio_service.py -v` (existing tests still pass)

### Task 7: Rate-limiter unit tests
- **File**: `backend/tests/test_rate_limiter.py`
- **Action**: CREATE
- **Implement** (uses `redis_client` fixture, fakeredis):
  - `TestFirstCall`:
    - `test_first_call_allowed_with_count_1`: increments `upload_count:{user_id}`; returns `allowed=True, count=1, limit=5, retry_after=0`.
  - `TestAtLimit`:
    - `test_call_at_limit_allowed`: 5th call returns `allowed=True, count=5`.
  - `TestOverLimit`:
    - `test_sixth_call_denied_with_retry_after`: 6th call returns `allowed=False, count=6, retry_after>0`.
  - `TestTtl`:
    - `test_ttl_set_on_first_call`: fakeredis `ttl(key) > 0` after first increment.
- **Validate**: `cd backend && pytest tests/test_rate_limiter.py -v`

### Task 8: Upload-service unit tests
- **File**: `backend/tests/test_upload_service.py`
- **Action**: CREATE
- **Implement** (uses `db_session`, `redis_client`, `minio_service`, `make_test_token` fixtures; mocks `app.workers.tasks.process_pdf.delay`):
  - `TestRateLimit`:
    - `test_429_when_over_hourly_limit`: pre-load Redis with 5 increments; expect `UploadServiceError(status_code=429, retry_after>0)`.
  - `TestQuota`:
    - `test_403_when_user_has_three_documents`: insert 3 `Document` rows for `user.id`; expect `UploadServiceError(status_code=403)`.
    - `test_allowed_when_user_has_two_documents`: insert 2; expect `UploadAccepted` with valid UUIDs.
  - `TestMinIOSave`:
    - `test_minio_upload_called_with_correct_path`: assert `mock.put_object` called with `bucket_name="manual-temp"`, `object_name=f"temp/{user_id}/{doc_id}/{filename}"`, `length=len(data)`.
    - `test_500_when_minio_save_fails`: configure mock `put_object` to raise `S3Error(...)`; expect `UploadServiceError(status_code=500)` and `Document.status="failed"` committed.
  - `TestCeleryEnqueue`:
    - `test_process_pdf_delay_called_with_document_id_str`: assert `process_pdf.delay.assert_called_once_with(str(document_id))`.
    - `test_500_when_celery_enqueue_fails`: configure mock `.delay` to raise; expect `UploadServiceError(500)` and `minio_service.delete_object` called (best-effort cleanup).
  - `TestHappyPath`:
    - `test_returns_upload_accepted_with_ids`: returns `UploadAccepted` with `document_id` (UUID), `task_id` (str, non-empty), `page_count`, `image_count`.
- **Validate**: `cd backend && pytest tests/test_upload_service.py -v`

### Task 9: Update upload-router tests
- **File**: `backend/tests/test_upload_router.py`
- **Action**: UPDATE (additive, preserve existing 7 tests)
- **Implement**: Add `TestUploadRateLimit`, `TestUploadQuota`, `TestUploadDocumentId`:
  - `test_429_when_over_hourly_limit`: pre-populate Redis via `redis_client` fixture; expect 429 with `detail` containing "Upload limit reached" and `Retry-After` header.
  - `test_403_when_user_has_three_documents`: insert 3 `Document` rows; expect 403 with quota message.
  - `test_200_response_includes_document_id_and_task_id`: valid upload; expect `document_id` is a UUID and `task_id` is a non-empty string.
  - `test_500_when_minio_save_fails`: monkeypatch `minio_service.upload_file` to raise; expect 500.
- **Mirror**: existing test patterns in `test_upload_router.py:17-25` (FastAPI test app, `dependency_overrides`).
- **Validate**: `cd backend && pytest tests/test_upload_router.py -v`

### Task 10: End-to-end verification
- **Action**: N/A
- **Implement**:
  - Run full pytest suite; confirm zero regressions.
  - Import-smoke: `from app.services.upload_service import upload_service; from app.workers.tasks import process_pdf; print('OK')`.
  - Verify route: `from app.main import app; print([r.path for r in app.routes if 'upload' in r])`.
- **Validate**:
  ```bash
  cd backend && pytest -v
  cd backend && python -c "from app.main import app; print(sorted(r.path for r in app.routes))"
  ```

---

## Validation

```bash
# Import smoke
cd backend && python -c "from app.services.rate_limiter import rate_limiter; from app.services.upload_service import upload_service; from app.workers.tasks import process_pdf; print('OK')"

# Router registered
cd backend && python -c "from app.main import app; print([r.path for r in app.routes if 'upload' in r])"

# Full test suite (target: existing 47 + 17 new = 64)
cd backend && pytest -v

# E2E smoke test against FastAPI ASGI transport
cd backend && python -c "
import asyncio
from httpx import ASGITransport, AsyncClient
from app.main import app
from tests.conftest import TEST_NEXTAUTH_SECRET
from jose import jwt
async def go():
    token = jwt.encode({'github_id':'42','sub':'42','email':'t@e.com','name':'T'}, TEST_NEXTAUTH_SECRET, algorithm='HS256')
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as c:
        r = await c.post('/upload', headers={'Authorization': f'Bearer {token}'}, files={'file':('x.pdf', b'%PDF-1.4 ok', 'application/pdf')})
        print(r.status_code, r.json())
asyncio.run(go())
"
```

---

## Acceptance Criteria

- [ ] 4th document upload (3 already exist) -> 403 with "Document quota exceeded" detail
- [ ] 6th upload within 1 hour (5 already counted) -> 429 with "Upload limit reached... Retry in N minutes" detail and `Retry-After` header
- [ ] Valid upload -> `Document` row inserted with `status="queued"`, `minio_path="temp/{user_id}/{doc_id}/{filename}"`
- [ ] Valid upload -> PDF bytes saved to `manual-temp` bucket under the same `minio_path`
- [ ] Valid upload -> `app.workers.tasks.process_pdf.delay(document_id_str)` invoked and Celery `AsyncResult.id` returned as `task_id`
- [ ] 200 response contains `task_id` (non-empty str), `document_id` (UUID4), `status="queued"`, `page_count`, `image_count`, `message`
- [ ] MinIO save failure -> 500, `Document.status="failed"` committed, no Celery task queued
- [ ] Celery enqueue failure -> 500, `Document.status="failed"` committed, MinIO object best-effort deleted
- [ ] All existing 47 tests pass; >= 17 new tests added; no comments in any new/modified file
- [ ] Rate-limiter service is reusable for future chat rate limiting (clean interface)
- [ ] Stub `process_pdf` task is autodiscoverable (`app.autodiscover_tasks(["app.workers"])` in `celery_worker.py:22`)

---

## Key Design Decisions

1. **Service-per-file for rate limiter** - Future chat rate limit (STORY-22) needs the same primitive; isolating `RateLimiter` keeps it reusable. Mirrors `redis_client`, `minio_service`, `qdrant_setup` one-class-per-file convention.
2. **Stub `process_pdf` task in STORY-10** - Confirmed in Q&A. The Celery contract (`task_id`, `.delay(document_id)`) becomes real, so STORY-11 only fills the body. Autodiscovery via `app.workers` is already configured.
3. **Rate-limit check before quota check** - Redis is sub-ms; Postgres COUNT is ~5-10 ms on this dataset. Cheap-fail ordering matches PRD guidance.
4. **`Document` row inserted before MinIO save** - Establishes FK target for `images` rows (STORY-13) and gives cleanup a stable identifier if MinIO or Celery fails.
5. **MinIO save failure marks `Document.status="failed"` and returns 500** - Avoids orphan MinIO temp without a DB record (no way to clean up later). Mirrors PRD's "no silent failures" principle.
6. **Celery enqueue failure does best-effort MinIO cleanup** - If we can't process the file, the temp bytes should be removed. Best-effort: `minio_service.delete_object` wrapped in `try/except` so a delete failure doesn't mask the original 500.
7. **`document_id` added to response payload** - Confirmed in Q&A. Frontend uses it for `GET /upload/status/{document_id}` polling (STORY-20) and `DELETE /documents/{id}` (STORY-21). `task_id` remains for Celery observability.
8. **No new config fields** - All limits (`max_documents_per_user`, `max_uploads_per_hour`) and bucket names already exist in `config.py:25-28` and `config.py:15-16`.
9. **Sync `minio_service.upload_file` via `asyncio.to_thread`** - Story-08 decision; preserves the sync MinIO SDK in async route context.
10. **No `chat_enabled:{user_id}` Redis flag in this story** - PRD §7 Feature 2 step 7 says the Celery task sets it on completion. STORY-11 will own that flag write. STORY-10 only sets `Document.status="queued"` in Postgres.

---

## Risks

| Risk | Mitigation |
|------|------------|
| Race condition: 2 concurrent uploads each see `count=2` and both pass | Acceptable for MVP; rare double-count converges on next failed processing or user's manual delete. Could add Redis Lua script for atomic check-and-set; deferred. |
| Race condition: quota check passes but Document insert fails | Unlikely (no unique constraint on `user_id`); `flush()` raises, request returns 500, no side effects. |
| `process_pdf` stub called by real Celery worker before STORY-11 | Celery worker container only runs `process_pdf` after this merge; the stub body is safe (just sets `status="parsing"`). STORY-11 will replace the body, not the signature. |
| MinIO delete in error path also fails | Wrapped in `try/except`; logs warning, returns 500 with original error context. |
| `asyncio.run` inside sync Celery task is anti-pattern | Acknowledged in story-11 decision log; acceptable for stub. STORY-11 may use `celery_pool_asyncio` or `gevent` worker pool instead. |
| `file.filename` is `None` for raw streams | Fallback to `"document.pdf"` in the router before passing to service. |
| `increment_with_ttl` returns count without checking current TTL | For MVP the window is a fresh 1h per user; per-key TTL reset on first increment only is the documented Redis pattern. |
| Test fixture for `minio_service` mutates the module singleton | Other tests that don't use the fixture will use the real service. If they import without overriding, lifespan will run on app start; tests that build their own FastAPI app (per-test pattern) won't trigger lifespan. Document in conftest. |
| Stub Celery task is `def`, not async; uses `asyncio.run` | Celery's default worker pool is `prefork` (sync). The stub body uses `asyncio.run` to call the async session - works for stub. STORY-11 will redesign for production (likely with `asyncio` task decorator or `gevent` worker). |

---

## Out of Scope (deferred)

- Celery worker bootstrap with full task body -> **STORY-11**
- Docling PDF parsing -> **STORY-12**
- Image captioning via OpenRouter -> **STORY-13**
- Embedding + Qdrant upsert -> **STORY-14**
- Langfuse tracing on the enqueue path -> **STORY-23**
- `GET /upload/status/{document_id}` polling endpoint -> **STORY-20**
- `DELETE /documents/{id}` and `POST /cleanup/all` -> **STORY-21**
- Chat rate limit using same `RateLimiter` -> **STORY-22**
- Frontend `UploadPanel` with progress UI -> **STORY-20**

---

## Test Plan (per class)

| File | Test class | Cases | Target |
|------|------------|-------|--------|
| `test_rate_limiter.py` | `TestFirstCall` | 1 | 1st call allowed, count=1 |
| `test_rate_limiter.py` | `TestAtLimit` | 1 | 5th call allowed, count=5 |
| `test_rate_limiter.py` | `TestOverLimit` | 1 | 6th call denied, retry_after>0 |
| `test_rate_limiter.py` | `TestTtl` | 1 | TTL set on first call |
| `test_upload_service.py` | `TestRateLimit` | 1 | 429 from service |
| `test_upload_service.py` | `TestQuota` | 2 | 403 over quota, allowed under |
| `test_upload_service.py` | `TestMinIOSave` | 2 | path/args verified, 500 on S3Error |
| `test_upload_service.py` | `TestCeleryEnqueue` | 2 | delay called correctly, 500 on enqueue failure |
| `test_upload_service.py` | `TestHappyPath` | 1 | UploadAccepted shape |
| `test_upload_router.py` | `TestUploadRateLimit` | 1 | 429 + Retry-After header |
| `test_upload_router.py` | `TestUploadQuota` | 1 | 403 detail |
| `test_upload_router.py` | `TestUploadDocumentId` | 1 | 200 includes document_id UUID |
| `test_upload_router.py` | `TestUploadMinioFailure` | 1 | 500 |
| **Total new** | | **17** | |
| **Existing** | | 47 | preserved |
| **Grand total** | | **64** | |
