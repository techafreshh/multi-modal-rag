# Plan: Bootstrap Qdrant Collection with Payload Schema

## Summary

Add an async `QdrantClientWrapper` singleton that connects to Qdrant on FastAPI startup, creates the `manual_chunks` collection (768-dim, Cosine distance) if missing, and creates keyword payload indexes on `user_id` and `doc_id`. All operations are idempotent for repeated startup. Expose `get_client()` for downstream services (STORY-14 embedding, STORY-15 retrieval). Backed by `AsyncQdrantClient` for consistency with the project's async-everywhere style. Test with Qdrant's built-in `:memory:` mode — no extra dependencies.

## User Story

As a developer
I want a Qdrant collection for manual chunks
So that text and image caption embeddings can be stored and retrieved with metadata filtering

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | SMALL |
| Systems Affected | Backend, Qdrant |
| Jira Issue | STORY-04 |

---

## Patterns to Follow

### Module-level singleton service
```
// SOURCE: backend/app/services/redis_client.py:64
redis_client = RedisClient()
```
Instantiate at module level. No metaclass, no lazy-init guard. Import the instance everywhere.

### Async client wrapper with connect/disconnect lifecycle
```
// SOURCE: backend/app/services/redis_client.py:12-29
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
```
Two-state (`_ready` boolean) with explicit init/teardown. Health-check inside `connect()`.

### `_ensure_connected` internal guard
```
// SOURCE: backend/app/services/redis_client.py:31-34
def _ensure_connected(self) -> aioredis.Redis:
    if not self._ready or self._client is None:
        raise RuntimeError("Redis client not connected")
    return self._client
```
Public methods call this first; private init never does. Test mirrors this with `_ready = False`.

### FastAPI lifespan wiring
```
// SOURCE: backend/app/main.py:9-15
@asynccontextmanager
async def lifespan(app: FastAPI):
    await redis_client.connect()
    try:
        yield
    finally:
        await redis_client.disconnect()
```
Add Qdrant before Redis (or after — both work; deterministic order aids debugging). All init in the pre-`yield` block, all teardown in `finally`.

### Pydantic settings singleton
```
// SOURCE: backend/app/config.py:31
settings = Settings()
```
Add new fields (`embedding_model`, `qdrant_vector_size`) to the existing `Settings` class with defaults. Env vars override at startup.

### App-prefix imports
```
// SOURCE: backend/app/services/redis_client.py:1-3
import redis.asyncio as aioredis
from app.config import settings
```
All intra-project imports use `from app...`. Use `qdrant_client.AsyncQdrantClient` and `qdrant_client.http.models as qmodels`.

### Pytest async fixture pattern
```
// SOURCE: backend/tests/conftest.py:7-17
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
Build a real instance, inject the inner client via direct attribute assignment, yield, teardown. Qdrant fixture uses `AsyncQdrantClient(":memory:")` as the inner client (no fakeredis-style lib exists for Qdrant; in-memory is the official approach per qdrant-client tests).

### Test class grouping + descriptive names
```
// SOURCE: backend/tests/test_redis_client.py:6-18
class TestIncrementWithTTL:
    async def test_first_call_returns_1_and_sets_ttl(self, redis_client: RedisClient):
        count = await redis_client.increment_with_ttl("counter:test", ttl=3600)
        assert count == 1
```
Group related tests in classes; name tests as `test_<expected_behavior>`. pytest-asyncio in auto mode (set in `pytest.ini`) means no `@pytest.mark.asyncio` needed.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/config.py` | UPDATE | Add `embedding_model` and `qdrant_vector_size` settings for model swap flexibility |
| `.env.example` | UPDATE | Document the two new env vars |
| `backend/app/services/qdrant_setup.py` | CREATE | `QdrantClientWrapper` singleton with connect/disconnect/setup_collection/get_client |
| `backend/app/main.py` | UPDATE | Wire `qdrant_client.connect()` into lifespan alongside Redis |
| `backend/tests/conftest.py` | UPDATE | Add `qdrant_client` fixture backed by `AsyncQdrantClient(":memory:")` |
| `backend/tests/test_qdrant_setup.py` | CREATE | 6 tests: collection creation, dim/distance, both indexes, idempotency, get_client, not-ready guard |

No `requirements.txt` changes — `qdrant-client>=1.12.0` is already pinned and `:memory:` mode is built-in.

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Add embedding model + vector size to settings

- **File**: `backend/app/config.py`
- **Action**: UPDATE
- **Implement**: Add two fields to the `Settings` class (insert near the Qdrant-related fields at lines 8-9 for locality):

```python
embedding_model: str = "nomic-ai/nomic-embed-text-v1.5"
qdrant_vector_size: int = 768
```

- **Mirror**: `backend/app/config.py:4-25` — same `class Settings(BaseSettings)` style with `field: type = default`
- **Validate**: `python3 -m py_compile backend/app/config.py`

### Task 2: Document new env vars

- **File**: `.env.example`
- **Action**: UPDATE
- **Implement**: Add (near the Qdrant block at lines 14-15):

