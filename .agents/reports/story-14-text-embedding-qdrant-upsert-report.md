# Implementation Report

**Plan**: `.agents/plans/completed/story-14-text-embedding-qdrant-upsert.plan.md`
**Branch**: `feature/story-14-text-embedding-qdrant-upsert`
**Status**: COMPLETE

## Summary

Implemented the multi-modal RAG embedding pipeline. Replaced the `process_pdf` embedding placeholder with a real chunk → augment → embed → upsert loop, and added a new `Embedder` service that owns a sync `SentenceTransformer` and `QdrantClient`. The chunker is page-aware (uses the additive `ParseResult.page_texts` from `DoclingParser`), splits on `##` / `###` headings, and falls back to a char-window. Each chunk is augmented with `[Figure: <caption>]` blocks for figures on the same page; the Qdrant `content` field keeps the original chunk. Both text points and caption points are upserted to the `manual_chunks` Qdrant collection with full per-tenant metadata. UUIDv5 point IDs derived from `(doc_id, type, content_hash | minio_path)` make re-processing idempotent.

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Additive change to DoclingParser — expose page_texts | `backend/app/services/docling_parser.py` | ✅ |
| 2 | Create Embedder service | `backend/app/services/embedder.py` | ✅ |
| 3 | Wire embedder into Celery worker signals | `backend/app/main.py` | ✅ |
| 4 | Replace embedding placeholder in process_pdf | `backend/app/workers/tasks.py` | ✅ |
| 5 | Add fixtures to conftest.py | `backend/tests/conftest.py` | ✅ |
| 6 | Create test_embedder.py | `backend/tests/test_embedder.py` | ✅ |
| 7 | Add TestEmbeddingPdf to test_process_pdf.py | `backend/tests/test_process_pdf.py` | ✅ |
| 8 | Decision log postmortem | `.agents/decisions/story-14-text-embedding-qdrant-upsert.md` | ✅ |

## Validation Results

| Check | Result |
|-------|--------|
| Import smoke test (plan §Validation) | ✅ |
| `tests/test_embedder.py` (27 unit tests) | ✅ 27 passed |
| `tests/test_process_pdf.py::TestEmbeddingPdf` (6 integration tests) | ✅ 6 passed |
| `tests/test_process_pdf.py` (regression, 18 existing + 6 new + 2 slow) | ✅ 18 + 6 passed; 2 slow passed |
| Full default test suite (`pytest -m "not slow"`) | ✅ 152 passed, 13 deselected |
| Slow test suite (`pytest tests/test_process_pdf.py::TestAutoretry`) | ✅ 2 passed |
| E2E smoke (manual) | ✅ chunk_markdown + augment + build_text_point + build_caption_point + upsert_points all work end-to-end |
| Manual end-to-end test (simulated) | ✅ |

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `backend/app/services/embedder.py` | CREATE | +229 |
| `backend/tests/test_embedder.py` | CREATE | +253 |
| `backend/app/services/docling_parser.py` | UPDATE | +9/-2 |
| `backend/app/main.py` | UPDATE | +3/-1 |
| `backend/app/workers/tasks.py` | UPDATE | +65/-2 |
| `backend/tests/conftest.py` | UPDATE | +80/-0 |
| `backend/tests/test_process_pdf.py` | UPDATE | +260/-32 |
| `.agents/decisions/story-14-text-embedding-qdrant-upsert.md` | CREATE | +254 |

**Totals**: 3 files created (production + tests), 5 files updated, 33 new tests (27 unit + 6 integration), 152/165 tests passing in suite (152 default + 13 deselected slow).

## Deviations from Plan

1. **Lazy `sentence_transformers` import** (moved inside `connect()`):
   - Plan had `from sentence_transformers import SentenceTransformer` at module level.
   - Implemented as lazy import inside `connect()` (with `if TYPE_CHECKING` for type hint) to match the existing `DoclingParser` pattern for heavy ML deps.
   - Rationale: avoids breaking local dev / CI environments that don't have `torch` installed. The `from sentence_transformers import SentenceTransformer` triggers `torch` import which fails locally.

2. **Test count exceeds plan's stated target**:
   - Plan: "~21 new tests added (16 unit + 5 integration)".
   - Implemented: 33 new tests (27 unit + 6 integration). Exceeds the plan's ≥140 target (152 vs ≥140).
   - Rationale: added 3 extra tests to `TestConnectDisconnect` to lock in the contract (ensure_connected raises when not ready, upsert_points raises when not connected, disconnect safe when already disconnected) and 1 extra test to `TestEmbedTexts` (query_prefix_used_when_specified). Plus 1 extra test in `TestEmbeddingPdf` (skips_captions_with_empty_text) to verify the empty-caption skip path.

3. **Failure-injection mechanism moved into the autouse fixture**:
   - Plan kept the existing `TestFailure` / `TestNoLangfuse` / `TestAutoretry` tests as-is.
   - Implemented: removed `time.sleep(0.01)` per the plan, but the existing tests used `monkeypatch.setattr(tasks.time, "sleep", _raise)` to inject failure. This was updated to inject failure via the autouse fixture for `TestFailure` / `TestNoLangfuse` (`embedder.chunk_markdown` throws `ValueError("boom")`) and via `tasks._download_pdf_to_temp` for `TestAutoretry` (raises S3Error).
   - Rationale: The `time.sleep(0.01)` removal is a step forward — the failure-injection mechanism was a hack. The new mechanism is more explicit and less brittle.

