# Decision Log & Implementation Postmortem: story-08-minio-service

- **Date**: 2026-06-04
- **Branch**: `feature/story-08-minio-service`
- **Report Path**: `.agents/reports/story-08-minio-service-report.md`

## 1. Summary of Implementation

Built a reusable MinIO service class (`MinIOService`) following the existing singleton + `_ensure_connected` guard pattern established by `redis_client.py` and `qdrant_setup.py`. The service provides:
- Object uploads to `manual-temp` (PDFs) and `manual-images` (extracted images) buckets
- 15-minute presigned URL generation for secure image serving
- Prefix-based bulk deletion for document cleanup
- Bucket auto-creation on startup via FastAPI lifespan

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Sync MinIO client** | The `minio` Python SDK has no async variant. Celery workers run sync tasks, making this a direct fit. FastAPI routes can use `await asyncio.to_thread()` when needed. |
| **`secure=False`** | MinIO runs on the VPS host, accessed via `host.docker.internal:9000`. TLS is terminated at Caddy; internal traffic is unencrypted. |
| **Bucket auto-creation in `connect()`** | Idempotent via `bucket_exists()` + `make_bucket()`. No separate init script needed. |
| **`_ensure_bucket` uses `self._client` directly** | The `_ensure_connected()` guard checks `_ready`, which is set to `True` *after* bucket creation. Using the guard would cause a `RuntimeError` during startup. |
| **Presigned URL default 900s (15 min)** | Matches PRD §7 Feature 3 spec. The `expires` parameter is overridable per call. |
| **No new config fields** | All 5 MinIO settings already existed in `backend/app/config.py:12-16`. |

## 3. Errors & Roadblocks Encountered

### Error 1: `_ensure_bucket` RuntimeError during `connect()`
```
RuntimeError: MinIO client not connected
```
**Context**: `connect()` sets `self._client = Minio(...)` but `_ready = True` is set *after* `_ensure_bucket()` is called. The `_ensure_connected()` guard inside `_ensure_bucket` checks `_ready` and raises.

### Error 2: `S3Error` constructor TypeError
```
TypeError: S3Error.__init__() missing 5 required positional arguments:
'code', 'message', 'resource', 'request_id', and 'host_id'
```
**Context**: The test `test_connect_raises_on_s3_error` tried `S3Error("Connection refused")` but the constructor requires a response object and 5 additional arguments.

### Error 3: Missing Python dependencies
```
ModuleNotFoundError: No module named 'minio'
ModuleNotFoundError: No module named 'asyncpg'
ModuleNotFoundError: No module named 'jose'
```
**Context**: The virtual environment existed but lacked required packages.

### Error 4: Full `requirements.txt` installation timeout
```
shell tool terminated command after exceeding timeout 300000ms
```
**Context**: Installing all requirements pulled in PyTorch, CUDA packages (~2GB), and ML dependencies not needed for testing.

## 4. Workarounds & Resolutions

| Issue | Resolution |
|-------|------------|
| `_ensure_bucket` RuntimeError | Changed `_ensure_bucket` to use `self._client` directly instead of calling `_ensure_connected()`. Safe because it's only called from `connect()` where `_client` is guaranteed to be set. |
| `S3Error` constructor | Provided a `MagicMock()` as the response object and all required arguments: `S3Error(response=mock_response, code="AccessDenied", message="Access Denied.", resource=None, request_id=None, host_id=None)` |
| Missing dependencies | Installed packages individually using `uv pip install --python .venv/bin/python <package>` |
| requirements.txt timeout | Installed only essential test dependencies (pytest, fakeredis, sqlalchemy, asyncpg, qdrant-client, python-jose, pydantic-settings, minio) instead of the full list |

## 5. What Went Right & What Went Wrong

### What Went Right
- The singleton + `_ensure_connected` guard pattern from `redis_client.py` translated cleanly to the sync MinIO service
- All 9 new tests passed on first run after fixing the two bugs
- Full test suite (33 tests) passed with zero regressions
- Config settings already existed — no new fields needed
- The plan's file structure and task ordering were accurate

### What Went Wrong
- The plan's `_ensure_bucket` implementation assumed `_ready` would be set before bucket creation, which it wasn't
- The plan's test for `S3Error` used a simplified constructor that doesn't match the actual SDK
- Dependency installation was not pre-validated — the venv existed but lacked packages
- The full `requirements.txt` includes heavy ML packages (PyTorch, CUDA) that aren't needed for unit testing

## 6. Lessons Learned & Recommendations

1. **Validate `_ensure_connected` call order in `connect()` methods** — Any internal method called during `connect()` before `_ready = True` must not use the guard. Consider a `_client_or_none()` helper for internal use.

2. **Test error constructors early** — When mocking third-party exceptions, verify the actual constructor signature before writing tests. The `minio.error.S3Error` has a complex constructor that differs from typical Python exceptions.

3. **Maintain a separate `requirements-test.txt`** — The full `requirements.txt` includes GPU/ML packages that make installation slow. A lightweight test requirements file would speed up CI and local development.

4. **Pre-validate venv state** — Before starting implementation, check that the venv has all required packages. A simple import test would catch missing dependencies early.

5. **Document sync/async boundaries clearly** — The MinIO service is sync while other services (Redis, Qdrant) are async. The plan correctly identified this, but callers need to remember to use `asyncio.to_thread()` in async contexts.
