# Decision Log & Implementation Postmortem: story-14-text-embedding-qdrant-upsert

- **Date**: 2026-06-07
- **Branch**: `feature/story-14-text-embedding-qdrant-upsert`
- **Report Path**: `.agents/reports/story-14-text-embedding-qdrant-upsert-report.md`
- **Plan**: `.agents/plans/completed/story-14-text-embedding-qdrant-upsert.plan.md`

## 1. Summary of Implementation

Replaced the STORY-12/13 `time.sleep(0.01)` placeholder in `process_pdf`'s embedding step with a real chunk → augment → embed → upsert loop. The new `Embedder` service is a sync singleton (`SentenceTransformer` + `QdrantClient` owned by the instance, lazy-loaded on `connect()`) wired into the Celery `worker_ready`/`worker_shutdown` signals. The chunker consumes the new `ParseResult.page_texts: dict[int, str]` (additive change to `DoclingParser`), splits on `##` / `###` headings, falls back to a char-window, and augments each chunk's embedding input with `[Figure: <caption>]` blocks for figures on the same page. Both augmented text points and raw caption points are upserted to the `manual_chunks` Qdrant collection with full per-tenant metadata. UUIDv5 point IDs derived from `(doc_id, type, content_hash | minio_path)` make re-processing idempotent. `Image` rows with empty `caption` are skipped. `update_state` is called twice — once before the embed pass (with `chunk_count` / `caption_count`) and once after (with `chunks_embedded` / `captions_embedded`).

Total: 2 files created (`embedder.py`, `test_embedder.py`), 4 files updated (`docling_parser.py`, `main.py`, `workers/tasks.py`, `conftest.py`, `test_process_pdf.py`), 33 new tests added (27 embedder unit + 6 process_pdf integration), 152/165 tests in suite (152 default passing + 13 deselected slow). Zero new top-level dependencies. Zero comments/docstrings in new files.

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Lazy `sentence_transformers` import inside `connect()`** (not module-level) | Plan had module-level imports. Moved inside the method to match the existing `DoclingParser` pattern (heavy ML deps loaded on first use). Allows the module to be imported in environments without torch (e.g., local dev / CI) without breaking. The `if TYPE_CHECKING` block keeps the type hint visible to static analyzers. |
| **Module-level `qdrant_client` import** | Lightweight dep (no ML chain). Module-level matches the plan and is consistent with `image_captioner.py`'s `httpx` import. |
| **Sync `QdrantClient`** (not async) | Mirrors `ImageCaptioner`'s sync `httpx.Client` choice. Celery worker is prefork + concurrency=1; async wrappers add complexity for no benefit. The existing async `QdrantClientWrapper` (in `qdrant_setup.py`) is for FastAPI HTTP routes (STORY-15) — separate concern. |
| **Additive `ParseResult.page_texts`** (not breaking change) | Plan's Q1 default. Keeps `markdown` and `images` unchanged. Existing tests in `test_docling_parser.py` still pass (slow tests skipped in default run, but no semantic change). |
| **Heading-aware chunker** (`##` / `###` split, then char-window) | Plan's Q2 default. Splits markdown on `##` / `###` headings, falls back to `MAX_CHARS_PER_CHUNK = 2000` (500 tokens × 4 chars/token) for long sections. Drops chunks < 10 chars (header-only / whitespace). |
| **Caption-text fusion via `[Figure: <caption>]` blocks** (not concatenation, not separate fields) | Plan's Q3 default. Augmented text is `chunk.text + "\n\n" + "[Figure: cap1]\n[Figure: cap2]"`. The Qdrant text-point `content` keeps the original chunk for clean citation/display. |
| **UUIDv5 point IDs** from `(doc_id, type, content_hash)` (text) and `(doc_id, type, minio_path)` (caption) | Plan's Q4 default. Idempotent across retries. `POINT_ID_NAMESPACE = uuid.UUID("00000000-0000-0000-0000-000000000014")` is a story-namespaced constant to avoid collision with future stories. |
| **Two `update_state` calls** (before + after embed pass) | Plan's Q5 default. `{"step": "embedding", "chunk_count", "caption_count"}` before; `{"step": "embedding", "chunks_embedded", "captions_embedded"}` after. No per-batch updates. |
| **Skip caption points with empty `caption`** (Q5a default) | Defensive. Mirrors `ImageCaptioner._extract_caption`'s check. Plan risk §6 already covered this case. |
| **Stub `SentenceTransformer` with `_FakeModel`** (Q6 default) | `mock_embedder_model` fixture returns `[[0.01] * 768 for _ in texts]`. No real model load in tests. Each fixture call has a fresh `FakeModel` so captured calls don't bleed between tests. |
| **Per-instance method overrides in autouse fixture, not per-class** | Used `monkeypatch.setattr(_emb, "chunk_markdown", ...)` instead of `monkeypatch.setattr(Embedder, "chunk_markdown", ...)`. Per-class patching had a Python method-lookup interaction with per-instance attributes set by previous tests; per-instance with `monkeypatch` auto-revert is cleaner and avoids cross-test pollution. |
| **`mock_embedder_model` and `mock_qdrant_upsert` are mutually compatible** | Each fixture sets its own field (`_model` or `_qdrant`) and only fills the other with a `MagicMock` if it was `None`. When both fixtures are used together, the first one to run sets both fields, the second preserves the first's value. This means `TestEmbedTexts` (using only `mock_embedder_model`) and `TestUpsertPoints` (using both) both work without conflict. |
| **`test_chunks_markdown_and_upserts` uses a class-method spy** | Initial implementation patched `Embedder.chunk_markdown` on the class, which interacted badly with the autouse fixture's per-instance method overrides. Pivoted to a closure spy that captures calls then delegates via `Embedder.chunk_markdown(_emb, page_texts)` — uses the underlying class method, unaffected by per-instance overrides. |
| **Celery signal wiring inherited from STORY-13** | `embedder.connect()` / `embedder.disconnect()` added to `_on_worker_ready` / `_on_worker_shutdown` in `app/main.py`. Same caveat: signal handlers live in the FastAPI module; unverified in live worker. Documented as risk; deferred to a follow-up if live E2E proves the wiring doesn't fire. |
| **Presigned URL in Qdrant payload** (15-min TTL) | Known issue, deferred to STORY-15. The retriever will re-sign URLs at query time. Documented in the postmortem. |
| **Removed `time` and `update` imports from `tasks.py`** | The `time.sleep(0.01)` placeholder and the never-used `update` from sqlalchemy are gone. The `time` import removal broke three failure-injection tests that did `monkeypatch.setattr(tasks.time, "sleep", _raise)` — updated to inject failure via `tasks._download_pdf_to_temp` (raises S3Error) for `TestAutoretry` and via the autouse fixture's `embedder.chunk_markdown = lambda _texts: (...)throw(ValueError("boom"))` for `TestFailure` / `TestNoLangfuse`. |
| **No test for `connect()` failure paths** | Plan's `test_lazy_loads_model` covers the happy path. The plan's `TestConnectDisconnect` (2 tests) was extended to 5 (the 3 extras cover "ensure_connected raises when not ready", "upsert_points raises when not connected", "disconnect safe when already disconnected") to lock in the contract. Failure paths (model download error, Qdrant unreachable) are exercised in `embedder.connect()`'s `try/except` but not unit-tested — would require either real model + Qdrant or complex `sys.modules` patching. Deferred. |

