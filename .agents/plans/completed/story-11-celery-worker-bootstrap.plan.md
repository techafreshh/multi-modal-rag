# Plan: Celery Worker Bootstrap and Redis Broker

## Summary

Harden the Celery worker so it boots cleanly under `docker compose up`, picks up `process_pdf(document_id)`, retries transient infra failures with exponential backoff, marks `Document.status="failed"` on permanent failures (with a Langfuse error event), and surfaces worker liveness via a new `GET /health/celery` endpoint. Replace the `asyncio.run`-inside-sync-task anti-pattern from the STORY-10 stub with a sync SQLAlchemy session created and disposed per task. Introduce a `queued → parsing → completed` state-machine skeleton in the task body (using `self.update_state()` for progress) so the polling endpoint in STORY-20 has a stable contract, with the actual Docling / captioning / embedding bodies left as named placeholders for STORY-12/13/14 to fill in.

## User Story

As a developer
I want a Celery worker configured with Redis as broker and result backend
So that CPU-intensive PDF processing runs asynchronously without blocking the API, retries transient failures, and is observable in real time

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | `celery_worker.py`, `app/workers/tasks.py`, `app/routers/health.py` (new), `app/services/langfuse_monitor.py` (new), `app/main.py`, `app/config.py`, tests |
| Jira Issue | STORY-11 |

---

## Patterns to Follow

### Service singleton + `_ensure_connected` guard
```python
# SOURCE: backend/app/services/redis_client.py:6-34
class RedisClient:
    def __init__(self) -> None:
        self._client: aioredis.Redis | None = None
        self._ready: bool = False

    async def connect(self) -> None:
        self._pool = aioredis.ConnectionPool.from_url(
            settings.redis_url,
            max_connections=20,
            decode_responses=True,
        )
        self._client = aioredis.Redis(connection_pool=self._pool)
        await self._client.ping()
        self._ready = True

    async def disconnect(self) -> None:
        self._ready = False
        if self._client:
            await self._client.aclose()
            self._client = None
        if self._pool:
            await self._pool.disconnect()
            self._pool = None

    def _ensure_connected(self) -> aioredis.Redis:
        if not self._ready or self._client is None:
            raise RuntimeError("Redis client not connected")
        return self._client
```
Same shape for `langfuse_monitor.py`.

### Stub -> real body continuity
```python
# SOURCE: backend/app/workers/tasks.py:11-23
async def _mark_parsing(document_id: str) -> None:
    async with AsyncSessionFactory() as session:
        await session.execute(
            update(Document)
            .where(Document.id == uuid.UUID(document_id))
            .values(status="parsing")
        )
        await session.commit()


@app.task(name="app.workers.tasks.process_pdf", bind=True, max_retries=0)
def process_pdf(self, document_id: str) -> dict:
    asyncio.run(_mark_parsing(document_id))
    return {"document_id": document_id, "status": "parsing"}
```
Replace the `asyncio.run` body with a sync session, wrap in try/except -> `Document.status="failed"`, add `self.update_state()` calls, add retry config, and emit a Langfuse error event on permanent failure. The task signature `process_pdf(document_id: str) -> dict` is the contract STORY-12/13/14 will keep.

### Error class with `status_code` -> router mapping
```python
# SOURCE: backend/app/services/pdf_validator.py:7-11
class PdfValidationError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# SOURCE: backend/app/routers/upload.py:23-24, 35-41
except PdfValidationError as e:
    raise HTTPException(status_code=e.status_code, detail=e.message) from e

except UploadServiceError as e:
    headers = {"Retry-After": str(e.retry_after)} if e.retry_after else None
    raise HTTPException(
        status_code=e.status_code,
        detail=e.message,
        headers=headers,
    ) from e
```
Health router follows the same pattern: raise `HTTPException(503, detail="No Celery workers responded within 3s")` when the inspect ping times out.

### Service import-via-name patching
```python
# SOURCE: backend/tests/test_upload_service.py:15-18
@pytest.fixture(autouse=True)
def _wire_rate_limiter(monkeypatch, redis_client: RedisClient):
    monkeypatch.setattr("app.services.rate_limiter.redis_client", redis_client)
```
Apply the same pattern for `langfuse_monitor` and the `process_pdf` task's `update_state` calls in test wiring.

### Per-test FastAPI app + `dependency_overrides` + `httpx.ASGITransport`
```python
# SOURCE: backend/tests/test_upload_router.py:20-28
def _create_test_app(db_session: AsyncSession) -> FastAPI:
    app = FastAPI()

    async def _mock_session():
        yield db_session

    app.dependency_overrides[get_session] = _mock_session
    app.include_router(upload.router)
    return app
```
Reuse for `test_health_router.py`.

