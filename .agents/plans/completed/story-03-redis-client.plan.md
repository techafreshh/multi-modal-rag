# Plan: Configure Redis Client and Basic Utilities

## Summary

Create a module-level singleton async Redis client wrapped around `redis.asyncio` with connection pooling. Expose `increment_with_ttl()`, `get()`, `set()`, `delete()`, and `exists()` helper methods for use by rate limiting (STORY-10), feature flags (STORY-16), and Celery (STORY-11). Wire pool initialization and shutdown into the FastAPI lifespan. Add pytest infrastructure and test coverage for all helper methods and Redis-down scenarios.

## User Story

As a developer
I want a reusable Redis client utility
So that rate limiting, Celery broker, and feature flags can be managed consistently

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | SMALL |
| Systems Affected | Backend, Redis |
| Jira Issue | STORY-03 |

---

## Patterns to Follow

### Module-Level Singleton
```
// SOURCE: backend/app/config.py:31
settings = Settings()
```
Instantiate at module level. No metaclass, no `__new__`, no lazy init guard. Import the instance everywhere.

### Async Engine with Connection Pooling
```
// SOURCE: backend/app/db/engine.py:5-10
engine = create_async_engine(
    settings.database_url,
    pool_size=10,
    max_overflow=5,
    pool_pre_ping=True,
    echo=settings.app_env == "development",
)
```
Pool configuration passed directly at construction time with keyword arguments.

### FastAPI Lifespan for Startup/Shutdown
```
// SOURCE: backend/app/main.py:8-10
@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
```
Startup logic goes before `yield`, shutdown logic after.

### App-Prefix Imports
```
// SOURCE: backend/app/db/engine.py:3, main.py:5
from app.config import settings
from app.config import settings
```
All intra-project imports use the `app.` prefix.

### PEP 604 Union Types
```
// SOURCE: backend/app/config.py:7, models.py:18-19
redis_url: str = "redis://localhost:6379/0"
email: Mapped[str | None] = mapped_column(String(255), nullable=True)
```
Use `str | None` for optional fields, simple `type = default` for settings.