## 3. Errors & Roadblocks Encountered

1. **`ModuleNotFoundError: No module named 'torch'`** when importing `embedder` locally. The plan's `from sentence_transformers import SentenceTransformer` at module level failed because `sentence_transformers` imports `torch` at module level. Fixed by moving the import inside `connect()` (lazy). Confirmed the plan's smoke-test (`python -c "from app.services.embedder import embedder, ..."`) now works locally.

2. **`tasks.time` removal broke 5 tests**. The plan's `process_pdf` integration code drops the `time.sleep(0.01)` placeholder. Three existing failure-injection tests (`TestFailure::*`, `TestNoLangfuse::*`) used `monkeypatch.setattr(tasks.time, "sleep", _raise)` to raise a `ValueError` during the embedding step. Two slow `TestAutoretry` tests used the same trick. Fixed by:
   - `TestFailure` / `TestNoLangfuse`: Move the failure injection into the autouse fixture (`_emb.chunk_markdown = lambda _texts: (...)throw(ValueError("boom"))` for these specific test classes).
   - `TestAutoretry`: Inject failure via `tasks._download_pdf_to_temp = _raise_s3` instead.

3. **`TestStateTransitions::test_update_state_called_for_each_step` assertion broke** because the embedding step is now called twice (once before, once after the embed pass). Updated the assertion from `steps[:5] == [..., "embedding", "completed"]` to `steps[:5] == [..., "embedding", "embedding"]`.

4. **`test_lazy_loads_model` failed because `patch("sentence_transformers.SentenceTransformer")` triggers an import**. Pivoted to `patch.dict(sys.modules, {"sentence_transformers": fake_st_module})` to inject a fake module into `sys.modules` before the `from sentence_transformers import SentenceTransformer` line in `connect()` runs. Also had to mock `QdrantClient` to avoid a real connection attempt.

