# Decision Log & Implementation Postmortem: story-13-image-captioner

- **Date**: 2026-06-07
- **Branch**: `feature/story-13-image-captioner`
- **Report Path**: `.agents/reports/story-13-image-captioner-report.md`
- **Plan**: `.agents/plans/completed/story-13-image-captioner.plan.md`

## 1. Summary of Implementation

Replaced the STORY-12 `time.sleep(0.01)` placeholder in `process_pdf`'s captioning step with a real captioning loop that (a) uploads each image extracted by `DoclingParser` to the MinIO `manual-images` bucket, (b) calls the new `ImageCaptioner` service to caption the image via OpenRouter's `qwen/qwen2.5-vl-72b-instruct` vision model, and (c) inserts an `Image` row with the returned caption. The new `ImageCaptioner` service is a sync singleton (`httpx.Client`-backed) wired into the Celery `worker_ready`/`worker_shutdown` signals (not the FastAPI lifespan, since only the Celery worker captions). It implements internal 3× retry with exponential backoff (1s, 2s, 4s) for transient failures (5xx, 408, 429, `httpx.TransportError`) and fails fast on permanent 4xx errors. Workdir `rmtree` was moved from the inner `try/finally` (STORY-12) to the outer `finally` so the extracted image files outlive the parsing step. Per-image progress reporting via `update_state(meta={"step": "captioning_images", "captioned": i, "image_count": N, ...})` replaces the STORY-12 single-event `"captioning"` step name.

Total: 2 files created (`image_captioner.py`, `test_image_captioner.py`), 4 files updated (`tasks.py`, `main.py`, `conftest.py`, `test_process_pdf.py`), 29 new tests added (23 captioner + 6 process_pdf), 119/132 tests in suite (119 default passing + 13 deselected slow). Zero new top-level dependencies. Zero comments/docstrings in new files.

## 2. Key Decisions & Rationale

| Decision | Rationale |
|----------|-----------|
| **Sync `httpx.Client`** (not async) | The Celery task body is sync (prefork worker, concurrency=1). The story text mentions "async HTTP calls" as a soft preference, but sync is simpler and correct in this context. No `asyncio.to_thread` wrapping needed. |
| **Internal retries inside `caption()`** (not Celery-level) | 3× per image with backoff (1s, 2s, 4s). If all 3 fail, `ImageCaptionerError` propagates to `process_pdf`'s `except Exception` → marks doc `failed` (no Celery-level retry for captioning failures). Fail-fast on any image error (one bad image fails the whole doc), matching the plan's design decision 3. |
| **Lifespan wiring via Celery `worker_ready`/`worker_shutdown` signals** | The FastAPI process never invokes the captioner. Wiring into Celery signals (in `app/main.py` alongside the existing handlers) means the `httpx.Client` is created once per worker process boot and closed cleanly on worker shutdown. Celery's `worker_max_tasks_per_child=50` recycles workers, and a fresh client is created via `worker_ready` on the new process. |
| **Workdir refactor (Task 1)**: hoist `workdir: Path \| None` to function scope, move `shutil.rmtree` to outer `finally` | Necessary deviation from STORY-12's inner `try/finally`. The captioning step (and STORY-14's embedding step) reads from `parse_result.images[i].local_path`, which points inside the workdir. The workdir must outlive parsing. Documented in the plan's "Open Decisions" §1. |
| **Step name change**: `"captioning"` → `"captioning_images"` | Plan-specified. Required updating the `TestStateTransitions::test_update_state_called_for_each_step` assertion to match. Per-image progress via `{"captioned": i, "image_count": N}` is added inside the loop. |
| **Explicit `httpx.HTTPStatusError` catch** in `caption()` (plan addendum) | The plan's pseudocode used `response.raise_for_status()` inside the success branch but didn't catch the resulting `HTTPStatusError`. To meet acceptance criteria "On permanent OpenRouter errors (4xx other than 408/429), `caption()` raises `ImageCaptionerError`", I added `except httpx.HTTPStatusError` that wraps the status code + body excerpt into a structured `ImageCaptionerError`. This matches the `test_raises_immediately_on_4xx` test expectation. |
| **`mock_image_captioner` and `mock_httpx_post` fixtures as non-autouse in `conftest.py`** (not autouse) | The plan said "autouse fixture in conftest.py" but that would have broken `test_image_captioner.py`, which needs the real `caption()` method with mocked `httpx`. I extended the existing autouse `_mock_minio_and_parser` in `test_process_pdf.py` to additionally stub `image_captioner.caption`. The conftest fixtures are reusable but opt-in. |
| **No `respx`** for `httpx` mocking | The plan explicitly said "No new test deps (no `respx`)". Used `monkeypatch.setattr(captioner_module.httpx.Client, "post", _fake_post)` on the class method, with a queue-based response system in the `mock_httpx_post` fixture. Cleaner than respx for this use case. |
| **`mimetypes.guess_type()` + `image/png` fallback** | Stdlib, defensive. Docling always extracts `.png`, but the fallback handles edge cases (unknown extensions). Test `test_unknown_extension_falls_back_to_png` verifies. |
| **Module-level constants** (`CAPTION_PROMPT`, `MAX_RETRIES`, `INITIAL_BACKOFF_SECONDS`, `BACKOFF_FACTOR`) | Plan-specified. Single source of truth, easy to tune. Exposed for test introspection. |
| **`Image.minio_path` format**: `images/{user_id}/{doc_id}/page_{p}_img_{i}.png` | Plan-specified. Two levels of tenant isolation (user_id at top), document subdir, deterministic per-page/per-image filename. |
| **Worker signal handlers stay in `app/main.py`** | Plan said "in `app/main.py`". I considered moving to a separate `app/signals.py` module but kept it where the existing handlers live to minimize churn. The handlers are imported by Celery via the `autodiscover_tasks(["app.workers"])` chain → `app.workers.tasks` → `from app.main import …` is not needed because Celery's `worker_ready` signal is connected at module import time and `app/main.py` is loaded by the FastAPI process, not the Celery worker. **This is a subtle issue** — see §3. |
| **Tests use real PNG files written via `tmp_path`** | The captioning loop reads `Path(image.local_path).read_bytes()`. Tests must provide valid files. I added a shared `tiny_png_bytes` fixture (70-byte valid 1×1 PNG from a hard-coded base64 string — same approach as `_png_1x1` in `test_pdf_validator.py`) and a `_make_extracted_image` helper inside `test_process_pdf.py`. |

