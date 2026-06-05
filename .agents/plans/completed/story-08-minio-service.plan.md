# Plan: Create MinIO Service Wrapper for Upload and Presigned URLs

## Summary

Build a reusable MinIO service class that follows the existing singleton + `_ensure_connected` guard pattern (matching `redis_client.py` and `qdrant_setup.py`). The service handles object uploads to two buckets (`manual-temp` for PDFs, `manual-images` for extracted images), generates 15-minute presigned URLs for secure image serving, and supports prefix-based bulk deletion for document cleanup. The MinIO Python SDK is synchronous, so the service will be sync — called directly from Celery workers and via `asyncio.to_thread()` from FastAPI routes when needed. Wired into the FastAPI lifespan for bucket auto-creation on startup.

## User Story

As a backend developer
I want a reusable MinIO service
So that PDFs and extracted images can be stored and served securely via presigned URLs

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Backend storage service, Backend lifespan, Backend tests |
| Jira Issue | STORY-08 |

---

## Patterns to Follow

### Service Singleton + Guard Pattern
```python
# SOURCE: backend/app/services/redis_client.py:6-64
class RedisClient:
    def __init__(self) -> None:
        self._client: aioredis.Redis | None = None
        self._ready: bool = False

    async def connect(self) -> None:
        self._client = ...
        await self._client.ping()
        self._ready = True

    async def disconnect(self) -> None:
        self._ready = False
        if self._client:
            await self._client.aclose()
            self._client = None

    def _ensure_connected(self) -> aioredis.Redis:
        if not self._ready or self._client is None:
            raise RuntimeError("Redis client not connected")
        return self._client

    async def increment_with_ttl(self, key: str, ttl: int = 3600) -> int:
        client = self._ensure_connected()
        count = await client.incr(key)
        ...
        return count

redis_client = RedisClient()
```
Module-level singleton, `_client`/`_ready` state, `_ensure_connected()` guard, every public method calls guard first.

### Lifespan Init Pattern
```python
# SOURCE: backend/app/main.py:10-18
@asynccontextmanager
async def lifespan(app: FastAPI):
    await qdrant_client.connect()
    await redis_client.connect()
    try:
        yield
    finally:
        await redis_client.disconnect()
        await qdrant_client.disconnect()
```
Connect in order, disconnect in reverse order, `try/finally` guarantees cleanup.

### Test Fixture Injection Pattern
```python
# SOURCE: backend/tests/conftest.py:18-28
@pytest_asyncio.fixture
async def redis_client():
    fake = fakeredis.FakeRedis(decode_responses=True)
    client = RedisClient()
    client._client = fake
    client._ready = True
    yield client
    client._ready = False
    if client._client:
        await client._client.aclose()
        client._client = None
```
Bypass `connect()`, directly assign `_client` and `_ready`, yield, clean up.

### Error Guard Test Pattern
```python
# SOURCE: backend/tests/test_qdrant_setup.py:43-48
def test_raises_when_not_ready(self):
    wrapper = QdrantClientWrapper()
    wrapper._ready = False
    wrapper._client = None
    with pytest.raises(RuntimeError, match="Qdrant client not connected"):
        wrapper.get_client()
```