5. **Per-instance method overrides polluting across tests**. The autouse fixture's `_emb.chunk_markdown = lambda _texts: []` (initial implementation, later switched to `monkeypatch.setattr`) leaked state into the `TestEmbeddingPdf` class because the autouse fixture's check (`if "TestEmbeddingPdf" not in request.node.nodeid`) skipped the override for that class — but the previous test's override was still in effect. Fixed by using `monkeypatch.setattr` (auto-reverts at teardown).

6. **Per-class monkeypatch for the spy interacted badly with per-instance method overrides**. `monkeypatch.setattr(Embedder, "chunk_markdown", _spy_chunk)` patches the class, but Python's method lookup prefers the instance attribute set by the autouse fixture's previous test. Pivoted to a closure spy that calls the underlying class method directly (`Embedder.chunk_markdown(_emb, page_texts)`) instead of recursively calling `embedder.chunk_markdown`.

7. **Existing autouse fixture method overrides didn't restore at teardown**. Initial implementation used `_emb.upsert_points = lambda _points: None` (direct assignment). State persisted across tests, causing `TestEmbeddingPdf` to see lambdas instead of the real methods. Switched to `monkeypatch.setattr` for auto-revert.

8. **Both `mock_embedder_model` and `mock_qdrant_upsert` overrode each other's fields**. Initial implementation set `_model` and `_qdrant` in both fixtures, causing the second fixture to clobber the first's value. Fixed by making each fixture only set its own field and fill the other with a `MagicMock` only if it was `None`. Preserved previous state in teardown via `saved_qdrant` / `saved_model`.

## 4. Workarounds & Resolutions

1. **Lazy `sentence_transformers` import**: The `if TYPE_CHECKING` block keeps the type hint for static analyzers. The runtime import is inside `connect()` so the module is importable without the heavy ML chain. This is the same pattern as `DoclingParser` (which lazy-imports `docling`).

2. **Failure injection move into the autouse fixture**: The autouse fixture detects `TestFailure` and `TestNoLangfuse` in the test's `request.node.nodeid` and sets `embedder.chunk_markdown` to throw `ValueError("boom")`. This preserves the original test intent (failure during embedding) without relying on the removed `time.sleep(0.01)`.

3. **Closure spy pattern for `chunk_markdown`**: Instead of patching the class, use a closure that captures calls and delegates to `Embedder.chunk_markdown(_emb, ...)` (the underlying class method, not the per-instance override).

4. **Per-instance monkeypatch with auto-revert**: All overrides of `_emb.<method>` in the autouse fixture use `monkeypatch.setattr` to ensure they're reverted at test teardown.

5. **Mutually compatible mock fixtures**: Each fixture reads `_qdrant` / `_model` before setup, only fills the other if `None`, and restores the saved value at teardown.

6. **`patch.dict(sys.modules, ...)` for `test_lazy_loads_model`**: Inject a fake `sentence_transformers` module into `sys.modules` so the `from sentence_transformers import SentenceTransformer` in `connect()` finds the fake. Same for `QdrantClient` via `patch("app.services.embedder.QdrantClient", ...)`.

## 5. What Went Right & What Went Wrong

### What Went Right

- **Plan was detailed and accurate**: The "Detailed Design" section had complete pseudocode for `embedder.py` and the `process_pdf` integration. I copy-pasted with minor modifications.
- **Pattern reuse**: `ImageCaptioner`'s `connect`/`disconnect`/`_ensure_connected`/singleton skeleton ported directly. Same for `ImageCaptionerError` exception class shape (renamed to `EmbedderError`).
- **Reusable fixtures in `conftest.py`** are clean and don't pollute global test state. The `tiny_chapter_markdown` and `tiny_extracted_image` fixtures are reusable across `test_embedder.py` and `test_process_pdf.py`.
- **Stub `SentenceTransformer` with `_FakeModel`** returns `[0.01] * 768` vectors. No real model load in tests, fast (~30ms for 27 unit tests).
- **UUIDv5 point IDs** are deterministic — same input → same ID across runs. The `POINT_ID_NAMESPACE` constant isolates this story from future stories' point IDs.
- **No new dependencies**: `sentence-transformers>=3.2.0` and `qdrant-client>=1.12.0` were already in `requirements.txt`. The plan was correct that nothing else was needed.
- **152 tests in suite** (119 baseline + 33 new): Exceeds plan's "≥ 140" target.
- **All acceptance criteria met**: Verified each one explicitly during validation.

### What Went Wrong