### Lifespan connect / disconnect ordering
```python
# SOURCE: backend/app/main.py:12-22
@asynccontextmanager
async def lifespan(app: FastAPI):
    await qdrant_client.connect()
    await redis_client.connect()
    minio_service.connect()
    try:
        yield
    finally:
        minio_service.disconnect()
        await redis_client.disconnect()
        await qdrant_client.disconnect()
```
Add `langfuse_monitor.connect()` (sync) after `minio_service.connect()` and `langfuse_monitor.disconnect()` (sync) before `minio_service.disconnect()` in reverse order.

### Celery app import path
```python
# SOURCE: backend/celery_worker.py:5-9
app = Celery(
    "rag_worker",
    broker=settings.redis_url,
    backend=settings.redis_url,
)
```
Tests will instantiate a parallel app with `task_always_eager=True` to avoid needing a real Redis broker.

### Test fixture injection pattern
```python
# SOURCE: backend/tests/conftest.py:18-28
@pytest_asyncio.fixture
async def redis_client():
    fake = fakeredis.FakeRedis(decode_responses=True)
    client = RedisClient()
    client._client = fake
    client._ready = True
    yield client
```
`langfuse_monitor` fixture follows this: set `_ready=True` and inject a no-op or recording client.

### `asyncio.to_thread` for sync SDKs from async routes
```python
# SOURCE: backend/app/services/upload_service.py:89-95
await asyncio.to_thread(
    minio_service.upload_file,
    settings.minio_bucket_temp,
    minio_path,
    data,
    len(data),
)
```
Sync `inspect().ping()` call from `routers/health.py` is wrapped the same way to avoid blocking the event loop on broker round-trips.

### `Document` SQLAlchemy model
```python
# SOURCE: backend/app/db/models.py:35-58
class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued"
    )
    minio_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
```
`process_pdf` updates `status` field only at the 5 step boundaries; intermediate progress goes to Celery result backend via `update_state()`.