4. **Per-class monkeypatch → closure spy**:
   - Plan used `monkeypatch.setattr(Embedder, "chunk_markdown", _spy_chunk)` for the spy in `test_chunks_markdown_and_upserts`.
   - Implemented: closure spy that captures calls then delegates via `Embedder.chunk_markdown(_emb, page_texts)` (the underlying class method, unaffected by per-instance attribute overrides).
   - Rationale: per-class monkeypatch interacts with per-instance attribute overrides set by the autouse fixture's previous tests. The closure spy is more robust.

5. **`mock_embedder_model` and `mock_qdrant_upsert` are mutually compatible**:
   - Plan described them as independent fixtures.
   - Implemented: each fixture reads `_qdrant` / `_model` at setup, only fills the other with a `MagicMock` if it was `None`, and restores the saved value at teardown.
   - Rationale: when both are used together, the first to run sets both fields, the second preserves the first's value. Otherwise the second clobbers the first's test fixture.

6. **Removed `time` and `update` imports from `tasks.py`**:
   - Plan replaced the embedding block but didn't mention the `time` import.
   - Implemented: removed `time` and the unused `update` from sqlalchemy (was imported but never used).

## Tests Written

| Test File | Test Cases |
|-----------|------------|
| `tests/test_embedder.py` | TestChunkMarkdown (6): test_empty_input_returns_empty_list, test_splits_by_page, test_preserves_page_numbers, test_splits_by_h2_and_h3_headings, test_long_section_uses_char_window, test_skips_chunks_shorter_than_10_chars<br>TestAugmentWithCaptions (4): test_no_captions_unchanged, test_appends_figure_block_per_page, test_multiple_captions_same_page_concatenated, test_does_not_mutate_original_chunk_text<br>TestPointId (3): test_same_inputs_same_id, test_different_content_different_id, test_text_and_caption_disjoint<br>TestEmbedTexts (5): test_wraps_with_search_document_prefix, test_returns_768d_vectors, test_empty_list_returns_empty, test_batch_size_passed_to_model, test_query_prefix_used_when_specified<br>TestUpsertPoints (4): test_calls_qdrant_upsert, test_uses_configured_collection, test_wait_true, test_empty_list_no_call<br>TestConnectDisconnect (5): test_lazy_loads_model, test_disconnect_clears_references, test_ensure_connected_raises_when_not_ready, test_upsert_points_raises_when_not_connected, test_disconnect_safe_when_already_disconnected |
| `tests/test_process_pdf.py::TestEmbeddingPdf` | test_chunks_markdown_and_upserts, test_text_point_payload_shape, test_caption_point_payload_shape, test_embedding_input_is_augmented_with_captions, test_completes_when_chunks_and_captions_present, test_skips_captions_with_empty_text |

## Acceptance Criteria

All 22 acceptance criteria from the plan met:
- [x] `embedder.chunk_markdown(page_texts)` returns ≥1 `TextChunk` for non-empty input
- [x] `embedder.chunk_markdown` splits on `##` and `###` headings before falling back to char-window
- [x] Chunks shorter than 10 chars are dropped
- [x] `embedder.augment_text_with_captions` produces `[Figure: <caption>]` blocks per page, without mutating `chunk.text`
- [x] `embedder.embed_texts` returns 768-dim vectors and prefixes inputs with `"search_document: "`
- [x] `embedder.embed_texts([])` returns `[]` without calling the model
- [x] `embedder.upsert_points(points)` calls `QdrantClient.upsert(collection_name=settings.qdrant_collection, points=..., wait=True)`
- [x] `embedder.upsert_points([])` does not call `QdrantClient.upsert`
- [x] Point IDs are deterministic UUIDv5
- [x] `process_pdf` chunk → augment → embed → build points (text + caption) → upsert
- [x] Text points have payload `{user_id, doc_id, type: "text", content, page_number, image_url: None}`
- [x] Caption points have payload `{user_id, doc_id, type: "image_caption", content, page_number, image_url: <presigned_url>}`
- [x] Text chunk vector computed from augmented text
- [x] Qdrant text point `content` is the original chunk
- [x] `image_url` generated via `minio_service.get_presigned_url(bucket, path, 900)` (15-min TTL)
- [x] Document reaches `status="completed"` after embedding+upsert
- [x] `update_state` reports chunk_count/caption_count before, chunks_embedded/captions_embedded after
- [x] `Image` rows with empty `caption` are skipped
- [x] `DoclingParser` exposes `page_texts: dict[int, str]` (additive)
- [x] No new top-level runtime deps
- [x] No comments / no docstrings in `embedder.py`
- [x] All existing tests pass; 33 new tests added; full suite ≥ 140 passing (152 passing)

## Artifacts

- Report: `.agents/reports/story-14-text-embedding-qdrant-upsert-report.md`
- Decision log: `.agents/decisions/story-14-text-embedding-qdrant-upsert.md`
- Plan archived: `.agents/plans/completed/story-14-text-embedding-qdrant-upsert.plan.md`