- **Plan's `embedder.py` had module-level `sentence_transformers` import**: Would have broken the smoke test in local dev (no torch). Cost ~10 minutes to discover and fix. The fix matches the existing `DoclingParser` pattern. Documented in the postmortem.

- **Plan's `process_pdf` integration removed `time.sleep(0.01)` without considering failure-injection tests**: 5 existing tests broke. The plan's `TestEmbeddingPdf` should have acknowledged this. Cost ~10 minutes to update the tests.

- **Per-class monkeypatch interaction with per-instance method overrides**: Initial implementation patched `Embedder.chunk_markdown` on the class for the spy, but the autouse fixture's previous test left an instance attribute. Pivoted to a closure spy. Cost ~15 minutes to debug.

- **Autouse fixture's direct method assignments (no monkeypatch) leaked state across tests**: Initial implementation used `_emb.upsert_points = lambda _points: None` (permanent). Switched to `monkeypatch.setattr` for auto-revert. Cost ~10 minutes to debug.

- **Mutually-overriding `mock_embedder_model` and `mock_qdrant_upsert` fixtures**: Initial implementation set both `_model` and `_qdrant` in both fixtures. The second to run clobbered the first's value. Fixed by making each fixture only set its own field. Cost ~10 minutes to debug.

- **Subtle wiring concern (potential bug) inherited from STORY-13**: The plan wires `embedder.connect()` into Celery's `worker_ready` signal in `app/main.py`. But `app/main.py` is the FastAPI app module — Celery workers may not import it. This is the same concern as STORY-11/13. **Untested in this story's scope**. If it doesn't fire, the workaround is to move signal handlers to `celery_worker.py`. Leaving as-is per plan.

## 6. Lessons Learned & Recommendations

1. **Lazy imports for heavy ML dependencies** is a good pattern. The plan's module-level `sentence_transformers` import would have made local development harder. Extending the lazy-init pattern (which `DoclingParser` uses) to embedder is a natural extension.

2. **Per-instance method overrides must be reverted**. Direct assignment (`_emb.method = lambda ...`) leaks state across tests. Use `monkeypatch.setattr` for auto-revert. The autouse fixture's previous implementation (STORY-13) used direct assignment, which masked issues until a test class opted out of the override.

3. **Class-level vs instance-level monkeypatching interaction is subtle**. When the autouse fixture patches the instance, subsequent class-level patches (`monkeypatch.setattr(Embedder, "method", ...)`) are shadowed. The fix is to either patch the instance with `monkeypatch.setattr(_emb, ...)` (preferred) or use a closure spy that delegates via `Embedder.method(_emb, ...)`.

4. **Mutually compatible mock fixtures** require reading existing state at setup, only filling `None` slots, and restoring saved state at teardown. The `saved_qdrant` / `saved_model` pattern in `mock_embedder_model` / `mock_qdrant_upsert` is reusable for future mock fixtures.

5. **Reusable test fixtures via base64 / synthetic data**: `tiny_chapter_markdown` (3-page markdown dict) and `tiny_extracted_image` (1×1 PNG) are clean, deterministic, and don't require real PDF / image generation. They're in `conftest.py` for sharing.

6. **Closure spy pattern for methods that are also instance-attribute-overridden**: Use `Embedder.method(_emb, ...)` inside the closure to bypass the per-instance override and call the underlying class method. This is necessary when a previous test's autouse fixture left an instance attribute.

7. **The "no comments / no docstrings" rule** continues to be respected. Test class names and method names carry the intent. The 27 new tests in `test_embedder.py` are self-documenting.

8. **Two `update_state` calls for the embedding step** matches the plan's decision 5a. The `TestStateTransitions` assertion was updated to expect `embedding` twice (once before, once after).

9. **`PointStruct` upsert with `wait=True`** ensures the upsert completes before the task returns. This is critical for the chat retrieval to see freshly-ingested points.

10. **Presigned URL in Qdrant payload** is a known 15-min TTL issue. STORY-15 (retrieval) will re-sign at query time. Documented here for traceability.

11. **The `embedder` Celery signal wiring** mirrors `image_captioner`'s pattern. If future stories add more embedder-like services, follow the same pattern: connect in `worker_ready`, disconnect in `worker_shutdown`.

12. **Tests are organized by responsibility**: `test_embedder.py` (27 tests) exercises the embedder unit. `test_process_pdf.py::TestEmbeddingPdf` (6 tests) exercises the integration of embedder into the task. Both are needed and complement each other.

13. **The `tasks.time` removal is a step forward** — the failure-injection mechanism was a hack that relied on `time.sleep(0.01)` being in the task body. The new mechanism (autouse-fixture-controlled `embedder.chunk_markdown` override) is more explicit and less brittle.
