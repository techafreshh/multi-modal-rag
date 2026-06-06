# Decision Log & Implementation Postmortem: story-09-pymupdf-pre-validation

- **Date**: 2026-06-06
- **Branch**: `feature/story-09-pymupdf-pre-validation`
- **Report Path**: `.agents/reports/story-09-pymupdf-pre-validation-report.md`

## 1. Summary of Implementation

Implemented backend PDF pre-validation for the multi-modal RAG upload pipeline
(STORY-09). Added a stateless `PdfValidator` service (PyMuPDF-based) that enforces
the file-size, page-count, and image-presence quotas, plus a `POST /upload` router
that authenticates the caller and maps validation errors to the PRD-spec HTTP
responses (400 / 413). On success, the endpoint returns a stub `task_id` (UUID4)
forward-compatible with STORY-10 (MinIO temp + quota/rate-limit) and STORY-11
(Celery enqueue).

The plan mandated a thin scope: validation only, no queueing, no MinIO writes, no
quota/rate-limit checks. All 14 new tests + 33 pre-existing tests pass; live
end-to-end smoke test against `httpx.ASGITransport` confirms all five expected
status codes and JSON shapes.

## 2. Key Decisions & Rationale

- **Stateless service, module-level singleton** — `PdfValidator` mirrors
  `backend/app/services/auth.py:7-28` (the existing pattern). No `_client`/`_ready`
  state, no lifespan wiring needed, so it can be imported and used directly by the
  router and by tests.

- **`PdfValidationError` carries `status_code`** — keeps the validator
  HTTP-agnostic and lets the router do one `try/except → HTTPException` mapping
  for both `validate_size` (413) and `validate` (400) errors.

- **Catch `pymupdf.FileDataError` specifically (not bare `Exception`)** — the
  plan said "On open exception → raise `PdfValidationError(...)`". `pymupdf.open`
  raises `pymupdf.FileDataError` (a `RuntimeError` subclass) on malformed bytes.
  Catching the specific type avoids swallowing unrelated errors (e.g.,
  `MemoryError`) while still meeting the acceptance criteria.