```bash
EMBEDDING_MODEL=nomic-ai/nomic-embed-text-v1.5
QDRANT_VECTOR_SIZE=768
```

- **Mirror**: `.env.example:14-15` — same `KEY=value` style
- **Validate**: Read file back, confirm format

### Task 3: Create Qdrant client wrapper

- **File**: `backend/app/services/qdrant_setup.py`
- **Action**: CREATE
- **Implement**:

```python
from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qmodels

from app.config import settings


DISTANCE = qmodels.Distance.COSINE


class QdrantClientWrapper:
    def __init__(self) -> None:
        self._client: AsyncQdrantClient | None = None
        self._ready: bool = False

    async def connect(self) -> None:
        self._client = AsyncQdrantClient(url=settings.qdrant_url)
        await self._client.get_collections()
        await self.setup_collection()
        self._ready = True

    async def disconnect(self) -> None:
        self._ready = False
        if self._client:
            await self._client.close()
            self._client = None

    def get_client(self) -> AsyncQdrantClient:
        self._ensure_connected()
        return self._client  # type: ignore[return-value]

    async def setup_collection(self) -> None:
        client = self._ensure_connected()
        name = settings.qdrant_collection

        if not await client.collection_exists(collection_name=name):
            await client.create_collection(
                collection_name=name,
                vectors_config=qmodels.VectorParams(
                    size=settings.qdrant_vector_size,
                    distance=DISTANCE,
                ),
            )

        await self._ensure_payload_index(client, name, "user_id", qmodels.PayloadSchemaType.KEYWORD)
        await self._ensure_payload_index(client, name, "doc_id", qmodels.PayloadSchemaType.KEYWORD)

    @staticmethod
    async def _ensure_payload_index(
        client: AsyncQdrantClient,
        collection: str,
        field: str,
        schema: qmodels.PayloadSchemaType,
    ) -> None:
        info = await client.get_collection(collection_name=collection)
        existing = (info.payload_schema or {}).get(field)
        if existing is None:
            await client.create_payload_index(
                collection_name=collection,
                field_name=field,
                field_schema=schema,
            )

    def _ensure_connected(self) -> AsyncQdrantClient:
        if not self._ready or self._client is None:
            raise RuntimeError("Qdrant client not connected")
        return self._client  # type: ignore[return-value]


qdrant_client = QdrantClientWrapper()
```

- **Mirror**:
  - Singleton: `backend/app/services/redis_client.py:64`
  - connect/disconnect: `backend/app/services/redis_client.py:12-29`
  - `_ensure_connected`: `backend/app/services/redis_client.py:31-34`
- **Validate**: `python3 -m py_compile backend/app/services/qdrant_setup.py`

### Task 4: Wire Qdrant into FastAPI lifespan

- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**: Add `from app.services.qdrant_setup import qdrant_client` import. In `lifespan`, add `await qdrant_client.connect()` before the Redis connect call, and `await qdrant_client.disconnect()` in the `finally` block after Redis disconnect.
- **Mirror**: `backend/app/main.py:5-15`
- **Validate**: `python3 -m py_compile backend/app/main.py`

### Task 5: Add Qdrant fixture to conftest

- **File**: `backend/tests/conftest.py`
- **Action**: UPDATE
- **Implement**: Append a new `pytest_asyncio.fixture` named `qdrant_client` that:
  1. Creates `qd = AsyncQdrantClient(":memory:")`
  2. Instantiates `wrapper = QdrantClientWrapper()`, sets `wrapper._client = qd`, `wrapper._ready = True`
  3. `await wrapper.setup_collection()`
  4. `yield wrapper`
  5. `await qd.close()`; reset `wrapper._ready = False`
- **Mirror**: `backend/tests/conftest.py:1-17`
- **Validate**: `python3 -m py_compile backend/tests/conftest.py`

### Task 6: Create Qdrant setup tests

- **File**: `backend/tests/test_qdrant_setup.py`
- **Action**: CREATE
- **Implement**: 6 tests grouped in 4 classes, all using the `qdrant_client` fixture:

```python
import pytest

from app.services.qdrant_setup import QdrantClientWrapper


class TestCollectionCreation:
    async def test_creates_collection_with_768_dim_cosine(self, qdrant_client: QdrantClientWrapper):
        info = await qdrant_client.get_client().get_collection(
            collection_name="manual_chunks"
        )
        vectors = info.config.params.vectors
        assert vectors.size == 768
        assert vectors.distance.name == "COSINE" or str(vectors.distance) == "Distance.COSINE"


class TestPayloadIndexes:
    async def test_user_id_keyword_index_exists(self, qdrant_client: QdrantClientWrapper):
        info = await qdrant_client.get_client().get_collection(
            collection_name="manual_chunks"
        )
        assert "user_id" in (info.payload_schema or {})
        assert info.payload_schema["user_id"].data_type == "keyword"

    async def test_doc_id_keyword_index_exists(self, qdrant_client: QdrantClientWrapper):
        info = await qdrant_client.get_client().get_collection(
            collection_name="manual_chunks"
        )
        assert "doc_id" in (info.payload_schema or {})
        assert info.payload_schema["doc_id"].data_type == "keyword"


class TestIdempotency:
    async def test_setup_collection_twice_does_not_error(self, qdrant_client: QdrantClientWrapper):
        await qdrant_client.setup_collection()
        assert await qdrant_client.get_client().collection_exists(
            collection_name="manual_chunks"
        )


class TestGetClient:
    async def test_returns_underlying_async_client(self, qdrant_client: QdrantClientWrapper):
        from qdrant_client import AsyncQdrantClient
        assert isinstance(qdrant_client.get_client(), AsyncQdrantClient)

    def test_raises_when_not_ready(self):
        wrapper = QdrantClientWrapper()
        wrapper._ready = False
        wrapper._client = None
        with pytest.raises(RuntimeError, match="Qdrant client not connected"):
            wrapper.get_client()
```

