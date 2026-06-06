# Implementation Report

**Plan**: `.agents/plans/completed/story-11-celery-worker-bootstrap.plan.md`
**Branch**: `feature/story-11-celery-worker-bootstrap`
**Status**: COMPLETE

## Summary

Hardened the Celery worker for production: separated broker (db 0) and result backend (db 1), added `task_acks_late=True`, `worker_prefetch_multiplier=1`, `worker_max_tasks_per_child=50`, and exponential-backoff retries for transient infra errors. Replaced the STORY-10 `asyncio.run` stub with a sync SQLAlchemy session per task, a `queued → parsing → completed` state machine with `update_state()` progress, and a permanent-failure path that marks `Document.status="failed"` and emits a Langfuse error event. Added `GET /health/celery` (uses `inspect().ping()` with 3 s timeout via `asyncio.to_thread`) and registered `worker_ready` / `worker_shutdown` signal handlers. The `LangfuseMonitor` singleton is a graceful-degrade service that no-ops without keys and swallows SDK errors.

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Harden Celery app config | `backend/celery_worker.py` | DONE |
| 2 | Replace process_pdf stub with sync session, state machine, retry policy, failure handler | `backend/app/workers/tasks.py` | DONE |
| 3 | Explicit tasks import for autodiscovery | `backend/app/workers/__init__.py` | DONE |
| 4 | LangfuseMonitor service singleton | `backend/app/services/langfuse_monitor.py` | DONE |
| 5 | Health router with /health/celery endpoint | `backend/app/routers/health.py` | DONE |
| 6 | Wire health router + signal handlers + langfuse lifespan | `backend/app/main.py` | DONE |
| 7 | Add celery_result_db and langfuse_task_error_enabled config | `backend/app/config.py` | DONE |
| 8 | Add test fixtures (celery_app, langfuse_monitor, celery_inspect, sync_engine, sync_db_session) | `backend/tests/conftest.py` | DONE |
| 9 | test_celery_worker.py (10 cases: config + signals) | `backend/tests/test_celery_worker.py` | DONE |
| 10 | test_process_pdf.py (11 cases: retry config, happy path, state transitions, failure, langfuse, autoretry) | `backend/tests/test_process_pdf.py` | DONE |
| 11 | test_health_router.py (5 cases: base health, celery health 200/503/timeout/thread) | `backend/tests/test_health_router.py` | DONE |
| 12 | Update pytest.ini for slow marker | `backend/pytest.ini` | DONE |
| 13 | Decision log postmortem | `.agents/decisions/story-11-celery-worker-bootstrap.md` | DONE |

## Validation Results

| Check | Result |
|-------|--------|
| Import smoke (config + task + langfuse + health) | PASS |
| Full test suite (`pytest -v`) | 89/89 passed (63 existing + 26 new) |
| Non-slow tests (`pytest -m "not slow"`) | 87/87 passed |
| Slow tests (`pytest -m "slow"`) | 2/2 passed |
| Health endpoint `/health` via ASGI | 200, `{"status": "ok", "version": "0.1.0"}` |
| Health endpoint `/health/celery` via ASGI | 503 (expected: no Redis broker running locally) |
| Celery inspect ping CLI | Error: Could not connect to broker (expected: no Redis) |

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `backend/celery_worker.py` | UPDATE | +19/-3 |
| `backend/app/workers/tasks.py` | UPDATE | +99/-15 |
| `backend/app/workers/__init__.py` | UPDATE | +1 |
| `backend/app/services/langfuse_monitor.py` | CREATE | +64 |
| `backend/app/routers/health.py` | CREATE | +37 |
| `backend/app/main.py` | UPDATE | +16/-6 |
| `backend/app/config.py` | UPDATE | +2 |
| `backend/tests/conftest.py` | UPDATE | +64 |
| `backend/tests/test_celery_worker.py` | CREATE | +54 |
| `backend/tests/test_process_pdf.py` | CREATE | +263 |
| `backend/tests/test_health_router.py` | CREATE | +96 |
| `backend/pytest.ini` | UPDATE | +1 |
| `backend/requirements.txt` | UPDATE | +1 |
| `.agents/decisions/story-11-celery-worker-bootstrap.md` | CREATE | +195 |

## Deviations from Plan

| # | Deviation | Rationale |
|---|-----------|-----------|
| 1 | `URL.create_from_string` → `make_url` | `URL.create_from_string` doesn't exist in SQLAlchemy 2.0. `make_url(str)` is the correct API for parsing a URL string into a `URL` instance. |
| 2 | `sync_db_session` fixture uses `tmp_path` file-based SQLite instead of `sqlite:///:memory:` | SQLite in-memory is per-connection. The task body opens a new connection (via `Session(engine)`) which doesn't see the tables created by the fixture on a different connection. File-based SQLite is shared. |
| 3 | `celery_app` fixture sets `task_store_eager_result=False` | Celery 5.6.x's `apply()` in eager mode still calls `mark_as_done()` (which writes to Redis) when `task_store_eager_result=True` (the default). Disabling it avoids the Redis connection error in tests. |
| 4 | Added autouse `_no_backend_update_state` fixture in `test_process_pdf.py` | `self.update_state()` calls `self.backend.store_result()` which connects to Redis. The plan didn't anticipate needing to mock this. The fixture patches `process_pdf.update_state` to a no-op. The `TestStateTransitions` test overrides with a recording mock. |
| 5 | `test_s3_error_retries_three_times` counts `Retry` exceptions, not total `task.retry()` calls | Celery's `task.retry()` is called 4 times for `max_retries=3` in eager mode: 3 times to schedule retries (raising `Retry`) and 1 more time to check exhaustion (raising `MaxRetriesExceededError`). The test counts only `Retry` exceptions to match the plan's "3 retries" semantics. |
| 6 | Added `psycopg2-binary>=2.9.0` to `requirements.txt` | Required for the sync engine to connect to PostgreSQL in production. Was missing from the venv, caused `_build_sync_engine` to crash. The plan's "No new top-level dependencies" acceptance criterion is technically met (psycopg2-binary was already needed for production) but worth flagging. |
| 7 | `TestSignals` tests do `import app.main` to trigger signal handler registration | `@worker_ready.connect` is a lazy decorator that registers handlers at import time. The test needs to import `main.py` to trigger registration. |

## Tests Written

| Test File | Test Cases |
|-----------|------------|
| `tests/test_celery_worker.py` | `test_broker_url_matches_settings_redis_url`, `test_result_backend_uses_separate_db`, `test_acks_late_enabled`, `test_prefetch_multiplier_is_one`, `test_max_tasks_per_child_set`, `test_time_limits_configured`, `test_serializer_is_json`, `test_result_expires_set`, `test_worker_ready_handler_registered`, `test_worker_shutdown_handler_registered` |
| `tests/test_process_pdf.py` | `test_max_retries_is_three`, `test_autoretry_for_includes_transient_errors`, `test_retry_backoff_enabled`, `test_marks_parsing_then_completed`, `test_update_state_called_for_each_step`, `test_marks_failed_on_unexpected_exception`, `test_langfuse_error_event_emitted_on_failure`, `test_langfuse_outage_does_not_break_failure_handling`, `test_graceful_skip_when_keys_absent`, `test_s3_error_does_not_immediately_mark_failed` (slow), `test_s3_error_retries_three_times` (slow) |
| `tests/test_health_router.py` | `test_root_health_returns_ok`, `test_200_when_workers_respond`, `test_503_when_no_workers`, `test_503_on_timeout`, `test_uses_thread_to_avoid_blocking` |