- **Wrap both `validate_size` and `validate` in one `try/except` in the router** —
  the plan's pseudo-code only wrapped `validate`, but the test contract
  (`test_413_when_file_exceeds_size_limit`) and the AC ("returns 413 with the
  PRD-spec message when file exceeds size limit") required mapping the size
  error to HTTP 413, not 500. The router now wraps both calls.

- **Real in-memory PDFs in tests, not mocks of `fitz`** — the plan explicitly
  preferred this (Key Design Decision #6). Generated via
  `pymupdf.open() + new_page() + insert_image(stream=png_bytes) + tobytes()`. The
  PNG payload is a hand-built minimal 1×1 image (69 bytes) to avoid any binary
  fixtures. This exercises the real parser and would catch real-world malformed
  input regressions.

- **Sync `PdfValidator`** — `pymupdf` is a sync library. Acceptable for the
  MVP: <1s on a 100MB PDF on the VPS, no `asyncio.to_thread` needed. Matches the
  sync style of `MinIOService`.

- **`task_id` is a fresh `uuid.uuid4()` stub** — STORY-09 owns validation only.
  STORY-10/11 will wire this UUID to a real Celery task. Stable contract for
  downstream stories and frontend tests.

- **`POST /upload` uses `await file.read()` + `len(data)`** — `file.size` may be
  `None` for chunked uploads. Reading the body once and checking `len(data)` is
  the safest single check. 100MB ceiling keeps worker memory bounded on the
  MVP VPS.

## 3. Errors & Roadblocks Encountered

1. **Venv missing `pymupdf` even though it's in `requirements.txt`**.
   `ModuleNotFoundError: No module named 'pymupdf'` on first import smoke.
   `pip` was also missing (uv-managed venv, no `pip` binary, no `pip` module).

2. **`RuntimeError: Form data requires "python-multipart" to be installed`** on
   `from app.routers.upload import router`. Same root cause: venv incomplete.

3. **`pymupdf.FileDataError: Failed to open stream`** in the
   `test_raises_400_for_invalid_pdf_bytes` test — caught `Exception` initially,
   but pymupdf raises a specific subclass; needed the explicit import.

4. **`test_raises_400_for_truncated_pdf` "DID NOT RAISE"** — naive
   `data[:len(data)//2]` is silently recovered by PyMuPDF: it emits a stderr
   warning (`format error: non-page object in page tree`) and still returns
   2 pages / 1 image. The plan said "truncate bytes" but didn't specify how
   aggressively.

5. **Plan inconsistency**: the plan's router code wrapped only `validate()`, but
   the plan's own test (`test_413_when_file_exceeds_size_limit`) and the AC
   required 413 for the size path. The first run of
   `test_413_when_file_exceeds_size_limit` failed with a 500.

6. **User correction mid-implementation**: I started on `main` instead of a
   feature branch. User caught this; created
   `feature/story-09-pymupdf-pre-validation` before continuing.

## 4. Workarounds & Resolutions

1. **Installed `pymupdf==1.27.2.3` and `python-multipart==0.0.32` via
   `uv pip install --python .venv/bin/python`**. The venv is uv-managed
   (`pyvenv.cfg` references `uv 0.11.18`), so `uv pip install` is the canonical
   install path. No system changes.
2. **Caught `pymupdf.FileDataError` specifically** in
   `PdfValidator.validate()`; rerouted it to
   `PdfValidationError("Invalid PDF file.", status_code=400)`.
3. **Truncated to first 50 bytes** (not half) in
   `test_raises_400_for_truncated_pdf` — guaranteed `FileDataError` from PyMuPDF
   regardless of how forgiving the parser is.
4. **Moved `validate_size` inside the `try/except PdfValidationError` block** in
   the router so the 413 path is mapped to `HTTPException` rather than bubbling
   up as a 500.
5. **Created the feature branch** (`feature/story-09-pymupdf-pre-validation`)
   at the start of work after the user pointed out the oversight.

## 5. What Went Right & What Went Wrong

### What Went Right

- Plan was detailed and well-structured: 7 atomic tasks with explicit file
  paths, code patterns, and validation commands made the work low-ambiguity.
- Existing patterns (`auth.py` singleton, `dependencies.py` auth dep, `test_auth.py`
  test-app pattern) mirrored cleanly — no new design surface invented.
- Live E2E smoke test (5 scenarios via `httpx.ASGITransport`) passed first try
  after the two code fixes below. Validated the real wire shape, not just
  unit tests.
- Test count grew 33 → 47 (+14) with no regressions. All paths (auth, size,
  content, success) covered.
- Acceptance criteria fully met: 401/422 unauth, 413 oversize, 400 page-count,
  400 no-images, 400 invalid-PDF, 200 success with UUID4 task_id and
  page_count/image_count.

### What Went Wrong

- Started on `main` instead of creating a feature branch first (caught and
  corrected by user).
- Did not pre-check the venv for `pymupdf` / `python-multipart` before starting
  implementation; lost ~5 minutes to two sequential import errors. Plan
  validation command should be the first thing run.
- Trusted the plan's router pseudo-code literally without cross-checking
  against the plan's own test contract — the test for the 413 path exposed
  the inconsistency, costing one test run.
- The `insert_image(filename=...)` vs `insert_image(stream=...)` kwarg difference
  in PyMuPDF wasn't in the plan and burned a quick check; plan assumed
  `filename` would accept bytes.

## 6. Lessons Learned & Recommendations

- **Pre-flight the venv before starting implementation.** Run the plan's first
  import-smoke command as a no-op check (`python -c "import pymupdf"`,
  `import fastapi`, `import python_multipart`) before writing any code. Saves
  a back-and-forth.
- **Always reconcile a plan's code with its own tests + ACs before
  implementing.** Discrepancies between the plan's prose code, the tests, and
  the acceptance criteria are bugs in the plan — prefer the test/AC contract.
- **For library-specific exceptions, don't catch bare `Exception`.** Spend 30
  seconds finding the actual exception type (here `pymupdf.FileDataError`) so
  you don't mask unrelated errors.
- **When testing parsers, choose truncation/aggression levels that are
  guaranteed to fail.** A parser that's lenient at half-truncation can silently
  recover; pin to a level that produces a deterministic error (here: 50 bytes).
- **Document test PDF generation strategy in the test file itself** so future
  maintainers know why the truncation is so aggressive (added a comment would
  help; the plan forbids comments, so the test name
  `test_raises_400_for_truncated_pdf` + the inline value `data[:50]` is the
  contract).
- **The plan-vs-implementation gap (router `try/except` scope) is worth
  surfacing in the report's "Deviations" section** so the next agent on this
  area doesn't re-discover it.
- **Jira tools unavailable.** The plan's metadata lists `Jira Issue: STORY-09`
  but no `mcp__atlassian__*` tools are exposed in this environment, so the
  issue transition + implementation comment could not be added. Worth noting
  in the runbook that this step requires a different agent/session.
