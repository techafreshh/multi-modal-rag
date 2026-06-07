# Implementation Report

**Plan**: `.agents/plans/completed/story-13-image-captioner.plan.md`
**Branch**: `feature/story-13-image-captioner`
**Status**: COMPLETE

## Summary

Implemented STORY-13 (Image Captioning Service): a sync `ImageCaptioner` singleton that calls OpenRouter's `qwen/qwen2.5-vl-72b-instruct` vision model to caption images extracted by `DoclingParser`. The Celery `process_pdf` task now (a) uploads each parsed image to MinIO's `manual-images` bucket, (b) calls the captioner with 3× internal retry + exponential backoff (1s, 2s, 4s) for transient errors, (c) inserts an `Image` row with the returned caption, and (d) reports per-image progress via `update_state(meta={"step": "captioning_images", "captioned": i, "image_count": N, ...})`. Workdir cleanup was hoisted to the outer `finally` so extracted images outlive the parsing step. The captioner's HTTP client lifecycle is wired into Celery's `worker_ready`/`worker_shutdown` signals. Zero new dependencies, zero comments/docstrings in new files, all acceptance criteria met.

## Tasks Completed

| # | Task | File | Status |
|---|------|------|--------|
| 1 | Refactor workdir cleanup to outer `finally` | `backend/app/workers/tasks.py` | ✅ |
| 2 | Create `ImageCaptioner` service (sync singleton, retry loop, helpers) | `backend/app/services/image_captioner.py` | ✅ |
| 3 | Wire `image_captioner.connect()/disconnect()` into Celery worker signals | `backend/app/main.py` | ✅ |
| 4 | Replace `time.sleep(0.01)` captioning placeholder with real captioning loop | `backend/app/workers/tasks.py` | ✅ |
| 5 | Add `tiny_png_bytes`, `tmp_image_path`, `mock_image_captioner`, `mock_httpx_post` fixtures | `backend/tests/conftest.py` | ✅ |
| 6 | Create 23 unit tests for `ImageCaptioner` | `backend/tests/test_image_captioner.py` | ✅ |
| 7 | Add `TestCaptioningPdf` (6 tests) to integration test file | `backend/tests/test_process_pdf.py` | ✅ |
| 8 | Decision log postmortem | `.agents/decisions/story-13-image-captioner.md` | ✅ |

## Validation Results

| Check | Result |
|-------|--------|
| Python compile (syntax) | ✅ |
| Import smoke (`image_captioner`, `ImageCaptionerError`, `CAPTION_PROMPT`, `process_pdf`, `Image`) | ✅ |
| Unit tests — `test_image_captioner.py` | ✅ 23 passed |
| Integration tests — `test_process_pdf.py` | ✅ 18 passed (12 baseline + 6 new) |
| Full suite — `pytest -m "not slow"` | ✅ 119 passed, 13 deselected (slow) |
| No comments / no docstrings in new files | ✅ Verified |
| No new top-level deps (`requirements.txt` unchanged) | ✅ |

## Files Changed

| File | Action | Lines |
|------|--------|-------|
| `backend/app/services/image_captioner.py` | CREATE | +136 |
| `backend/tests/test_image_captioner.py` | CREATE | +243 |
| `.agents/decisions/story-13-image-captioner.md` | CREATE | +95 |
| `backend/app/main.py` | UPDATE | +3 |
| `backend/app/workers/tasks.py` | UPDATE | +56/-21 |
| `backend/tests/conftest.py` | UPDATE | +54 |
| `backend/tests/test_process_pdf.py` | UPDATE | +169/-7 |

## Deviations from Plan

1. **`mock_image_captioner` and `mock_httpx_post` fixtures are NOT autouse** in `conftest.py`. The plan called for an autouse fixture, but that would have stubbed `caption()` globally — breaking `test_image_captioner.py` which needs the real method with mocked `httpx`. Instead, I:
   - Added the fixtures as opt-in (non-autouse) in `conftest.py` for reusability.
   - Extended the existing file-local autouse fixture `_mock_minio_and_parser` in `test_process_pdf.py` to also stub `image_captioner.caption`.

   This achieves the plan's intent (captioning is mocked for all process_pdf tests) without the unintended side effect.

2. **Added explicit `except httpx.HTTPStatusError` clause in `caption()`**. The plan's pseudocode used `response.raise_for_status()` in the success branch but did not catch the resulting `HTTPStatusError`. To satisfy the acceptance criterion "On permanent OpenRouter errors (4xx other than 408/429), `caption()` raises `ImageCaptionerError`", I added a clause that wraps the status error in `ImageCaptionerError` (status code + body excerpt) and raises immediately (no retry).

3. **Step name changed from `"captioning"` to `"captioning_images"`** (per plan), which required updating the assertion in `TestStateTransitions::test_update_state_called_for_each_step`. Expected per plan; not an unanticipated deviation.

4. **Added 4 extra captioner tests beyond the plan's ~6-10 estimate**: 23 total in `test_image_captioner.py` (vs. plan's 6-10) — added more edge cases for `_extract_caption` (`test_strips_whitespace`, `test_raises_on_empty_choices`, `test_raises_on_non_string_content`), `_encode_image_data_url` (`test_unknown_extension_falls_back_to_png`), and 3 connect/disconnect lifecycle tests.

## Tests Written

| Test File | Test Cases |
|-----------|------------|
| `backend/tests/test_image_captioner.py` | 23 tests across 7 classes: `TestEncodeImageDataUrl` (3), `TestBuildPayload` (1), `TestExtractCaption` (6), `TestCaptionRetries` (5), `TestCaptionConnectivity` (2), `TestCaptionRequestShape` (3), `TestConnectDisconnect` (3) |
| `backend/tests/test_process_pdf.py::TestCaptioningPdf` | 6 tests: `test_uploads_image_to_minio`, `test_inserts_image_row`, `test_inserts_multiple_image_rows`, `test_marks_failed_on_captioner_error`, `test_reports_captioned_progress`, `test_no_images_skips_captioning_loop` |

**Total**: 29 new tests. Full suite: 90 baseline → 119 passing (excluding slow).

## Acceptance Criteria Verification

| Criterion | Status |
|-----------|--------|
| `image_captioner.caption(image_path)` returns descriptive caption | ✅ Implemented + tested via `test_extracts_assistant_content` |
| Retries up to 3× with exponential backoff (1s, 2s, 4s) on transient errors | ✅ `test_retries_3_times_on_5xx`, `test_retries_on_transport_error`, `test_retries_on_429` |
| Raises `ImageCaptionerError` on permanent 4xx or after max retries | ✅ `test_raises_after_max_retries`, `test_raises_immediately_on_4xx` |
| `process_pdf` replaces captioning placeholder with real captioning | ✅ Task 4 |
| Each `Image` row has correct `user_id`, `doc_id`, `minio_path`, `caption`, `page_number` | ✅ `test_inserts_image_row`, `test_inserts_multiple_image_rows` |
| Per-image progress via `update_state(meta={"step": "captioning_images", "captioned": i, "image_count": N})` | ✅ `test_reports_captioned_progress`, `test_update_state_called_for_each_step` |
| Captioning failure marks `Document.status="failed"` + emits Langfuse error | ✅ `test_marks_failed_on_captioner_error` |
| Workdir `rmtree` deferred to outer `finally` | ✅ Task 1 — verified via inspection + all existing tests still pass |
| No new top-level deps | ✅ `requirements.txt` unchanged |
| No comments / no docstrings in new files | ✅ Verified via grep |
| Full suite ≥ 100 passing | ✅ 119 passing (target: ≥ 100) |
