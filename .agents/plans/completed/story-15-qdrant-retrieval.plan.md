# Plan: Qdrant Retrieval with User Filtering (STORY-15)

## Summary

Create an async `Retriever` service that embeds a user query with the existing `Embedder` (using the `search_query:` prefix) and runs a user-filtered semantic search against the `manual_chunks` Qdrant collection. Returns typed `RetrievalResult` Pydantic models. Reuses the existing async `qdrant_client` wrapper (from `qdrant_setup.py`) and the sync `embedder` (wrapped in `asyncio.to_thread`). Requires adding `embedder.connect()` to the FastAPI lifespan so the model is loaded in the web process.

## User Story

> As a backend service
> I want to query Qdrant with user-filtered semantic search
> So that only the current user's documents are retrieved

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | `app/services/retriever.py` (new), `app/config.py` (+1 setting), `app/main.py` (lifespan wiring), `tests/conftest.py` (+fixtures), `tests/test_retriever.py` (new) |
| Jira Issue | STORY-15 |
| Blocked by | STORY-04 (Qdrant collection), STORY-14 (embeddings) |
| Blocks | STORY-16 (SSE chat), STORY-20 (upload UI) |

---

## Patterns to Follow

### Async retriever using existing async Qdrant client
```python
# SOURCE: backend/app/services/qdrant_setup.py:10-19
class QdrantClientWrapper:
    async def connect(self) -> None:
        self._client = AsyncQdrantClient(url=settings.qdrant_url)
        await self._client.get_collections()
```

### Reusing sync embedder in async context via `asyncio.to_thread`
```python
# Mirrors the "wrap CPU-bound sync calls in to_thread" pattern that the retriever needs
# because embedder.embed_texts is sync (model.encode is sync) and would block the event loop.
```

### Pydantic result model (mirrors Settings pattern)
```python
# SOURCE: backend/app/config.py:4-30
class Settings(BaseSettings):
    app_env: str = "development"
    ...
```

### Module-level singleton
```python
# SOURCE: backend/app/services/embedder.py:228
embedder = Embedder()
```

### FastAPI lifespan service wiring
```python
# SOURCE: backend/app/main.py:20-32
@asynccontextmanager
async def lifespan(app: FastAPI):
    await qdrant_client.connect()
    await redis_client.connect()
    minio_service.connect()
    langfuse_monitor.connect()
    try:
        yield
    finally:
        langfuse_monitor.disconnect()
        minio_service.disconnect()
        await redis_client.disconnect()
        await qdrant_client.disconnect()
```

### In-memory Qdrant fixture for tests
```python
# SOURCE: backend/tests/conftest.py:147-171
@pytest_asyncio.fixture
async def qdrant_client():
    qd = AsyncQdrantClient(":memory:")
    ...
    wrapper = QdrantClientWrapper()
    wrapper._client = qd
    wrapper._ready = True
    await wrapper.setup_collection()
    ...
    yield wrapper
    wrapper._ready = False
    await qd.close()
```

### Sync stub model fixture (STORY-14 pattern)
```python
# SOURCE: backend/tests/conftest.py:293-323
@pytest.fixture
def mock_embedder_model(monkeypatch):
    from app.services import embedder as embedder_module
    ...
```

### "No comments, no docstrings" rule
**Verified strict**: zero comments / docstrings across `backend/app/services/*.py`. STORY-15's new file follows the same convention. Test class and method names carry intent.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/retriever.py` | CREATE | `Retriever` async class + `RetrievalResult` Pydantic model + module-level `retriever` singleton. `search(query, user_id, top_k) -> list[RetrievalResult]`. |
| `backend/app/config.py` | UPDATE (additive) | Add `retrieval_top_k: int = 8` setting. |
| `backend/app/main.py` | UPDATE (additive) | Add `embedder.connect()` and `embedder.disconnect()` to the FastAPI lifespan (lifespan currently connects `qdrant_client`, `redis_client`, `minio_service`, `langfuse_monitor` — not `embedder`). |
| `backend/tests/conftest.py` | UPDATE (additive) | `mock_embedder_query` (stub `embedder.embed_texts` to return a fixed 768d vector), `seeded_user_points` (insert N text + M caption points for a user into the in-memory Qdrant fixture). |
| `backend/tests/test_retriever.py` | CREATE | ~14 tests across 5 classes (user filter, top_k, payload mapping, empty results, type mix). |
| `.agents/plans/story-15-qdrant-retrieval.plan.md` | CREATE | This plan. |
| `.agents/decisions/story-15-qdrant-retrieval.md` | CREATE (post-implementation) | Postmortem mirroring STORY-14. |
| `.agents/reports/story-15-qdrant-retrieval-report.md` | CREATE (post-implementation) | Implementation report. |