### Config Settings Pattern
```python
# SOURCE: backend/app/config.py:12-16
minio_endpoint: str = "localhost:9000"
minio_access_key: str = "minioadmin"
minio_secret_key: str = "minioadmin"
minio_bucket_images: str = "manual-images"
minio_bucket_temp: str = "manual-temp"
```
All 5 MinIO settings already exist. No new config fields needed.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/minio_service.py` | CREATE | `MinIOService` class: upload, presigned URL, delete, bucket management |
| `backend/app/main.py` | UPDATE | Wire `minio_service.connect()`/`disconnect()` into lifespan |
| `backend/tests/test_minio_service.py` | CREATE | Unit tests with mocked MinIO client |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Create MinIO Service Module

- **File**: `backend/app/services/minio_service.py`
- **Action**: CREATE
- **Implement**: Create `MinIOService` class following the `RedisClient` singleton pattern. The MinIO Python SDK (`minio` package) is synchronous, so all methods are sync (not async). Key methods:
  - `__init__`: Set `_client = None`, `_ready = False`
  - `connect()`: Create `Minio(endpoint, access_key, secret_key, secure=False)` client, call `_ensure_bucket()` for both `minio_bucket_temp` and `minio_bucket_images` from settings, set `_ready = True`. Catch `S3Error` and raise `RuntimeError("Failed to connect to MinIO: {e}")`.
  - `disconnect()`: Set `_ready = False`, set `_client = None`
  - `_ensure_connected()`: Sync guard, raises `RuntimeError("MinIO client not connected")` if not ready. Returns `self._client`.
  - `_ensure_bucket(bucket_name)`: Call `client.bucket_exists()`, if False call `client.make_bucket()`
  - `upload_file(bucket, object_path, data, length)`: Call `client.put_object(bucket, object_path, BytesIO(data), length=length)`
  - `get_presigned_url(bucket, object_path, expires=900)`: Call `client.presigned_get_object(bucket, object_path, expires=expires)`, return URL string
  - `delete_objects_by_prefix(bucket, prefix)`: Call `client.list_objects(bucket, prefix=prefix, recursive=True)`, iterate and `client.remove_object()` each, return count
  - `delete_object(bucket, object_path)`: Call `client.remove_object(bucket, object_path)`
  - Module-level singleton: `minio_service = MinIOService()`
- **Mirror**: `backend/app/services/redis_client.py:6-64` — singleton class with `_ensure_connected` guard pattern
- **Validate**: `cd backend && python -c "from app.services.minio_service import minio_service; print('OK')"`

### Task 2: Wire MinIO Service into FastAPI Lifespan

- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**: Import `minio_service` from `app.services.minio_service`. In the lifespan context manager, add `minio_service.connect()` after `redis_client.connect()` (line 13). In the finally block, add `minio_service.disconnect()` before `redis_client.disconnect()` (reverse order). Note: `minio_service.connect()` is sync (no `await`), matching the MinIO SDK's sync nature.
- **Mirror**: `backend/app/main.py:10-18` — existing lifespan connect/disconnect ordering
- **Validate**: `cd backend && python -c "from app.main import app; print('OK')"`

### Task 3: Create MinIO Service Tests

- **File**: `backend/tests/test_minio_service.py`
- **Action**: CREATE
- **Implement**: Test classes using `unittest.mock.patch` to mock the `Minio` class (since MinIO SDK has no in-memory fake like fakeredis). Pattern: patch `app.services.minio_service.Minio`, assert on the mock client's method calls.

  **Test classes:**
  - `TestConnect`:
    - `test_connect_initializes_client_and_buckets` — verify `Minio()` called with correct args, `bucket_exists` checked for both buckets
    - `test_connect_creates_missing_bucket` — when `bucket_exists` returns False, verify `make_bucket` called
    - `test_connect_raises_on_s3_error` — when `Minio()` raises `S3Error`, verify `RuntimeError` is raised with message
  - `TestUploadFile`:
    - `test_upload_calls_put_object` — verify `put_object` called with correct bucket, path, data, length
  - `TestGetPresignedUrl`:
    - `test_returns_presigned_url` — verify `presigned_get_object` called with correct args, default `expires=900`
  - `TestDeleteObjectsByPrefix`:
    - `test_deletes_all_objects_under_prefix` — verify `list_objects` and `remove_object` called for each, returns count
    - `test_returns_zero_for_empty_prefix` — verify returns 0 when no objects
  - `TestEnsureConnected`:
    - `test_raises_when_not_ready` — bare instance, `_ready=False`, `pytest.raises(RuntimeError, match="MinIO client not connected")`
  - `TestDisconnect`:
    - `test_disconnect_clears_state` — verify `_ready=False` and `_client=None`
- **Mirror**: `backend/tests/test_qdrant_setup.py:43-48` — error guard test pattern; `backend/tests/conftest.py:18-28` — fixture teardown pattern
- **Validate**: `cd backend && pytest tests/test_minio_service.py -v`

### Task 4: Verify End-to-End

- **File**: N/A (validation only)
- **Action**: N/A
- **Implement**: Run full test suite, confirm no regressions. Verify imports and config.
- **Validate**:
  ```bash
  cd backend && pytest -v
  cd backend && python -c "from app.services.minio_service import minio_service; from app.config import settings; print(f'{settings.minio_endpoint} {settings.minio_bucket_images} {settings.minio_bucket_temp}')"
  ```

---

## Validation

```bash
# Full test suite
cd backend && pytest -v

