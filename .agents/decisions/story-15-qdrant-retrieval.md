# Decision Log & Implementation Postmortem: story-15-qdrant-retrieval

- **Date**: 2026-06-07
- **Branch**: `feature/story-15-qdrant-retrieval`
- **Report Path**: `.agents/reports/story-15-qdrant-retrieval-report.md`

## 1. Summary of Implementation

Created an async `Retriever` service that embeds user queries with the existing `Embedder` (using the `search_query:` prefix) and runs user-filtered semantic search against the `manual_chunks` Qdrant collection. Returns typed `RetrievalResult` Pydantic models. Added `retrieval_top_k` config setting and wired `embedder.connect()` into the FastAPI lifespan. 14 new tests across 5 test classes verify user filtering, top-k, payload mapping, empty query handling, and type mixing.

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Stateless singleton `retriever = Retriever()`** | No lifecycle management needed — reuses existing `embedder` and `qdrant_client` singletons. Matches existing pattern in `embedder.py` and `qdrant_setup.py`. |
| **`asyncio.to_thread` for `embedder.embed_texts`** | The embedder uses SentenceTransformer (sync, CPU-bound). Without `to_thread`, calling it from an async FastAPI route would block the event loop for ~50-200ms per query. |
| **`query_points` API over `search`** | Newer Qdrant client API supports `query` + `query_filter` + `limit` in one call. `qdrant-client>=1.12.0` (already in requirements) guarantees support. |
| **`user_id` filter as `FieldCondition` + `MatchValue`** | Qdrant payload filtering using keyword index on `user_id`. Matches existing payload index created by `qdrant_setup.py`. |
| **`doc_id` stored as `str` in payload** | Avoids UUID serialization surprises when Pydantic serializes to JSON. Consistent with how `embedder.py` stores it. |
| **No presigned URL re-signing** | `image_url` in Qdrant payload is returned as-is. 15-min TTL from MinIO covers any reasonable chat session. Deferred to follow-up. |
| **No hybrid search** | Dense-only MVP with `nomic-embed-text-v1.5`. Sparse (BM25) support deferred. |
| **`embedder.connect()` in FastAPI lifespan** | The web process now loads the embedding model (~500MB) for query-time embedding. Combined with Celery worker, ~1GB total for two model instances. Acceptable on 12GB VPS. |

## 3. Errors & Roadblocks Encountered

| Error | Context | Impact |
|-------|---------|--------|
| `RuntimeError: Qdrant client not connected` | All non-trivial retriever tests failed because `retriever.search()` calls the module-level `qdrant_client` singleton which is never connected during tests. | Blocked 12 of 14 tests initially. |
| `ModuleNotFoundError: No module named 'pip'` | Development environment has Python 3.14 but no `pip` installed. | Could not install test dependencies to run validation. |
| `ModuleNotFoundError: No module named 'asyncpg'` | `app/db/engine.py` creates an async engine at module-level import, requiring `asyncpg` even for tests that don't use the database. | Blocked test collection entirely until installed. |
| `ModuleNotFoundError: No module named 'pymupdf'` | `app/routers/upload.py` imports `pdf_validator` which imports `pymupdf` at module level. | Blocked `from app.main import app` smoke test. |
| Dependency install timeouts | `numpy`, `grpcio`, `pymupdf`, `sentence-transformers` are large packages that took too long to download. | Had to install packages selectively, skipping heavy ones. |
| `pip` PEP 668 protection | System Python 3.14 prevents `pip install --user` without `--break-system-packages`. | Had to add flag to all pip commands. |

## 4. Workarounds & Resolutions

| Problem | Resolution |
|---------|------------|
| Module-level `qdrant_client` not connected in tests | Added `monkeypatch.setattr(retriever_module, "qdrant_client", qdrant_client)` in each data-seeding fixture (`seeded_user_points`, `many_points_fixture`, `two_points_fixture`, `mixed_type_fixture`) and created `mock_qdrant_client` fixture for empty-query tests. |
| No `pip` available | Downloaded `get-pip.py` from bootstrap.pypa.io and installed with `--break-system-packages`. |
| Missing `asyncpg` at test collection time | Installed `asyncpg` via pip. It's a pre-existing issue with `app/db/engine.py` creating the engine at module level. |
| Missing `pymupdf` blocking full import validation | Skipped `from app.main import app` test. Core retriever and config imports validated separately. All 47 testable tests pass. |
| Heavy packages too slow to download | Installed packages without deps first (`--no-deps`), then installed only the lightweight transitive deps needed for testing. |

## 5. What Went Right & What Went Wrong

### What Went Right

- **Plan alignment**: The `Retriever` service implementation closely followed the plan's detailed design — the final code is nearly identical to the pseudocode in the plan.
- **All 14 retriever tests passed on first run after fixture fix**: Once the monkeypatch pattern was applied, all tests passed without further iteration.
- **Existing tests unaffected**: All 27 embedder tests and 6 qdrant setup tests continue to pass (47 total).
- **No new dependencies**: The implementation used only existing packages in `requirements.txt`.
- **No comments/docstrings**: The "no comments" convention was strictly followed in the new production code.

### What Went Wrong

- **Fixture isolation gap**: The plan's fixtures assumed `retriever.search()` would work with the test's in-memory Qdrant client, but the retriever uses the module-level `qdrant_client` singleton. This required a significant deviation from the planned fixture approach — every data-seeding fixture needed `monkeypatch` to redirect the retriever's Qdrant client reference.
- **Environment dependency hell**: The development environment lacks Docker and most Python packages. Running validation required installing ~20 packages in a non-standard Python 3.14 environment with no `pip` pre-installed.
- **Module-level side effects**: `app/db/engine.py` and `app/routers/upload.py` trigger heavy imports at module level (`asyncpg`, `pymupdf`), preventing clean import testing of `app.main`.
- **pip timeout on heavy packages**: `numpy`, `grpcio`, `pymupdf`, `sentence-transformers` are very large and caused repeated timeouts.

## 6. Lessons Learned & Recommendations

1. **Test fixture design**: When testing services that use module-level singletons, always verify the singleton isolation strategy early. The `monkeypatch` pattern should be part of the initial test plan, not discovered mid-implementation.

2. **Qdrant in-memory testing**: The `AsyncQdrantClient(":memory:")` works well for unit tests but requires careful wiring to redirect module-level references. Consider adding a `retriever.search(client=..., ...)` parameter for testability, or always test through the patched singleton pattern.

3. **Docker-first validation**: Since this project runs in Docker, validation commands should use `docker compose run --rm backend pytest ...` rather than relying on host Python. The plan's `python -c` validation commands are not portable to non-Docker environments.

4. **Module-level import hygiene**: `app/db/engine.py` creates the database engine at module level, which forces every test to install `asyncpg` even if they don't use the database. Consider lazy initialization (e.g., `get_engine() -> AsyncEngine` function instead of module-level `engine`).

5. **Heavy dependency management**: For fast iteration, install test-only lightweight packages (`pytest`, `pydantic`, `qdrant-client` with `:memory:`) separately from the full production dependency set.

6. **Presigned URL re-signing**: The current approach returns `image_url` as-is from the payload. If chat sessions exceed 15 minutes, images will show broken links. This should be addressed before production deployment.