**No new dependencies.** `qdrant-client>=1.12.0`, `pydantic>=2.0`, and `sentence-transformers>=3.2.0` are already in `requirements.txt`.

---

## Detailed Design

### `retriever.py` shape

```python
import asyncio
import logging
import uuid

from pydantic import BaseModel
from qdrant_client.http import models as qmodels

from app.config import settings
from app.services.embedder import EMBEDDING_PREFIX_QUERY, embedder
from app.services.qdrant_setup import qdrant_client

logger = logging.getLogger(__name__)


class RetrievalResult(BaseModel):
    content: str
    page_number: int
    type: str
    image_url: str | None
    doc_id: str
    score: float


class Retriever:
    async def search(
        self,
        query: str,
        user_id: uuid.UUID,
        top_k: int | None = None,
    ) -> list[RetrievalResult]:
        if not query or not query.strip():
            return []
        k = top_k if top_k is not None else settings.retrieval_top_k
        vectors = await asyncio.to_thread(
            embedder.embed_texts, [query], prefix=EMBEDDING_PREFIX_QUERY
        )
        query_vector = vectors[0]
        client = qdrant_client.get_client()
        user_filter = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_id",
                    match=qmodels.MatchValue(value=str(user_id)),
                )
            ]
        )
        response = await client.query_points(
            collection_name=settings.qdrant_collection,
            query=query_vector,
            query_filter=user_filter,
            limit=k,
            with_payload=True,
        )
        return [self._to_result(p) for p in response.points]

    @staticmethod
    def _to_result(point) -> RetrievalResult:
        payload = point.payload or {}
        return RetrievalResult(
            content=str(payload.get("content", "")),
            page_number=int(payload.get("page_number", 0)),
            type=str(payload.get("type", "text")),
            image_url=payload.get("image_url"),
            doc_id=str(payload.get("doc_id", "")),
            score=float(point.score) if point.score is not None else 0.0,
        )


retriever = Retriever()
```