# Import check
cd backend && python -c "from app.services.minio_service import minio_service; print('OK')"

# Config check
cd backend && python -c "from app.config import settings; print(settings.minio_endpoint, settings.minio_bucket_images, settings.minio_bucket_temp)"

# Lifespan check
cd backend && python -c "from app.main import app; print('OK')"
```

---

## Acceptance Criteria

- [ ] Given a file bytes object, when `upload_file()` is called with a path, then the object is stored in the correct MinIO bucket
- [ ] Given a stored object path, when `get_presigned_url()` is called, then it returns a time-limited (15-minute) URL
- [ ] Given a document ID, when `delete_objects_by_prefix()` is called, then all objects under that prefix are removed
- [ ] Given an invalid MinIO endpoint, when the service initializes, then it raises a clear connection error
- [ ] All tests pass (`pytest -v`)
- [ ] No code comments in any new/modified files
- [ ] Follows existing service patterns (singleton, `_ensure_connected`, module-level instance)

---

## Key Design Decisions

1. **Sync MinIO client** — The `minio` Python SDK has no async variant. All methods are synchronous. For Celery workers (which run sync tasks), this is a direct fit. For FastAPI routes, callers wrap with `await asyncio.to_thread(minio_service.upload_file, ...)`. This avoids unnecessary `run_in_executor` boilerplate inside the service itself.

2. **`secure=False`** — MinIO runs on the VPS host, accessed via `host.docker.internal:9000`. TLS is terminated at Caddy. Internal traffic is unencrypted. If MinIO is configured with TLS in the future, this can be made configurable via a new `minio_secure` setting.

3. **Bucket auto-creation on startup** — `connect()` calls `_ensure_bucket()` for both buckets. This is idempotent (`bucket_exists()` + `make_bucket()`). No need for a separate init script.

4. **Presigned URL default 900s (15 min)** — Matches PRD §7 Feature 3 spec. The `expires` parameter is overridable per call.

5. **No new config fields** — All 5 MinIO settings already exist in `backend/app/config.py:12-16`. The `minio` package is already in `requirements.txt:19`.

6. **`delete_objects_by_prefix` returns count** — Useful for callers to know how many objects were cleaned up. The Celery task and document deletion endpoint will use this.

---

## Risks

| Risk | Mitigation |
|------|------------|
| MinIO not running when FastAPI starts | `connect()` catches `S3Error` → raises `RuntimeError`. Lifespan failure prevents app from starting. Clear error in logs. |
| Clock skew affects presigned URLs | MinIO and app run on same VPS; negligible skew. Default 15-min expiry is generous. |
| `list_objects` returns large result sets | Acceptable for MVP (10 pages max, ~20 images/doc). Future: add pagination or batch delete. |
| Tests mock MinIO — no integration tests | Unit tests verify logic. Real MinIO integration tested in STORY-25 E2E validation. |
| `BytesIO` import location | Import `from io import BytesIO` at top of file (standard library). Used in `upload_file()` to wrap bytes for `put_object()`. |