- **Mirror**: `backend/tests/test_redis_client.py:1-55` (class grouping, async test pattern, no explicit `@pytest.mark.asyncio` because `asyncio_mode = auto` in `pytest.ini`)
- **Validate**: `cd backend && python -m pytest tests/test_qdrant_setup.py -v`

### Task 7: Final validation

- **Action**: VALIDATE
- **Implement**:
  ```bash
  python3 -m py_compile backend/app/config.py
  python3 -m py_compile backend/app/services/qdrant_setup.py
  python3 -m py_compile backend/app/main.py
  python3 -m py_compile backend/tests/conftest.py
  python3 -m py_compile backend/tests/test_qdrant_setup.py
  cd backend && python -m pytest tests/ -v
  ```
- **Validate**: All 7 redis tests + 6 qdrant tests pass (13 total). No syntax errors.

---

## Validation

```bash
# Python syntax checks
python3 -m py_compile backend/app/config.py
python3 -m py_compile backend/app/services/qdrant_setup.py
python3 -m py_compile backend/app/main.py
python3 -m py_compile backend/tests/conftest.py
python3 -m py_compile backend/tests/test_qdrant_setup.py

# Full test suite (should be 13 passing: 7 redis + 6 qdrant)
cd backend && python -m pytest tests/ -v

# Manual: confirm .env.example documents new vars
cat .env.example | grep -E "EMBEDDING_MODEL|QDRANT_VECTOR_SIZE"

# Manual: confirm singleton is importable
cd backend && python -c "from app.services.qdrant_setup import qdrant_client, QdrantClientWrapper; print(type(qdrant_client).__name__)"
```

---

## Acceptance Criteria

- [ ] `qdrant_client.connect()` creates `manual_chunks` collection if absent, with `size=settings.qdrant_vector_size` (default 768) and `distance=COSINE`
- [ ] Collection has keyword payload index on `user_id`
- [ ] Collection has keyword payload index on `doc_id`
- [ ] Repeated `qdrant_client.connect()` calls are no-ops (no errors, no recreation)
- [ ] Repeated `setup_collection()` calls are no-ops
- [ ] Module-level singleton `qdrant_client` importable from `app.services.qdrant_setup`
- [ ] `QdrantClientWrapper` exposes `get_client()` returning the `AsyncQdrantClient` for STORY-14/15 use
- [ ] `get_client()` raises `RuntimeError("Qdrant client not connected")` when `_ready = False`
- [ ] FastAPI lifespan integrates Qdrant connect (startup) and disconnect (shutdown)
- [ ] `embedding_model` and `qdrant_vector_size` added to `app.config.Settings` with defaults
- [ ] `EMBEDDING_MODEL` and `QDRANT_VECTOR_SIZE` documented in `.env.example`
- [ ] All 6 new Qdrant tests pass
- [ ] All 7 existing Redis tests still pass (no regression)
- [ ] Python syntax checks pass on all changed files

---

## Risk & Mitigations

| Risk | Mitigation |
|------|------------|
| `AsyncQdrantClient(url=...)` constructor signature varies across `qdrant-client` 1.x versions | Pin version in `requirements.txt` (already `>=1.12.0`); if it fails, fall back to `AsyncQdrantClient(host=..., port=...)` parsing `settings.qdrant_url` via `urllib.parse.urlparse`. Verified pattern in qdrant-client 1.6.1+. |
| `:memory:` mode requires a real local Qdrant binary to spawn in-process | This is supported and tested by the qdrant-client project itself (`tests/test_async_qdrant_client.py::test_async_qdrant_client_local`). If a CI environment lacks it, swap the fixture to a `unittest.mock.AsyncMock` mirroring the redis pattern. |
| `create_payload_index` may raise on duplicate creation | Mitigation: use `_ensure_payload_index` which checks `payload_schema` first. Avoids try/except flow. |
| `qdrant_client.get_collections()` (health check) may be slow on a remote server | Single call at startup, then cached. Acceptable. |
| Disconnect ordering in lifespan — what if Qdrant fails before Redis connects? | Qdrant connect runs first; if it raises, the app fails to start (matches Redis "fail fast" pattern). Redis never connects. |
| Test fixture leaks state across tests if not torn down properly | Fixture sets `_ready = False` and calls `qd.close()` in teardown. `qdrant_client` is module-level — never used directly in tests; only via fixture. |