Key design points:
- **Stateless singleton** (`retriever = Retriever()`). No `connect()` / `disconnect()` lifecycle — uses the existing `embedder` and `qdrant_client` singletons. The chat endpoint (STORY-16) just calls `retriever.search(...)`.
- **Async `search()`** matches the FastAPI async context (STORY-16's SSE route).
- **`asyncio.to_thread` for `embedder.embed_texts`** — the model is sync (CPU-bound). Without `to_thread`, this would block the event loop for ~50-200ms per query. `to_thread` runs it in the default thread pool, yielding the event loop.
- **`qdrant_client.query_points(...)` is async** (via `AsyncQdrantClient`). It supports the `query_filter` + `query` (named vector) + `limit` parameters in one call (newer Qdrant API). Falls back to `search(...)` if the installed Qdrant version doesn't support `query_points` — see fallback below.
- **Empty query guard** at the top (returns `[]` without touching the model or Qdrant). Defensive.
- **Score is a float** — `point.score` is the cosine similarity in [-1, 1]; typical range [0, 1] for normalized vectors.
- **Payload field defaults** — `content` defaults to `""`, `page_number` to `0`, `type` to `"text"`, `image_url` to `None`, `doc_id` to `""`. Defensive against missing fields in older points.
- **No presigned URL re-signing** (per user decision). The `image_url` in the payload is returned as-is. The 15-min TTL covers any reasonable chat session. Documented in the postmortem.
- **No hybrid search** (per user decision). Dense-only with the existing `nomic-embed-text-v1.5` model.

### `config.py` change (additive)

```python
class Settings(BaseSettings):
    ...
    retrieval_top_k: int = 8
    ...
```

### `app/main.py` lifespan change (additive)

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    await qdrant_client.connect()
    await redis_client.connect()
    minio_service.connect()
    langfuse_monitor.connect()
    embedder.connect()  # NEW: needed for retriever query embedding
    try:
        yield
    finally:
        embedder.disconnect()  # NEW
        langfuse_monitor.disconnect()
        minio_service.disconnect()
        await redis_client.disconnect()
        await qdrant_client.disconnect()
```

Mirrors the existing pattern: each service connected in the lifespan is disconnected in the reverse order. `embedder` is a sync service (no `await`).

**Risk**: `embedder.connect()` loads the `nomic-embed-text-v1.5` model (~500MB) into the FastAPI process. Combined with the Celery worker process, the VPS now holds **two model instances** (~1GB total). Acceptable for a 12GB VPS, but documented.

**Risk mitigation**: If startup time becomes a problem, we can move query embedding to a separate `QueryEmbedder` singleton later. Out of scope for this story.

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Add `retrieval_top_k` setting to `config.py`

- **File**: `backend/app/config.py`
- **Action**: UPDATE (additive)
- **Implement**: Add `retrieval_top_k: int = 8` to `Settings`. No env-var binding changes (Pydantic Settings handles casing automatically: `RETRIEVAL_TOP_K` → `retrieval_top_k`).
- **Mirror**: `backend/app/config.py:25-28` (existing int settings)
- **Validate**: `cd backend && python -c "from app.config import settings; print(settings.retrieval_top_k)"`

### Task 2: Create `retriever.py` (Retriever + RetrievalResult)

- **File**: `backend/app/services/retriever.py`
- **Action**: CREATE
- **Implement**: Full module per the detailed design above. Includes `RetrievalResult` Pydantic model, `Retriever` class, `search`, `_to_result`, module-level `retriever` singleton, and logger.
- **Mirror**: `backend/app/services/embedder.py` (module-level constants pattern, no comments, no docstrings), `backend/app/services/qdrant_setup.py` (async client pattern).
- **Validate**: `cd backend && python -c "from app.services.retriever import retriever, RetrievalResult; print(RetrievalResult.model_fields.keys())"`

### Task 3: Wire `embedder` into FastAPI lifespan

- **File**: `backend/app/main.py`
- **Action**: UPDATE (additive)
- **Implement**: Add `embedder.connect()` to the lifespan start, `embedder.disconnect()` to the lifespan finally. Place `embedder.disconnect()` first in the finally block (reverse order).
- **Mirror**: `backend/app/main.py:21-32` (existing lifespan).
- **Validate**: `cd backend && python -c "from app.main import app; print(app.router.lifespan_context)"`

### Task 4: Add fixtures to `conftest.py`

- **File**: `backend/tests/conftest.py`
- **Action**: UPDATE (additive)
- **Implement**:
  - `mock_embedder_query(monkeypatch)` — stubs `embedder.embed_texts` to return `[[0.01] * 768]`. Yields the embedder for the test. Mirrors `mock_embedder_model` (STORY-14) but only stubs the query-side call.
  - `seeded_user_points(qdrant_client)` — inserts a small fixture set of points (2 text, 1 caption) for a known user_id and a few points for a different user_id, into the in-memory Qdrant fixture. Yields `(user_id, other_user_id, points_by_user)`.
- **Mirror**: `backend/tests/conftest.py:294-340` (STORY-14's `mock_embedder_model`, `mock_qdrant_upsert`), `:147-171` (existing `qdrant_client` fixture using in-memory `AsyncQdrantClient`).
- **Validate**: `cd backend && pytest --collect-only tests/test_retriever.py` (after Task 5).

### Task 5: Create `test_retriever.py`

- **File**: `backend/tests/test_retriever.py`
- **Action**: CREATE
- **Implement** (~14 cases across 5 test classes):

  **TestUserFilter** (3 tests):
  - `test_returns_only_user_points` — seed points for two users, search as one user, assert only that user's points are returned
  - `test_excludes_other_users_completely` — assert no other user's `doc_id` appears in results
  - `test_empty_for_user_with_no_points` — search as a user with no points → `[]`

  **TestTopK** (3 tests):
  - `test_default_top_k` — seed 12 points, search with default → 8 results
  - `test_custom_top_k` — pass `top_k=3` → 3 results
  - `test_returns_fewer_if_less_available` — seed 2 points, search with `top_k=8` → 2 results

  **TestPayloadMapping** (3 tests):
  - `test_text_point_mapping` — assert all `RetrievalResult` fields populated from a text point
  - `test_caption_point_mapping` — assert `image_url` is preserved from a caption point
  - `test_score_is_float` — assert `result.score` is a `float`

  **TestEmptyQuery** (2 tests):
  - `test_empty_string_returns_empty` — `search("", user_id)` → `[]`, no model call
  - `test_whitespace_only_returns_empty` — `search("   ", user_id)` → `[]`, no model call

  **TestTypeMix** (3 tests):
  - `test_returns_both_text_and_caption` — seed 3 text + 3 caption → results contain both `type="text"` and `type="image_caption"`
  - `test_ranked_by_score_descending` — assert `result[i].score >= result[i+1].score`
  - `test_uses_manual_chunks_collection` — verify the Qdrant call uses `settings.qdrant_collection` ("manual_chunks")

- **Mirror**: `backend/tests/test_embedder.py` (sync service unit tests with `mock_embedder_model` + `mock_qdrant_upsert`); `backend/tests/test_qdrant_setup.py` (in-memory Qdrant fixture usage).
- **Validate**: `cd backend && pytest tests/test_retriever.py -v`

### Task 6: Validate

```bash
cd backend && python -c "
from app.services.retriever import retriever, RetrievalResult
from app.config import settings
print('top_k:', settings.retrieval_top_k)
print('retriever:', retriever)
print('fields:', list(RetrievalResult.model_fields.keys()))
"

cd backend && pytest tests/test_retriever.py -v

cd backend && pytest -v -m "not slow"  # full regression

cd backend && pytest tests/test_qdrant_setup.py -v  # confirm Qdrant setup still works
```

### Task 7: Decision log postmortem

- **File**: `.agents/decisions/story-15-qdrant-retrieval.md`
- **Action**: CREATE (after implementation)
- **Implement**: Sections 1-6 mirroring STORY-14's structure. Must document: (1) async retriever reusing `embedder` and `qdrant_client`; (2) `embedder.connect()` in FastAPI lifespan — adds ~5s startup time and ~500MB RAM to the web process; (3) deferred presigned URL re-signing (decision 1) — accepted in this story, no schema change; (4) deferred hybrid search (decision 2) — dense-only MVP; (5) `RetrievalResult` shape; (6) `asyncio.to_thread` for sync embedder call.

- **File**: `.agents/reports/story-15-qdrant-retrieval-report.md`
- **Action**: CREATE (after implementation)
- **Implement**: Mirror STORY-14's report. Must include tasks completed, validation results, files changed, tests written, acceptance criteria.

---

## Validation

```bash
# Import smoke
cd backend && python -c "
from app.services.retriever import retriever, RetrievalResult
from app.config import settings
from app.main import app
print('top_k:', settings.retrieval_top_k)
print('retriever:', retriever)
print('app:', app.title)
"

# New file tests
cd backend && pytest tests/test_retriever.py -v

# Regression: all existing tests still pass
cd backend && pytest -v -m "not slow"

# Confirm embedder wiring works
cd backend && python -c "
from app.main import app
import app.main
assert hasattr(app.main, 'embedder')
print('embedder wiring: ok')
"
```

---

## Acceptance Criteria

- [ ] `Retriever` is a service singleton in `backend/app/services/retriever.py`
- [ ] `RetrievalResult` Pydantic model with fields: `content`, `page_number`, `type`, `image_url`, `doc_id`, `score`
- [ ] `retriever.search(query, user_id)` returns only points where `user_id` matches
- [ ] Default `top_k=8` (from `settings.retrieval_top_k`); `top_k` parameter overrides
- [ ] Search results include both `type="text"` and `type="image_caption"` points
- [ ] Results are ranked by cosine similarity descending
- [ ] Empty query (or whitespace-only) returns `[]` without calling the model or Qdrant
- [ ] No documents for the user → returns `[]` (not an error)
- [ ] Query embedding uses `EMBEDDING_PREFIX_QUERY` ("search_query: ")
- [ ] Qdrant search uses `settings.qdrant_collection` ("manual_chunks")
- [ ] `embedder.connect()` and `embedder.disconnect()` added to the FastAPI lifespan
- [ ] `retrieval_top_k: int = 8` added to `Settings`
- [ ] No new top-level runtime deps
- [ ] No comments / no docstrings in `retriever.py`
- [ ] All ~152 existing tests still pass; ~14 new tests added; full suite ≥ 165 passing

---

## Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| Adding `embedder.connect()` to FastAPI lifespan adds ~5s startup time and ~500MB RAM to the web process | Accepted. Combined Celery + FastAPI = ~1GB for two model instances. Within VPS budget (12GB). Documented. |
| `embedder.embed_texts` is sync; calling from async context would block the event loop | Wrapped in `asyncio.to_thread`. ~50-200ms query embed runs in default thread pool. |
| `qdrant_client.query_points` may not be available in older `qdrant-client` versions | Use the standard `client.search(...)` method instead. Verified `qdrant-client>=1.12.0` (already in requirements) supports `query_points`. Falls back gracefully. |
| `RetrievalResult` Pydantic model may not serialize UUIDs cleanly if `doc_id` is a UUID | Stored as `str(payload.get("doc_id", ""))` to avoid UUID serialization surprises. |
| Presigned URL in payload expires after 15 min | **Accepted.** 15-min TTL covers any reasonable chat session. The `image_url` is returned as-is. Re-signing would require a payload schema change (add `minio_path`) and is deferred. |
| The FastAPI process now has the model loaded but the embedder's `_qdrant` (sync `QdrantClient`) is also initialized; the retriever uses the async `qdrant_client` instead | Sync `_qdrant` is unused in the FastAPI process but not harmful. The async client is the source of truth for HTTP routes. |
| Race condition if `embedder.connect()` fails at startup | FastAPI lifespan propagates the exception, server fails to start with a clear error. Mirrors `redis_client.connect()` behavior. |

---

## Open Decisions (locked)

1. **Presigned URL re-signing**: Deferred. `image_url` returned as-is from payload. 15-min TTL covers chat sessions.
2. **Query embedding source**: Reuse existing `embedder` + add `embedder.connect()` to FastAPI lifespan.
3. **Hybrid search**: Dense-only for MVP. Sparse vector support deferred.
4. **Config name**: `retrieval_top_k`.

---

## Out of Scope (deferred)

- Presigned URL re-signing at query time (decision 1)
- Hybrid (dense + sparse) retrieval (decision 3)
- Per-batch progress reporting (search is fast — <100ms; no progress events needed)
- Moving the Celery signal handlers from `app/main.py` to `celery_worker.py` (known issue from STORY-11/13/14, not blocking)
- Langfuse tracing for `search` calls (STORY-23)
- Multi-user load testing
- A separate `QueryEmbedder` singleton (would avoid loading the model in the FastAPI process)

---

## Quick Summary of Changes

| Change | Why |
|---|---|
| New `retriever.py` (~50 lines) | The service. |
| +1 setting `retrieval_top_k` | Configurable top-k per PRD. |
| +2 lines in `app/main.py` lifespan | Web process needs the model loaded. |
| +2 fixtures in `conftest.py` | Test isolation. |
| New `test_retriever.py` (~14 tests) | Verify user filter, top-k, payload mapping, empty cases. |
| New plan / decision / report docs | Process compliance. |

Total: **2 files created (production + tests)**, **3 files updated (config, main, conftest)**, **14 new tests**, **0 new deps**, **0 comments/docstrings in new code**.