### No-comments rule
Per AGENTS.md, all intent lives in class / method / variable names; no docstrings on internal helpers.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/celery_worker.py` | UPDATE | Hardened config: broker/result split, acks_late, prefetch, max_tasks_per_child, default queue, process_name, signal handlers |
| `backend/app/workers/__init__.py` | UPDATE (additive) | `from app.workers import tasks` for explicit autodiscovery in tests |
| `backend/app/workers/tasks.py` | UPDATE (replace stub) | Sync SQLAlchemy session; `queued -> parsing -> completed` skeleton; try/except -> `failed`; `update_state` progress; retry policy; Langfuse error event |
| `backend/app/services/langfuse_monitor.py` | CREATE | `LangfuseMonitor` singleton with `record_task_error(task_name, document_id, exc)`; no-ops if keys absent |
| `backend/app/routers/health.py` | CREATE | `GET /health/celery` (uses `app.control.inspect().ping()` with 3 s timeout) + re-export existing `GET /health` |
| `backend/app/main.py` | UPDATE | Include `health.router`; remove inline `/health`; add `worker_ready` / `worker_shutdown` signal handlers; wire `langfuse_monitor` into lifespan |
| `backend/app/config.py` | UPDATE | Add `celery_result_db: int = 1`; `langfuse_task_error_enabled: bool = True` |
| `backend/tests/conftest.py` | UPDATE | `celery_app` fixture (eager mode), `langfuse_monitor` fixture (no-op), `celery_inspect` mock fixture, `sync_db_session` fixture |
| `backend/tests/test_celery_worker.py` | CREATE | Config assertions + signal-handler registration |
| `backend/tests/test_process_pdf.py` | CREATE | Eager-mode task tests: happy path, state transitions, failure path, retry path, Langfuse error emission, `update_state` calls |
| `backend/tests/test_health_router.py` | CREATE | `/health/celery` 200 / 503 / timeout cases |
| `.agents/decisions/story-11-celery-worker-bootstrap.md` | CREATE | Postmortem-style decision log written at end (per existing team convention) |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Harden Celery app config

- **File**: `backend/celery_worker.py`
- **Action**: UPDATE (additive)
- **Implement**:
  - `broker = settings.redis_url` (unchanged); `result_backend` derived by swapping the trailing `/0` (or `/N`) for `/{settings.celery_result_db}`. Use `sqlalchemy-style` URL mutation: `from urllib.parse import urlparse, urlunparse; parts = urlparse(settings.redis_url); result_backend = urlunparse(parts._replace(path=f"/{settings.celery_result_db}"))`. Fall back to string concatenation if parse fails.
  - Add `app.conf.update(...)` keys:
    - `task_serializer="json"`, `accept_content=["json"]`, `result_serializer="json"` (kept)
    - `timezone="UTC"`, `enable_utc=True` (kept)
    - `task_track_started=True` (kept; needed for `update_state`)
    - `task_time_limit=600`, `task_soft_time_limit=540` (kept; 10 min hard, 9 min soft)
    - `task_acks_late=True` (NEW; re-deliver on worker crash)
    - `task_reject_on_worker_lost=True` (NEW)
    - `worker_prefetch_multiplier=1` (NEW; memory protection before Docling lands in STORY-12)
    - `worker_max_tasks_per_child=50` (NEW; graceful restart to free any leaked memory)
    - `worker_send_task_events=True` (NEW; needed for `inspect()` heartbeat)
    - `task_send_sent_event=True` (NEW)
    - `task_default_queue="default"`
    - `task_default_exchange="default"`
    - `broker_connection_retry_on_startup=True` (NEW; resilience to broker race in `docker compose up`)
    - `result_expires=3600` (NEW; old results don't fill Redis)
  - `app.autodiscover_tasks(["app.workers"])` (kept).
- **Validate**:
  ```bash
  cd backend && python -c "from celery_worker import app; print(app.conf.broker_url, app.conf.result_backend, app.conf.task_acks_late, app.conf.worker_prefetch_multiplier, app.conf.worker_max_tasks_per_child)"
  ```

### Task 2: Replace `process_pdf` stub

- **File**: `backend/app/workers/tasks.py`
- **Action**: UPDATE (replace body)
- **Implement**:
  - Imports: `import time`, `import uuid`, `from celery.utils.log import get_task_logger`, `from celery.signals import task_failure`, `from minio.error import S3Error`, `from sqlalchemy import create_engine, update`, `from sqlalchemy.orm import Session`, `from app.config import settings`, `from app.db.models import Document`, `from app.services.langfuse_monitor import langfuse_monitor`, `from celery_worker import app`.
  - `logger = get_task_logger(__name__)`.
  - Module-level sync engine factory:
    ```python
    def _build_sync_engine() -> Engine:
        from sqlalchemy import URL
        from sqlalchemy.engine import Engine
        # Strip asyncpg driver to get a sync engine from the same DATABASE_URL.
        url = URL.create(
            drivername="postgresql",
            username=settings._database_url_obj.username,
            password=settings._database_url_obj.password,
            host=settings._database_url_obj.host,
            port=settings._database_url_obj.port,
            database=settings._database_url_obj.database,
        )
        return create_engine(url, pool_pre_ping=True)
    ```
    Or simpler: parse the URL once and cache the sync URL on `settings`:
    ```python
    def _sync_database_url() -> str:
        from sqlalchemy import URL
        from app.config import settings
        src = URL.create_from_string(settings.database_url)
        return URL.create(
            drivername="postgresql",
            username=src.username, password=src.password,
            host=src.host, port=src.port, database=src.database,
        ).render_as_string(hide_password=False)
    ```
    Pick the one that's most readable.
  - Decorator:
    ```python
    @app.task(
        name="app.workers.tasks.process_pdf",
        bind=True,
        autoretry_for=(S3Error, ConnectionError, OSError),
        retry_backoff=True,
        retry_backoff_max=600,
        retry_jitter=True,
        max_retries=3,
        acks_late=True,
    )
    ```
  - Body:
    ```python
    def process_pdf(self, document_id: str) -> dict:
        engine = _build_sync_engine()
        try:
            with Session(engine) as session:
                self.update_state(state="PROGRESS", meta={"step": "parsing", "current": 1, "total": 5})
                session.execute(
                    update(Document)
                    .where(Document.id == uuid.UUID(document_id))
                    .values(status="parsing")
                )
                session.commit()

                # STORY-12 placeholder: Docling parse
                self.update_state(state="PROGRESS", meta={"step": "parsing_pdf", "current": 2, "total": 5})
                time.sleep(0.01)

                # STORY-13 placeholder: image captioning
                self.update_state(state="PROGRESS", meta={"step": "captioning", "current": 3, "total": 5})
                time.sleep(0.01)

                # STORY-14 placeholder: embedding + Qdrant upsert
                self.update_state(state="PROGRESS", meta={"step": "embedding", "current": 4, "total": 5})
                time.sleep(0.01)

                session.execute(
                    update(Document)
                    .where(Document.id == uuid.UUID(document_id))
                    .values(status="completed")
                )
                session.commit()
        except (S3Error, ConnectionError, OSError) as exc:
            self.update_state(state="RETRY", meta={"step": "retrying", "error": str(exc)})
            raise
        except Exception as exc:
            with Session(engine) as session:
                session.execute(
                    update(Document)
                    .where(Document.id == uuid.UUID(document_id))
                    .values(status="failed")
                )
                session.commit()
            langfuse_monitor.record_task_error(
                "process_pdf",
                document_id,
                exc,
                metadata={"status": "failed"},
            )
            self.update_state(state="FAILURE", meta={"error": str(exc)})
            raise
        finally:
            engine.dispose()
        self.update_state(state="SUCCESS", meta={"step": "completed", "current": 5, "total": 5})
        return {"document_id": document_id, "status": "completed"}
    ```
- **Validate**:
  ```bash
  cd backend && python -c "from app.workers.tasks import process_pdf; print(process_pdf.name, process_pdf.max_retries, sorted(process_pdf.autoretry_for))"
  ```

### Task 3: Explicit tasks import for autodiscovery

- **File**: `backend/app/workers/__init__.py`
- **Action**: UPDATE (additive)
- **Implement**: `from app.workers import tasks  # noqa: F401`
- **Why**: `app.autodiscover_tasks(["app.workers"])` is lazy; tests that build their own `app` (eager mode) need tasks registered up front. Cheap insurance.
- **Validate**: `cd backend && python -c "from app.workers.tasks import process_pdf; from app.workers import tasks"`

