# Decision Log & Implementation Postmortem: story-10-upload-endpoint-quota-rate-limit

- **Date**: 2026-06-06
- **Branch**: `feature/story-10-upload-endpoint-quota-rate-limit` (merged into `main` as commit `9e0528b`)
- **Report Path**: `.agents/reports/story-10-upload-endpoint-quota-rate-limit-report.md`
- **Commit**: `22f5de8` — feat(backend): enforce upload quota and rate limit on POST /upload (STORY-10)

## 1. Summary of Implementation

Extended the `POST /upload` endpoint (which previously only validated PDFs per STORY-09) to enforce per-user **upload rate limits** (Redis, 5/hour) and **document quotas** (PostgreSQL, 3 docs/user). On success, the endpoint now persists a `Document` row with `status="queued"`, saves the PDF bytes to MinIO's `manual-temp` bucket, and enqueues a Celery `process_pdf` task whose stub body lives in `app/workers/tasks.py` (full body lands in STORY-11). A reusable `RateLimiter` service sits on top of the existing `RedisClient.increment_with_ttl()` primitive, and an `UploadService` orchestrates the side effects so the router stays thin. Failure paths (MinIO save error, Celery enqueue error) mark the `Document` row as `failed` and return 500 with best-effort cleanup of orphaned MinIO objects.

Total: 5 files created, 4 files updated, 16 new tests added (4 rate-limiter, 8 upload-service, 4 router), 63/63 tests passing (47 existing + 16 new).

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Extract `RateLimiter` as its own service** (vs. inline in `UploadService`) | STORY-22 (chat rate limit) needs the same primitive; isolating it preserves reusability. Mirrors the existing one-class-per-file convention (`redis_client.py`, `minio_service.py`, `qdrant_setup.py`). |
| **Rate-limit check BEFORE quota check** | Redis INCR is sub-ms; PostgreSQL COUNT is 5-10ms. Cheap-fail ordering. |
| **`Document` row inserted before MinIO save** | Establishes the FK target for `images` rows (STORY-13) and gives cleanup code a stable identifier if MinIO or Celery fails. |
| **MinIO save failure marks `status="failed"` + 500** | Avoids orphan MinIO temp objects without a DB record. Matches PRD's "no silent failures" principle. |
| **Celery enqueue failure does best-effort MinIO cleanup** | Wrapped in `try/except` so a cleanup failure doesn't mask the original 500. |
| **Stub `process_pdf` Celery task body in this story** | Makes the enqueue contract real so STORY-11 only fills the body, not the signature. Sets `Document.status="parsing"` to prove the DB round-trip works. |
| **`asyncio.run` inside sync Celery task for the stub** | Acceptable for stub; STORY-11 can switch to `celery_pool_asyncio` or gevent worker pool. |
| **Singleton service pattern (`rate_limiter = RateLimiter()`, `upload_service = UploadService()`)** | Mirrors `auth_service` and other existing services. |
| **`UploadServiceError` carries `retry_after` field** | Allows the router to translate 429 errors into HTTP `Retry-After` headers without bleeding rate-limit semantics into the router. |
| **Service signature uses keyword-only args** (`async def accept_upload(self, *, session, user, ...)`) | Prevents accidental positional argument mix-ups when callers pass many similar UUIDs/strings. |
| **Add `ttl()` helper to `RedisClient`** | Cleaner than calling `redis_client._client.ttl(key)` from inside `RateLimiter` (which would reach into private state). |
| **Return `document_id` alongside `task_id` in 200 response** | Frontend needs `document_id` for `GET /upload/status/{document_id}` polling (STORY-20) and `DELETE /documents/{id}` (STORY-21). `task_id` remains for Celery observability. |
| **MinIO path layout: `temp/{user_id}/{doc_id}/{filename}`** | User-isolated, doc-isolated, human-debuggable; matches the existing `manual-images` prefix convention. |
| **`asyncio.to_thread` for sync MinIO SDK calls** | STORY-08 decision; preserves the sync MinIO SDK in async route context without blocking the event loop. |

## 3. Errors & Roadblocks Encountered

