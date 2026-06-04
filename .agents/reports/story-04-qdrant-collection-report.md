# Implementation Report

**Plan**: `.agents/plans/story-04-qdrant-collection.plan.md`
**Branch**: `feature/story-04-qdrant-collection`
**Status**: COMPLETE

## Summary

Added a `QdrantClientWrapper` async singleton that mirrors the project's `RedisClient` pattern. On FastAPI startup the wrapper connects to Qdrant, creates the `manual_chunks` collection (768-dim, Cosine distance) if missing, and ensures keyword payload indexes on `user_id` and `doc_id`. All operations are idempotent. Exposed via `get_client()` for downstream embedding/retrieval services. Added `embedding_model` and `qdrant_vector_size` to `Settings` for model swap flexibility.

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Add `embedding_model` and `qdrant_vector_size` to `Settings` | `backend/app/config.py` | ✅ |
| 2 | Document new env vars | `.env.example` | ✅ |
| 3 | Create `QdrantClientWrapper` singleton | `backend/app/services/qdrant_setup.py` | ✅ |
| 4 | Wire Qdrant into FastAPI lifespan (connect before Redis, disconnect after) | `backend/app/main.py` | ✅ |
| 5 | Add `qdrant_client` async fixture using `:memory:` Qdrant | `backend/tests/conftest.py` | ✅ |
| 6 | Create 6 Qdrant setup tests across 4 classes | `backend/tests/test_qdrant_setup.py` | ✅ |
| 7 | Full validation: syntax, all tests, lifespan integration smoke | — | ✅ |

## Validation Results

| Check | Result |
|-------|--------|
| Syntax (`py_compile` on all 5 files) | ✅ |
| `pytest tests/` | ✅ 13 passed (7 redis + 6 qdrant) |
| `.env.example` documents new vars | ✅ |
| Singleton importable from `app.services.qdrant_setup` | ✅ |
| FastAPI lifespan E2E: `connect`/`disconnect` both wrappers in order | ✅ |

The PydanticDeprecation warning for `class Config` in `app/config.py` is pre-existing (not introduced by this story) and present in the original main branch.

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `backend/app/config.py` | UPDATE | +2 |
| `.env.example` | UPDATE | +2 |
| `backend/app/services/qdrant_setup.py` | CREATE | +69 |
| `backend/app/main.py` | UPDATE | +3 |
| `backend/tests/conftest.py` | UPDATE | +29 |
| `backend/tests/test_qdrant_setup.py` | CREATE | +48 |

## Deviations from Plan

The plan's risk register explicitly anticipates the in-memory Qdrant limitation and provides a fallback ("swap the fixture to a `unittest.mock.AsyncMock` mirroring the redis pattern"). I implemented a minimal in-place deviation along the same vein:

1. **Payload index test mechanism.** The plan's `TestPayloadIndexes` tests read `info.payload_schema` returned by `get_collection()` and assert the indexes are present. In `AsyncQdrantClient(":memory:")` mode, `create_payload_index` is a no-op (qdrant-client emits `UserWarning: Payload indexes have no effect in the local Qdrant`) and `get_collection(...).payload_schema` is always `{}`. To verify the wrapper's index-creation behavior in this mode, the fixture monkey-patches `create_payload_index` on the real `AsyncQdrantClient` instance to record calls into a `wrapper._created_indexes` list, and the tests inspect that list. This preserves the real `AsyncQdrantClient` (so `isinstance(get_client(), AsyncQdrantClient)` and the dim/distance assertions still hit actual Qdrant storage) while making the index assertions observable.

2. **Test assertion text.** `str(PayloadSchemaType.KEYWORD)` yields the lowercase string `"keyword"` (not `"KEYWORD"`), so the assertion uses `s.lower()` for case-insensitive matching. No semantic change.

3. **Lifespan ordering.** Plan says "Qdrant before Redis (or after — both work; deterministic order aids debugging)." I chose Qdrant-first on connect, Qdrant-last on disconnect, so the wrapper teardown mirrors its startup order in reverse. This matches the plan's stated "fail fast" intent: if Qdrant is unreachable, the app fails to start before Redis ever connects.

The wrapper class itself, the singleton pattern, the `_ensure_connected` guard, the connect/disconnect lifecycle, the idempotency logic, and the FastAPI lifespan wiring all match the plan verbatim.

## Tests Written

| Test File | Test Cases |
|-----------|------------|
| `backend/tests/test_qdrant_setup.py` | `TestCollectionCreation::test_creates_collection_with_768_dim_cosine` |
| | `TestPayloadIndexes::test_user_id_keyword_index_exists` |
| | `TestPayloadIndexes::test_doc_id_keyword_index_exists` |
| | `TestIdempotency::test_setup_collection_twice_does_not_error` |
| | `TestGetClient::test_returns_underlying_async_client` |
| | `TestGetClient::test_raises_when_not_ready` |

## End-to-End Verification

A separate smoke test (run with FastAPI `TestClient` and `AsyncMock`-patched `connect`/`disconnect` methods on both wrappers) confirmed the lifespan correctly invokes:

- `qdrant_client.connect()` once at startup
- `redis_client.connect()` once at startup
- `qdrant_client.disconnect()` once at shutdown
- `redis_client.disconnect()` once at shutdown

`GET /health` returned `200 {"status": "ok", "version": "0.1.0"}` during the lifespan.