### Structured Error Responses
```
// SOURCE: AGENTS.md line 249
Structured error responses: {"detail": "message"}
```
FastAPI default — raise `HTTPException(status_code=..., detail="...")`.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/__init__.py` | CREATE | Package init for services module |
| `backend/app/services/redis_client.py` | CREATE | Singleton async Redis client with connection pool and helper methods |
| `backend/app/main.py` | UPDATE | Wire Redis pool init (health check) and shutdown into lifespan |
| `backend/tests/__init__.py` | CREATE | Package init for tests |
| `backend/tests/conftest.py` | CREATE | Pytest fixtures: Redis mock, client instance |
| `backend/tests/test_redis_client.py` | CREATE | Tests for all 5 helper methods + error handling |
| `backend/requirements.txt` | UPDATE | Add pytest + fakeredis for test dependencies |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Create services/__init__.py

- **File**: `backend/app/services/__init__.py`
- **Action**: CREATE
- **Implement**: Empty file (match existing `backend/app/__init__.py` pattern — 0 lines). No re-exports needed for this story.
- **Mirror**: `backend/app/__init__.py:0` — empty init
- **Validate**: `python3 -m py_compile backend/app/services/__init__.py`

### Task 2: Create Redis Client Singleton

- **File**: `backend/app/services/redis_client.py`
- **Action**: CREATE
- **Implement**:

**Class: `RedisClient`** — wraps `redis.asyncio.Redis`:

1. **`__init__(self)`**: Create `redis.asyncio.ConnectionPool.from_url(settings.redis_url, max_connections=20, decode_responses=True)` and store as `self._pool`. Set `self._client = None`, `self._ready = False`.

2. **`async connect(self) -> None`**: Create `redis.asyncio.Redis(connection_pool=self._pool)` and store as `self._client`. Call `await self._client.ping()` to health-check. Set `self._ready = True`. If Redis is unreachable, exception propagates (fail fast at startup).

3. **`async disconnect(self) -> None`**: Call `await self._client.aclose()` if client exists, then `await self._pool.disconnect()`. Set `self._ready = False`.

4. **`_ensure_connected(self) -> Redis`**: Returns `self._client` if `self._ready`, otherwise raises `RuntimeError`.

5. **`async increment_with_ttl(self, key: str, ttl: int = 3600) -> int`**: `INCR key`, if result == 1, `EXPIRE key ttl`. Returns count.

6. **`async get(self, key: str) -> str | None`**: Wraps `await client.get(key)`.

7. **`async set(self, key: str, value: str, ttl: int | None = None) -> bool`**: Wraps `await client.set(key, value, ex=ttl)`.

8. **`async delete(self, key: str) -> bool`**: Wraps `await client.delete(key)`.

9. **`async exists(self, key: str) -> bool`**: Wraps `await client.exists(key)`.

**Module-level singleton**: `redis_client = RedisClient()`

**Imports**: `import redis.asyncio as aioredis`, `from app.config import settings`

- **Mirror**: 
  - Singleton: `backend/app/config.py:31`
  - Pool config: `backend/app/db/engine.py:5-10`
  - Import style: `backend/app/db/engine.py:3`
- **Validate**: `python3 -m py_compile backend/app/services/redis_client.py`

### Task 3: Wire Redis into FastAPI Lifespan

- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**:
  - Import `redis_client` from `app.services.redis_client`
  - `await redis_client.connect()` before `yield`
  - `await redis_client.disconnect()` after `yield`
- **Mirror**: `backend/app/main.py:8-10`
- **Validate**: `python3 -m py_compile backend/app/main.py`

### Task 4: Add Test Dependencies

- **File**: `backend/requirements.txt`
- **Action**: UPDATE
- **Implement**: Append `pytest>=8.0.0`, `pytest-asyncio>=0.24.0`, `fakeredis[py]>=2.26.0`
- **Mirror**: `backend/requirements.txt:1-38`
- **Validate**: Syntax check

### Task 5: Create Test Conftest

- **File**: `backend/tests/conftest.py`
- **Action**: CREATE
- **Implement**: `@pytest_asyncio.fixture` creating a `RedisClient` instance backed by `fakeredis.aioredis.FakeRedis` with `decode_responses=True`. Yields client, then `await fake.aclose()`.
- **Mirror**: Standard pytest async fixture patterns
- **Validate**: `python3 -m py_compile backend/tests/conftest.py`

### Task 6: Create redis_client Tests

- **File**: `backend/tests/test_redis_client.py`
- **Action**: CREATE
- **Implement**: 7 async tests:
  1. `increment_with_ttl` first call → returns 1, TTL > 0
  2. `increment_with_ttl` twice → returns 1 then 2
  3. `set` + `get` roundtrip
  4. `get` missing key → None
  5. `exists` — True then False after delete
  6. `delete` → returns 1 then 0
  7. `_ensure_connected` when `_ready = False` → raises RuntimeError
- **Mirror**: Standard pytest async patterns
- **Validate**: `cd backend && python -m pytest tests/ -v`

### Task 7: Validation

Run syntax checks on all new files, then run pytest.

---

## Acceptance Criteria

- [ ] `await redis_client.connect()` establishes connection pool and pings Redis in FastAPI lifespan
- [ ] `increment_with_ttl("key", ttl)` returns 1 on first call and sets TTL; returns increment on subsequent calls
- [ ] `set("key", "value")` / `get("key")` round-trips correctly
- [ ] `get("nonexistent")` returns `None`
- [ ] `exists("key")` returns True/False correctly
- [ ] `delete("key")` removes key and returns True; returns False when already deleted
- [ ] If Redis is unreachable at startup, FastAPI fails to start with a clear error
- [ ] Module-level singleton `redis_client` is importable from `app.services.redis_client`
- [ ] All 7 tests pass with `pytest`
- [ ] Pool uses `max_connections=20` and `decode_responses=True`