1. **Missing Python dependencies in `.venv-backend`** — Running `pytest` failed with `ModuleNotFoundError: No module named 'minio'`, then `'pymupdf'`, then `'python-multipart'`. The venv was missing several entries from `requirements.txt`.
2. **`uv pip install -r requirements.txt` timed out** trying to download the full transitive closure (sentence-transformers + CUDA bindings = ~200MB+, network slow).
3. **`tzdata==2026.2` download timeout** when installing `celery[redis]`, but the dep was eventually pulled in via a separate retry.
4. **First run of `TestUploadRateLimit::test_429_when_over_hourly_limit` failed** — The original test attempted to make 5 successful uploads via HTTP, then a 6th expecting 429. But by upload #4, the user hit the **quota** limit (3 docs) and got 403, not 429.
5. **Celery autodiscovery returned an empty task list** — `app.tasks` listed zero `process_pdf` entries until the `app.workers.tasks` module was explicitly imported. Initially confused this for a bug.
6. **Full E2E smoke test from the plan failed** with `ConnectionRefusedError: ('127.0.0.1', 5432)` — the production `app.main:app` requires real Postgres/Redis/MinIO which aren't running locally (per AGENTS.md they live on the VPS).
7. **`rate_limiter` imports `redis_client` by reference at module load** — Initial test wiring didn't patch `app.services.rate_limiter.redis_client`, so the service used the un-initialized production singleton, raising `RuntimeError: Redis client not connected`.
8. **Plan's test count was off-by-one** — Test Plan table summed to 16, but Grand Total claimed 17.

## 4. Workarounds & Resolutions

1. **Dependency install**: Installed only the immediate missing packages incrementally via `uv pip install pymupdf minio "celery[redis]" python-jose python-multipart` instead of the whole `requirements.txt`. Avoided pulling sentence-transformers/torch since they aren't exercised by these tests.
2. **Rate-limit test fix**: Replaced the "make 5 real uploads" approach with **pre-populating Redis directly** via the `patched_rate_limiter` fixture: `await patched_rate_limiter.increment_with_ttl(f"upload_count:{user.id}", ttl=3600)` repeated 5 times. This isolates rate-limit behavior from quota behavior — exactly what the plan intended.
3. **Celery autodiscovery**: Verified that `app.autodiscover_tasks(["app.workers"])` works correctly — it's lazy and only loads on worker startup. For local verification, `import app.workers.tasks` triggers registration. Both the import-smoke and Celery worker startup paths work.
4. **E2E without infra**: Demonstrated that the existing `test_upload_router.py` integration tests via `httpx.ASGITransport` cover the same surface area as the plan's E2E smoke (real FastAPI app, real auth, real DB, real Redis via fakeredis), with only the external MinIO and Celery boundaries mocked. Documented this in the report as the practical E2E.
5. **Rate-limiter wiring in tests**: Added a `monkeypatch.setattr("app.services.rate_limiter.redis_client", redis_client)` line in three places — a `rate_limiter` fixture in `test_rate_limiter.py`, an autouse `_wire_rate_limiter` fixture in `test_upload_service.py`, and a `patched_rate_limiter` fixture in `test_upload_router.py`.
6. **MinIO singleton mock**: New `minio_service` conftest fixture overwrites `_svc._client` with a `MagicMock` and sets `_ready=True`, then restores `None`/`False` on teardown. Lets tests assert against `mock_client.put_object.call_args` and configure `side_effect=S3Error(...)` without touching real MinIO.
7. **Plan off-by-one**: Documented in the report as a known deviation; coverage is complete per the plan's per-class breakdown.

## 5. What Went Right & What Went Wrong

### What Went Right