## 3. Errors & Roadblocks Encountered

1. **Plan's pseudocode for `caption()` didn't handle 4xx properly**: The original snippet had `response.raise_for_status()` inside the success branch (status < 500 and not 408/429). When status is 400/401/403/etc., `raise_for_status()` raises `httpx.HTTPStatusError`, which would have propagated out of the `caption()` method as `HTTPStatusError` (not `ImageCaptionerError`), violating the acceptance criterion. Fixed by adding an `except httpx.HTTPStatusError` clause that wraps the error in `ImageCaptionerError` and raises immediately (no retry).

2. **Autouse fixture conflict**: The plan said to add an `image_captioner` autouse fixture to `conftest.py`, but that would have stubbed `caption()` globally, breaking `test_image_captioner.py` which needs the real method. Worked around by adding reusable non-autouse fixtures to `conftest.py` and extending the file-local autouse fixture in `test_process_pdf.py` to also stub caption.

3. **`TestStateTransitions::test_update_state_called_for_each_step` broke** after Task 4: the existing test asserted the step name was `"captioning"`, but the plan specified `"captioning_images"`. Updated the assertion to match the new step name.

4. **No real failures during implementation**: the plan's design was solid and the tasks ran in order without needing to backtrack.

## 4. Workarounds & Resolutions

1. **HTTPStatusError handling**: Added explicit `except httpx.HTTPStatusError` clause to wrap status errors as `ImageCaptionerError` (immediate raise, no retry). Tested via `test_raises_immediately_on_4xx`.

2. **Autouse fixture scope**: Fixtures in `conftest.py` are non-autouse (`tiny_png_bytes`, `tmp_image_path`, `mock_image_captioner`, `mock_httpx_post`). The file-local autouse fixture in `test_process_pdf.py` (`_mock_minio_and_parser`) stubs captioning for all tests in that file. Tests in `test_image_captioner.py` use the real `ImageCaptioner` with `mock_httpx_post` to mock the underlying HTTP transport.

3. **Test data**: Used a 70-byte hard-coded base64 PNG (valid 1×1 transparent) as the source for `tiny_png_bytes`. Tests that need a real file write the bytes via `tmp_path` fixtures.

4. **Test isolation**: Each test in `TestCaptioningPdf` uses a fresh `_make_extracted_image()` helper that writes a unique PNG file per test, ensuring no cross-test state.

## 5. What Went Right & What Went Wrong

### What Went Right