### Task 4: `LangfuseMonitor` service

- **File**: `backend/app/services/langfuse_monitor.py`
- **Action**: CREATE
- **Implement**:
  - `class LangfuseMonitor`:
    - `__init__`: `_client: langfuse.Langfuse | None`, `_ready: bool`.
    - `connect()`: if `settings.langfuse_public_key and settings.langfuse_secret_key`, build `langfuse.Langfuse(public_key=..., secret_key=..., host=settings.langfuse_host)`, set `_ready = True`; otherwise log "Langfuse disabled (no public key)" via `logging.getLogger(__name__)` and stay `_ready = False`.
    - `disconnect()`: `_ready = False`; `if self._client: try: self._client.flush() except Exception: pass; self._client = None`.
    - `_ensure_connected() -> langfuse.Langfuse | None`: returns client or `None` if not ready.
    - `record_task_error(task_name: str, document_id: str, exc: BaseException, *, metadata: dict | None = None) -> None`: if not `_ready`, return silently; else wrap the body in `try/except Exception: logger.warning("Langfuse error event failed", exc_info=True)` so a Langfuse outage never breaks task error handling. Body: `client.create_event(name=f"{task_name}_error", metadata={"document_id": document_id, "exception_type": type(exc).__name__, "exception_message": str(exc), **(metadata or {})})`.
  - `langfuse_monitor = LangfuseMonitor()` module-level singleton.
- **Validate**: `cd backend && python -c "from app.services.langfuse_monitor import langfuse_monitor; print(langfuse_monitor._ready)"`

### Task 5: `GET /health/celery` router

- **File**: `backend/app/routers/health.py`
- **Action**: CREATE
- **Implement**:
  - `router = APIRouter(prefix="/health", tags=["health"])`.
  - Import the Celery app: `from celery_worker import app as _celery_app` at module level (not inside handler, to avoid re-import on every request).
  - `@router.get("")`: returns `{"status": "ok", "version": "0.1.0"}`. Mirrors the existing inline handler being removed from `main.py`.
  - `@router.get("/celery")`:
    ```python
    @router.get("/celery")
    async def celery_health():
        try:
            pong_map = await asyncio.to_thread(
                _celery_app.control.inspect(timeout=3.0).ping
            )
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Celery inspect failed: {exc}") from exc
        if not pong_map:
            raise HTTPException(status_code=503, detail="No Celery workers responded within 3s")
        return {
            "status": "ok",
            "workers": [{"name": name, "ok": payload.get("ok")} for name, payload in pong_map.items()],
        }
    ```
- **Validate**:
  ```bash
  cd backend && python -c "from app.routers.health import router; print([r.path for r in router.routes])"
  ```

### Task 6: Wire health router + signal handlers in `main.py`

- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**:
  - Remove the inline `@app.get("/health")` handler (moved to `routers/health.py`).
  - `from app.routers import health` and `app.include_router(health.router)`.
  - In the lifespan, add: `from app.services.langfuse_monitor import langfuse_monitor; langfuse_monitor.connect()` and on teardown `langfuse_monitor.disconnect()`.
  - Wire `worker_ready` and `worker_shutdown` signal handlers on the Celery `app` instance. The decorator fires only inside the worker process; in the FastAPI process it's a harmless no-op registration.
    ```python
    from celery.signals import worker_ready, worker_shutdown
    from celery_worker import app as celery_app

    logger = logging.getLogger(__name__)

    @worker_ready.connect
    def _on_worker_ready(sender=None, **kwargs):
        logger.info("celery worker ready: %s", sender)

    @worker_shutdown.connect
    def _on_worker_shutdown(sender=None, **kwargs):
        logger.info("celery worker shutting down: %s", sender)
    ```