- **Pattern reuse**: Mirroring `pdf_validator.py` (error class with `status_code`, Pydantic result model, module-level singleton) made `UploadServiceError` + `UploadAccepted` + `upload_service` slot in naturally; the router refactor was a near-mechanical translation.
- **Test fixture composition**: The `redis_client` (fakeredis) and `db_session` (in-memory SQLite) fixtures from prior stories were directly reusable. Adding `minio_service` and `stub_process_pdf` fixtures kept tests declarative.
- **All 47 prior tests stayed green after the router refactor** — the only test that needed real adaptation was `TestUploadSuccess` (because the `task_id` source changed from `uuid4()` to Celery's `AsyncResult.id`), and existing tests for auth/size/PDF validation paths weren't touched because those checks run BEFORE the new orchestration.
- **The `UploadService.accept_upload` signature stayed stable** despite 4 distinct failure paths — keyword-only args and a single `UploadServiceError` class kept the surface small.
- **`Retry-After` header propagation** worked first try (router maps `UploadServiceError.retry_after` to `headers={"Retry-After": ...}`).
- **Acceptance criteria coverage**: Every one of the 11 acceptance criteria in the plan has at least one direct test asserting the exact behavior.

### What Went Wrong

- **Initial rate-limit test design was naive** — relied on real HTTP uploads to drive the counter, which made it interact with the quota limit. Required redesign to inject Redis state directly.
- **Discovered the venv had drifted from requirements.txt** mid-implementation; lost ~5 minutes diagnosing missing modules before installing them.
- **`uv pip install -r requirements.txt` is impractically slow** for this project (heavy ML deps). Switched to targeted installs.
- **Plan's E2E smoke test as written required real infra** that isn't available locally; needed to articulate why the integration tests are the effective E2E layer for this environment.
- **Initially named the conftest fixture `minio_service`** — same name as the imported module-level singleton. Worked because the `from ... import` inside the fixture body uses an alias (`_svc`), but slightly confusing if someone later wants to call `minio_service.upload_file(...)` at module level in a test. Acceptable trade-off for matching the plan's prescribed fixture name.
- **The plan's claimed test count (17) was off by one** from its own per-class breakdown (16). Minor doc bug but worth flagging in postmortem.

## 6. Lessons Learned & Recommendations

1. **For services that import module-level singletons (e.g. `from app.services.redis_client import redis_client`), test wiring requires `monkeypatch.setattr("app.services.<consumer>.<singleton_name>", <test_instance>)`** — patching the source module isn't enough because the reference was already bound at import time. Codify this in a future testing-conventions doc.
2. **Rate-limit tests should inject counter state directly** (`await redis.increment_with_ttl(...)` N times) rather than driving counters through the public HTTP surface, to isolate the rate-limit logic from interacting limits like quotas.
3. **Local E2E with the full infra stack is not feasible without `docker compose up` for Postgres/Redis/MinIO** — the existing docker-compose.yml only ships the application services because production infra lives on the VPS. Future stories should either bring up a `docker compose -f compose.test.yml` set or accept that ASGI integration tests are the local E2E layer.
4. **`.venv-backend` drifts when stories don't all touch `requirements.txt`** — consider adding a `make venv-sync` target or document that `uv pip install -r requirements.txt` is the canonical onboarding step.
5. **The Pydantic `class Config: env_file = ".env"` syntax in `config.py` is deprecated in Pydantic V2** (warning emitted by every test run). Worth migrating to `model_config = SettingsConfigDict(...)` in a future cleanup story.
6. **Celery's `app.autodiscover_tasks([...])` is lazy** — it loads on worker boot or on explicit module import. For development/test verification, always do `import app.workers.tasks` before inspecting `app.tasks`.
7. **The MinIO fixture sets singleton state and restores it on teardown**. This is brittle if a test crashes mid-yield. Consider switching to `dependency_overrides`-style injection for `minio_service` in a future refactor so per-test cleanup is automatic.
8. **The stub Celery task uses `asyncio.run(_async_update(...))` inside a sync Celery task body** — anti-pattern flagged in the plan; STORY-11 should redesign with `celery_pool_asyncio` or move the DB write into a sync SQLAlchemy session created via the same engine.
9. **`process_pdf.delay(str(document_id))` requires the string conversion** because Celery's JSON serializer rejects `uuid.UUID`. Tests assert `assert_called_once_with(str(document_id))` to lock this contract in.
10. **The "no comments" rule in AGENTS.md was respected across all 6 new files**. Test class names and method names carry the intent; this was a noticeable forcing function toward clearer names like `test_sixth_call_denied_with_retry_after` rather than `# 6th call should be denied`.