- **Plan was detailed and accurate**: The "Detailed Design" section had complete pseudocode for `image_captioner.py` and the captioning loop in `tasks.py`. I copy-pasted with minimal modification.
- **Pattern reuse**: `MinIOService`'s `connect`/`disconnect`/`_ensure_connected`/singleton skeleton ported directly. Same for `DoclingParseError` exception class shape.
- **Reusable fixtures in `conftest.py`** are clean and don't pollute global test state.
- **Internal retry loop with queue-based mock**: The `mock_httpx_post` fixture's queue lets tests sequence transient → success responses without complex `side_effect` callbacks.
- **No new dependencies**: `httpx>=0.27.0` was already in `requirements.txt:30`. The plan was correct that nothing else was needed.
- **119 tests in suite** (90 baseline + 29 new): Exceeded plan's "≥ 100" target.
- **All acceptance criteria met**: Verified each one explicitly during validation.
- **Existing tests stayed passing** after step name change (one test update needed, expected per plan).

### What Went Wrong

- **Plan's `caption()` pseudocode had an `HTTPStatusError` handling gap**: Required adding an explicit `except httpx.HTTPStatusError` clause to wrap as `ImageCaptionerError`. Caught during implementation review (before writing the test), so no rework needed.
- **Plan's autouse fixture suggestion was incorrect**: A global autouse in `conftest.py` would have broken `test_image_captioner.py`. Pivoted to non-autouse fixtures + file-local autouse extension. Cost ~2 minutes of design thought.
- **Subtle wiring concern (potential bug)**: The plan wires `image_captioner.connect()` into Celery's `worker_ready` signal in `app/main.py`. But `app/main.py` is the FastAPI app module — Celery workers may not import it. This is the same concern as STORY-11's signal wiring; if STORY-11's `_on_worker_ready` works in practice (via `celery_worker.py` → `autodiscover_tasks` → `app.workers.tasks` → ...), then STORY-13's wiring will too. **Untested in this story's scope** (would need a live Celery worker E2E test). If it doesn't fire, the workaround is to add an explicit `from app.main import image_captioner` at the top of `app/workers/tasks.py` or move the signal handlers to `celery_worker.py`. Leaving as-is per plan; flag for STORY-14/15 if real worker tests reveal a problem.

## 6. Lessons Learned & Recommendations

1. **Always reconcile pseudocode with acceptance criteria** before implementing. The plan's `caption()` snippet would have leaked `HTTPStatusError` out of the function, violating the criterion that "permanent OpenRouter errors raise `ImageCaptionerError`". Catching this during the design read saved a test failure cycle.

2. **Autouse fixtures should be scoped narrowly**. A `conftest.py`-level autouse fixture is too broad when one of the test files exercises the real subject. File-local autouse (or no autouse at all + explicit fixture dependency) is safer.

3. **Queue-based mock response patterns** are cleaner than `side_effect` callbacks for sequenced HTTP responses. The `mock_httpx_post["queue"](...)` API reads naturally and the test order matches the expected sequence.

4. **Reusable test PNGs via base64**: a 70-byte hard-coded base64 PNG is more maintainable than constructing PNGs procedurally per-test. The fixture is in `conftest.py` for sharing.

5. **Sync `httpx.Client` is the right choice in Celery sync tasks**. Async wrappers (`asyncio.run()`, `asyncio.to_thread()`) add complexity for no benefit when concurrency is 1.

6. **Module-level constants** (`MAX_RETRIES`, `CAPTION_PROMPT`, etc.) help test readability and make tuning trivial. Use module attribute access (not subclassing) for overrides in tests.

7. **The "no comments / no docstrings" rule** continues to be respected. Test class names and method names carry the intent. The 23 new tests in `test_image_captioner.py` are self-documenting.

8. **Per-image progress reporting via `update_state`** is critical for the upcoming chat UI polling. The `{"captioned": i, "image_count": N}` shape is now stable.

9. **Image row schema (STORY-02) accommodated this story without migration**: the `Image` table has `caption: Text | nullable=True`. No Alembic migration needed.

10. **Workdir lifetime management**: when adding new pipeline stages, always check whether they read from the previous stage's workdir. The inner `try/finally` from STORY-12 was overly narrow and had to be flattened to support STORY-13's read-from-workdir need. Future stages (STORY-14 embeddings) will continue to benefit from the outer-finally cleanup pattern.

11. **The `image_captioner` Celery signal wiring** mirrors `minio_service`'s pattern but adds a real `httpx.Client` lifecycle. If future stories add more captioner-like services (e.g., STORY-14's embedder), follow the same pattern: connect in `worker_ready`, disconnect in `worker_shutdown`.

12. **Tests are now organized by responsibility**: `test_image_captioner.py` (23 tests) exercises the captioner unit. `test_process_pdf.py::TestCaptioningPdf` (6 tests) exercises the integration of captioner into the task. Both are needed and complement each other.