- **Validate**: `cd backend && python -c "from app.main import app; print([r.path for r in app.routes if 'health' in r])"`

### Task 7: Config additions

- **File**: `backend/app/config.py`
- **Action**: UPDATE (additive)
- **Implement**: Add `celery_result_db: int = 1` and `langfuse_task_error_enabled: bool = True`. All other fields unchanged.
- **Validate**: `cd backend && python -c "from app.config import settings; print(settings.celery_result_db, settings.langfuse_task_error_enabled)"`

### Task 8: Test fixtures in `conftest.py`

- **File**: `backend/tests/conftest.py`
- **Action**: UPDATE (additive)
- **Implement**:
  - `celery_app` fixture: imports `from celery_worker import app`, sets `app.conf.task_always_eager = True`, yields `app`, then resets to `False` in teardown. Must be session-scoped because Celery app config is module-level.
    ```python
    @pytest.fixture(scope="session")
    def celery_app():
        from celery_worker import app
        original = app.conf.task_always_eager
        app.conf.task_always_eager = True
        yield app
        app.conf.task_always_eager = original
    ```
  - `langfuse_monitor` fixture: imports `langfuse_monitor`, sets `_ready = True` with a `MagicMock()` for `_client`, yields `(monitor, mock)`, resets in teardown.
    ```python
    @pytest.fixture
    def langfuse_monitor():
        from app.services.langfuse_monitor import langfuse_monitor as _mon
        mock = MagicMock()
        _mon._client = mock
        _mon._ready = True
        yield _mon, mock
        _mon._ready = False
        _mon._client = None
    ```
  - `celery_inspect` fixture: patches `app.control.inspect` to return a `MagicMock` whose `.ping()` returns a dict like `{"celery@worker1": {"ok": "pong"}}`. Yields the mock.
    ```python
    @pytest.fixture
    def celery_inspect(monkeypatch):
        from celery_worker import app
        mock = MagicMock()
        mock.return_value.ping.return_value = {"celery@worker1": {"ok": "pong"}}
        monkeypatch.setattr(app.control, "inspect", mock)
        return mock
    ```
  - `sync_db_session` fixture: builds a sync SQLite engine (`sqlite:///:memory:`), creates tables, yields a `Session`, disposes on teardown. Mirrors `db_session` but sync.
    ```python
    @pytest.fixture
    def sync_db_session():
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session, sessionmaker
        from app.db import Base
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        SessionFactory = sessionmaker(bind=engine, expire_on_commit=False)
        session = SessionFactory()
        try:
            yield session
        finally:
            session.close()
            engine.dispose()
    ```
- **Validate**: `cd backend && pytest tests/test_redis_client.py -v` (regression check on conftest)

### Task 9: `test_celery_worker.py` (config + signals)

- **File**: `backend/tests/test_celery_worker.py`
- **Action**: CREATE
- **Implement** (4 test classes, 9 cases):
  - `TestConfig::test_broker_url_matches_settings_redis_url` — `assert app.conf.broker_url == settings.redis_url`.
  - `TestConfig::test_result_backend_uses_separate_db` — parse `app.conf.result_backend` and assert path is `/{settings.celery_result_db}`.
  - `TestConfig::test_acks_late_enabled` — `assert app.conf.task_acks_late is True`.
  - `TestConfig::test_prefetch_multiplier_is_one` — `assert app.conf.worker_prefetch_multiplier == 1`.
  - `TestConfig::test_max_tasks_per_child_set` — `assert app.conf.worker_max_tasks_per_child == 50`.
  - `TestConfig::test_time_limits_configured` — assert `task_time_limit == 600` and `task_soft_time_limit == 540`.
  - `TestConfig::test_serializer_is_json` — `assert app.conf.task_serializer == "json"`.
  - `TestConfig::test_result_expires_set` — `assert app.conf.result_expires == 3600`.
  - `TestSignals::test_worker_ready_handler_registered` — assert `worker_ready` signal has at least one receiver.
  - `TestSignals::test_worker_shutdown_handler_registered` — assert `worker_shutdown` signal has at least one receiver.
- **Validate**: `cd backend && pytest tests/test_celery_worker.py -v`

### Task 10: `test_process_pdf.py` (eager-mode task tests)

- **File**: `backend/tests/test_process_pdf.py`
- **Action**: CREATE
- **Implement** (6 test classes, 11 cases) — all use `celery_app` (eager) + `sync_db_session` fixtures:
  - `TestRetryConfig::test_max_retries_is_three` — `assert process_pdf.max_retries == 3`.
  - `TestRetryConfig::test_autoretry_for_includes_transient_errors` — assert `S3Error`, `ConnectionError`, `OSError` in `process_pdf.autoretry_for`.
  - `TestRetryConfig::test_retry_backoff_enabled` — `assert process_pdf.retry_backoff is True`.
  - `TestHappyPath::test_marks_parsing_then_completed` — insert `Document(status="queued")`, call `process_pdf.apply(args=[str(doc.id)]).get()`, assert `result["status"] == "completed"`, re-query DB -> `status == "completed"`.
  - `TestStateTransitions::test_update_state_called_for_each_step` — monkeypatch `process_pdf.update_state` to record calls, then assert at least 5 calls (parsing, parsing_pdf, captioning, embedding, completed) in order.
  - `TestFailure::test_marks_failed_on_unexpected_exception` — monkeypatch `time.sleep` to raise `ValueError`, call `process_pdf.apply(args=[str(doc.id)])` -> raises, re-query DB -> `status == "failed"`.
  - `TestFailure::test_langfuse_error_event_emitted_on_failure` — combine failure case with `langfuse_monitor` fixture; assert `mock_client.create_event.assert_called_once()`, args include `name="process_pdf_error"` and `metadata["exception_type"] == "ValueError"`.
  - `TestFailure::test_langfuse_outage_does_not_break_failure_handling` — configure `mock_client.create_event.side_effect = ConnectionError(...)`; assert task still marks `Document.status="failed"` and still re-raises.
  - `TestNoLangfuse::test_graceful_skip_when_keys_absent` — set `langfuse_monitor._ready = False`, trigger failure, assert no exception from the Langfuse call (skipped silently).
  - `TestAutoretry::test_s3_error_does_not_immediately_mark_failed` (slow) — monkeypatch the placeholder `time.sleep` step to raise `S3Error`; assert `apply()` raises (retries exhausted after 3 attempts in eager mode) but DB `status` is still `"parsing"` (retriable errors don't write `failed`). Gate with `@pytest.mark.slow`.
  - `TestAutoretry::test_s3_error_retries_three_times` (slow) — same setup, count retry attempts by patching `process_pdf.retry`; assert 3 retries.
- **Validate**: `cd backend && pytest tests/test_process_pdf.py -v -m "not slow"`

### Task 11: `test_health_router.py`

- **File**: `backend/tests/test_health_router.py`
- **Action**: CREATE
- **Implement** (3 test classes, 5 cases):
  - `TestBase::test_root_health_returns_ok` — `GET /health` returns `{"status": "ok", "version": "0.1.0"}`.
  - `TestCeleryHealth::test_200_when_workers_respond` — `celery_inspect` mock returns `{"celery@w1": {"ok": "pong"}}`; assert 200, body contains `workers[0].name == "celery@w1"`.
  - `TestCeleryHealth::test_503_when_no_workers` — `inspect().ping` returns `None`; assert 503 with `detail` containing "No Celery workers".
  - `TestCeleryHealth::test_503_on_timeout` — `inspect(timeout=...)` returns `{}`; assert 503.
  - `TestCeleryHealth::test_uses_thread_to_avoid_blocking` — patch `asyncio.to_thread`; assert called with `inspect(timeout=3.0).ping`.
- **Validate**: `cd backend && pytest tests/test_health_router.py -v`

### Task 12: Update `pytest.ini` for slow marker

- **File**: `backend/pytest.ini`
- **Action**: UPDATE (additive)
- **Implement**: Add `markers = slow: marks tests as slow (deselect with -m 'not slow')` to the existing config.
- **Validate**: `cd backend && pytest --collect-only tests/test_process_pdf.py -q` (verify the marker is registered)

### Task 13: Decision log postmortem

- **File**: `.agents/decisions/story-11-celery-worker-bootstrap.md`
- **Action**: CREATE (after implementation, per team convention)
- **Implement**: Sections 1-6 mirroring `story-10-upload-endpoint-quota-rate-limit.md` structure: summary, key decisions, errors encountered, workarounds, what went right/wrong, lessons learned. This gets written at the end of implementation, not now.

---

## Validation

```bash
# Import smoke (config + task + langfuse + health)
cd backend && python -c "
from celery_worker import app
from app.workers.tasks import process_pdf
from app.services.langfuse_monitor import langfuse_monitor
from app.routers.health import router
print('broker:', app.conf.broker_url)
print('backend:', app.conf.result_backend)
print('acks_late:', app.conf.task_acks_late)
print('prefetch:', app.conf.worker_prefetch_multiplier)
print('max_tasks_per_child:', app.conf.worker_max_tasks_per_child)
print('task:', process_pdf.name, 'max_retries:', process_pdf.max_retries)
print('langfuse ready:', langfuse_monitor._ready)
print('health routes:', [r.path for r in router.routes])
"

# Full test suite (target: 63 existing + ~24 new = ~87)
cd backend && pytest -v

# Celery app boots without errors (config validation)
cd backend && celery -A celery_worker inspect ping --timeout 3
# Expected (no worker running locally): "Error: No nodes replied within time constraint"
# This proves the inspect call works; the 503 path is exercised by the unit test.

# Health endpoint via the FastAPI app
cd backend && python -c "
import asyncio
from httpx import ASGITransport, AsyncClient
from app.main import app
async def go():
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://t') as c:
        r = await c.get('/health')
        print(r.status_code, r.json())
        r = await c.get('/health/celery')
        print(r.status_code, r.json())
asyncio.run(go())
"
```

---

## Acceptance Criteria

- [ ] `docker compose up` brings up `celery-worker` container; logs `celery worker ready: celery@<hostname>` -> covered by `TestSignals::test_worker_ready_handler_registered` + manual smoke
- [ ] Enqueued task executes and returns a result -> `TestHappyPath::test_marks_parsing_then_completed`
- [ ] Task failure -> `Document.status="failed"` + exception logged + Langfuse error event emitted -> `TestFailure::test_marks_failed_on_unexpected_exception` + `TestFailure::test_langfuse_error_event_emitted_on_failure`
- [ ] `GET /health/celery` returns 200 when workers respond, 503 otherwise -> `TestCeleryHealth` (3 cases)
- [ ] All 63 existing tests pass; ~24 new tests added; no comments in any new/modified file
- [ ] `process_pdf` uses a sync SQLAlchemy session (no `asyncio.run` inside Celery task)
- [ ] Celery config has `task_acks_late=True`, `worker_prefetch_multiplier=1`, `worker_max_tasks_per_child=50`
- [ ] Retriable errors (`S3Error`, `ConnectionError`, `OSError`) auto-retry up to 3 times with backoff; non-retriable errors mark `failed` immediately
- [ ] Langfuse outage does not break task error handling (`TestFailure::test_langfuse_outage_does_not_break_failure_handling`)
- [ ] No new top-level dependencies (uses already-present `celery[redis]`, `sqlalchemy`, `langfuse`)

## Key Design Decisions

1. **Sync SQLAlchemy in the Celery task body.** Celery's prefork model is sync; mixing in `asyncio.run` (the STORY-10 stub) is fragile and the postmortem explicitly flagged it. Opening a fresh sync engine per task and disposing in `finally` keeps each task isolated with no module-level pool bloat. Two engines coexist in the project (async in FastAPI, sync in Celery worker) but never in the same process.
2. **State-machine skeleton in the task body, even though Docling/captioning/embedding are STORY-12/13/14.** `update_state()` is the contract that `GET /upload/status/{task_id}` (STORY-20) will poll. Shipping the skeleton now means STORY-20 can be implemented against a real progress stream and the placeholders are obvious drop-in points.
3. **`task_acks_late=True` + `worker_prefetch_multiplier=1`.** Trades throughput for safety: if the worker crashes mid-Docling-process, the task is re-queued. Prefetch=1 means a crashed worker doesn't lose 4 in-flight unacked tasks. Critical when STORY-12 lands (Docling can take minutes per document).
4. **Langfuse error event inside the failure path, not as a decorator.** Decorator-based tracing couples the failure path to a function-shape assumption and is harder to test. Direct `langfuse_monitor.record_task_error(...)` call is testable, swappable, and matches how STORY-23 will likely structure its wider tracing work.
5. **Langfuse monitor is graceful-degrade.** `record_task_error` is a no-op if Langfuse keys are absent, and a Langfuse outage during the call is caught and logged - the task still marks `Document.status="failed"` and still re-raises. Matches PRD §14 risk row "OpenRouter API downtime" mitigation philosophy.
6. **Health endpoint uses `asyncio.to_thread` around `inspect().ping()`.** Celery's control RPC is sync and can block up to `timeout` seconds; calling it directly from an async handler would stall the event loop. 3 s timeout keeps the `/health/celery` endpoint fast under all conditions.
7. **No `celery beat` schedules in this story.** The processing pipeline is event-driven (uploads enqueue tasks). Beat is for periodic jobs (e.g., cleanup, indexing) and isn't on the critical path.
8. **`process_pdf` updates `Document.status` only at boundaries.** The intermediate `update_state()` calls go to the Celery result backend (and Langfuse in the future), not to Postgres. This avoids a write storm on the DB and keeps the row status coarse-grained for `GET /documents` consumers (STORY-21).
9. **`worker_max_tasks_per_child=50` chosen empirically.** Docling can leak memory; 50 docs is a safe restart cadence that gives ~50×5min ≈ 4h of continuous work between worker restarts, well above the per-document processing budget.
10. **No `chat_enabled:{user_id}` Redis flag in this story.** PRD §7 Feature 2 step 7 puts that flag on completion of the Celery task. STORY-14 (embedding -> Qdrant upsert) is the natural place to set it, because that's when the document becomes queryable. STORY-11 only defines the state machine and result schema that will feed into that decision.

## Risks

| Risk | Mitigation |
|------|------------|
| Eager-mode tests pass but real worker diverges | `celery -A celery_worker inspect ping` smoke in the Validation block; one `@pytest.mark.slow` test that exercises the actual `S3Error` retry loop end-to-end |
| `app.control.inspect().ping()` hangs on broker outage | Strict 3 s timeout; 503 returned; no in-flight wait |
| `langfuse_monitor` `flush()` in worker `disconnect()` blocks shutdown | `disconnect()` is best-effort with a swallowed exception; not in the task body |
| Sync engine + async engine have different drivers; naive `database_url.replace("+asyncpg", "")` may not handle other dialects | Use `sqlalchemy.URL.create(...)` in `_build_sync_engine` for robust URL manipulation |
| `task_always_eager=True` in tests masks JSON serialization of `Document.id` (UUID) | Existing tests already convert `document_id` to `str` before calling `.delay()`; the eager-mode tests mirror that |
| Eager mode bypasses `acks_late` semantics | Acceptable - eager mode is for assertion, not for fault-tolerance verification |
| `worker_max_tasks_per_child=50` causes mid-task restart on long Docling runs (STORY-12) | Celery's `task_acks_late=True` ensures the task is re-queued; user sees a longer `parsing` step but no data loss |
| Test for `test_s3_error_does_not_immediately_mark_failed` is slow in eager mode (3 retries × no sleep) | Gate with `@pytest.mark.slow`; default `pytest -m "not slow"` skips it |
| New `routers/health.py` collides with the inline `/health` in `main.py` | Story explicitly removes the inline handler in Task 6 |

## Out of Scope (deferred)

- Docling parser body in `process_pdf` -> **STORY-12**
- Image captioning via OpenRouter -> **STORY-13**
- Embedding + Qdrant upsert + `chat_enabled:{user_id}` flag -> **STORY-14**
- `GET /upload/status/{document_id}` polling endpoint -> **STORY-20**
- Full Langfuse tracing of retrieval and generation spans -> **STORY-23**
- Frontend `UploadPanel` with progress UI -> **STORY-20**
- `DELETE /documents/{id}` and `POST /cleanup/all` -> **STORY-21**
- Celery `beat` for periodic cleanup jobs -> post-MVP
- Caddy `/health/celery` reverse-proxy passthrough -> handled by existing `/api/*` rule in `Caddyfile:2`

## Test Plan (per class)

| File | Test class | Cases | Target |
|------|------------|-------|--------|
| `test_celery_worker.py` | `TestConfig` | 8 | broker URL, backend URL split, acks_late, prefetch, max_tasks_per_child, time limits, serializer, result_expires |
| `test_celery_worker.py` | `TestSignals` | 2 | worker_ready, worker_shutdown handlers registered |
| `test_process_pdf.py` | `TestRetryConfig` | 3 | max_retries=3, autoretry_for includes transient errors, retry_backoff=True |
| `test_process_pdf.py` | `TestHappyPath` | 1 | parsing -> completed; result returned |
| `test_process_pdf.py` | `TestStateTransitions` | 1 | update_state called for each of 5 steps in order |
| `test_process_pdf.py` | `TestFailure` | 3 | marks failed on unretriable, emits Langfuse event, Langfuse outage doesn't break failure handling |
| `test_process_pdf.py` | `TestNoLangfuse` | 1 | graceful skip when keys absent |
| `test_process_pdf.py` | `TestAutoretry` | 2 | S3Error retried 3 times; doesn't write `failed` (slow) |
| `test_health_router.py` | `TestBase` | 1 | `/health` returns ok |
| `test_health_router.py` | `TestCeleryHealth` | 4 | 200 with workers, 503 on no workers, 503 on timeout, uses to_thread |
| **Total new** | | **26** | (incl. 2 slow; default run = 24) |
| **Existing** | | 63 | preserved |
| **Grand total** | | **89** | (default), **91** (with slow) |
