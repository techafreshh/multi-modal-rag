# Plan: Docling PDF Parsing and Image Extraction (STORY-12)

## Summary

Replace the `parsing_pdf` placeholder in `process_pdf` with a real Docling pipeline that downloads the PDF from MinIO, extracts markdown text and embedded images (with page numbers preserved), and stashes the result in an in-memory cache for downstream STORY-13/14 steps. A new `DoclingParser` service wraps the sync `DocumentConverter` and `iterate_items()` traversal, returning a `ParseResult` Pydantic model. Tests use a tiny in-memory generated PDF to avoid Docling's heavy model downloads; corrupt-PDF and missing-PDF cases are covered with mocks. Zero DB schema changes; the `Image` table rows are not inserted yet (deferred to STORY-13).

## User Story

> As a backend service
> I want to parse uploaded PDFs with Docling
> So that text, layout, and images are extracted for downstream processing (captioning + embedding)

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | HIGH |
| Systems Affected | `app/services/docling_parser.py` (new), `app/workers/tasks.py` (replace placeholder), `backend/tests/conftest.py` (PDF fixture), `backend/tests/test_docling_parser.py` (new), `backend/tests/test_process_pdf.py` (extend), `backend/requirements.txt` (add pypdf2 for fixture, optional) |
| Jira Issue | STORY-12 |
| Blocked by | STORY-10, STORY-11 |
| Blocks | STORY-13, STORY-14 |

---

## Patterns to Follow

### Service singleton shape (mirror `minio_service`)
```python
# SOURCE: backend/app/services/minio_service.py:9-35
class MinIOService:
    def __init__(self) -> None:
        self._client: Minio | None = None
        self._ready: bool = False
```
The `DoclingParser` doesn't need a `_ready` flag (Docling is stateless, no connection). Module-level `docling_parser = DoclingParser()` for parity with the rest of the service layer.

### Result pydantic model (mirror `PdfValidationResult`)
```python
# SOURCE: backend/app/services/pdf_validator.py:14-16
class PdfValidationResult(BaseModel):
    page_count: int
    image_count: int
```
Return `ParseResult` from the parser with the same flat shape: `markdown: str`, `pages: int`, `images: list[ExtractedImage]`.

### Error class with optional reason (mirror `PdfValidationError`)
```python
# SOURCE: backend/app/services/pdf_validator.py:7-11
class PdfValidationError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
```
Define `DoclingParseError(message: str)` — no `status_code` needed (it's a task-internal error, not an HTTP one). Map to the existing `except Exception` permanent-failure path in `process_pdf`.

### Celery `update_state` progress contract (unchanged)
```python
# SOURCE: backend/app/workers/tasks.py:57-61
self.update_state(
    state="PROGRESS",
    meta={"step": "parsing_pdf", "current": 2, "total": 5},
)
time.sleep(0.01)
```
Replace `time.sleep(0.01)` with `docling_parser.parse(pdf_path) -> ParseResult`. The step label `"parsing_pdf"` stays so STORY-20's polling contract is unchanged.

### In-memory data handoff between steps (NEW)
```python
# SOURCE: backend/app/workers/tasks.py:57-67 (placeholder block)
self.update_state(state="PROGRESS", meta={"step": "parsing_pdf", ...})
time.sleep(0.01)
self.update_state(state="PROGRESS", meta={"step": "captioning", ...})
time.sleep(0.01)
```
Replace with a module-level `_parse_cache: dict[str, ParseResult] = {}` populated in the `parsing_pdf` step and consumed in `captioning`/`embedding`. Cleared in `finally` to prevent leaks across task invocations.

### Test fixture for `Document` rows (mirror existing)
```python
# SOURCE: backend/tests/test_process_pdf.py:30-46
@pytest.fixture
def make_document(sync_db_session):
    def _make(github_id: str = "u-1", status: str = "queued") -> Document:
        user = User(github_id=github_id, email=f"{github_id}@e.com", name="T")
        ...
        doc = Document(user_id=user.id, filename="t.pdf", page_count=2, status=status, minio_path=...)
        ...
        return doc
```
Reuse this fixture; add a new `tiny_pdf_bytes()` fixture that returns a real 1-page PDF generated via `reportlab` or hard-coded bytes (test-only dep).

### Per-test FastAPI test app pattern (not needed here)
The parser is a pure service; no router test. Tests directly call `docling_parser.parse()`.

### No comments / AGENTS.md convention
All new files: no docstrings on internal helpers, no inline `#` comments. Intent lives in names.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/docling_parser.py` | CREATE | `DoclingParser` class, `ParseResult` / `ExtractedImage` Pydantic models, `DoclingParseError`. Method `parse(pdf_path: Path) -> ParseResult` returns markdown + image list. |
| `backend/app/workers/tasks.py` | UPDATE | Replace `parsing_pdf` placeholder with real parse. Add module-level `_parse_cache`. Inject parsed result into `captioning`/`embedding` steps via the cache. Clear cache in `finally`. |
| `backend/tests/conftest.py` | UPDATE (additive) | `tiny_pdf_bytes()` fixture (1-page valid PDF bytes). `tmp_pdf_path` fixture (writes bytes to `tmp_path/t.pdf` and returns `Path`). `minio_pdf_download` fixture (mocks `minio_service.get_object` or `fget_object`). |
| `backend/tests/test_docling_parser.py` | CREATE | 5 test classes: TestParseReturnsMarkdown, TestParseExtractsImages, TestParsePreservesPageNumbers, TestParseCorruptPdf, TestParseMissingFile. ~10 cases. |
| `backend/tests/test_process_pdf.py` | UPDATE (additive) | New `TestParsingPdf::test_calls_docling_parser` + `TestParsingPdf::test_populates_parse_cache` + `TestParsingPdf::test_corrupt_pdf_marks_failed`. |
| `backend/requirements.txt` | UPDATE (additive) | `reportlab>=4.0.0` as a test/dev dep used by the fixture (not a runtime dep). Or alternatively use a tiny hand-crafted PDF byte string (no new dep). |
| `backend/app/services/__init__.py` | (no change) | Service-level singletons are imported directly via `from app.services.docling_parser import docling_parser`. |

---

## Detailed Design

### `ParseResult` & `ExtractedImage` models
```python
class ExtractedImage(BaseModel):
    page_number: int
    image_index: int        # 0-based index within page
    local_path: str         # absolute path in tmpdir; consumed by STORY-13
    width: int
    height: int

class ParseResult(BaseModel):
    page_count: int
    markdown: str
    images: list[ExtractedImage]
```

### `DoclingParser.parse` method
1. Read PDF from the given `Path` (downloaded from MinIO by `process_pdf` in a temp dir).
2. Build `DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=PdfPipelineOptions(generate_picture_images=True, generate_page_images=False))})`.
3. Call `converter.convert(source=pdf_path, raises_on_error=False)` (don't raise on partial failures; we want to capture errors into `ParseResult`).
4. Check `result.status == ConversionStatus.SUCCESS`; if not, raise `DoclingParseError(f"Docling conversion status: {result.status}")`.
5. Extract markdown: `result.document.export_to_markdown(image_mode=ImageRefMode.PLACEHOLDER)`. PLACEHOLDER is preferred over EMBEDDED because it produces smaller output and the downstream steps will read `images[]` separately.
6. Extract images: iterate `result.document.pictures` (a flat list). For each, get page number from `picture.prov[0].page_no` (1-based), get the PIL image via `picture.get_image(result.document)`, save as PNG to a per-task `tmp_path/images/page_{p}_{i}.png`, build `ExtractedImage`.
7. Return `ParseResult(page_count=len(result.document.pages), markdown=md, images=images)`.

### `process_pdf` integration
```python
# backend/app/workers/tasks.py
import shutil
import tempfile
from pathlib import Path

from app.services.docling_parser import DoclingParseError, docling_parser, ParseResult

_parse_cache: dict[str, ParseResult] = {}


def _download_pdf_to_temp(bucket: str, object_path: str, workdir: Path) -> Path:
    client = minio_service._ensure_connected()
    target = workdir / "input.pdf"
    client.fget_object(bucket_name=bucket, object_name=object_path, file_path=str(target))
    return target


# In process_pdf body, replace the parsing_pdf step:
with tempfile.TemporaryDirectory() as tmp:
    workdir = Path(tmp)
    pdf_path = _download_pdf_to_temp(
        settings.minio_bucket_temp,
        doc.minio_path,
        workdir,
    )
    self.update_state(state="PROGRESS", meta={"step": "parsing_pdf", "current": 2, "total": 5, "page_count": doc.page_count})
    parse_result = docling_parser.parse(pdf_path)
    _parse_cache[str(document_id)] = parse_result

# captioning and embedding steps read from _parse_cache
# finally block clears _parse_cache
```

The `Document` row needs to be re-fetched at the start of `parsing_pdf` to get `minio_path` and `user_id` (we currently only have `id` from the task arg). Update Task 2 below accordingly.

### Retry behavior
Docling errors are NOT added to `autoretry_for`. The plan's recommended approach: a corrupt PDF raises `DoclingParseError` (subclass of `Exception`), which the existing `except Exception` clause in `process_pdf` catches → marks `Document.status="failed"` → emits Langfuse error event → re-raises. No transient retries for Docling.

---

## Tasks

### Task 1: Add `reportlab` test dep (or use hard-coded PDF bytes)
- **File**: `backend/requirements.txt` (or no change if hard-coding)
- **Action**: UPDATE (additive) — `reportlab>=4.0.0` under a `# Testing` comment block
- **Why**: Generating a real 1-page PDF in tests avoids mocking Docling internals
- **Alternative**: Hard-code a ~600-byte minimal PDF byte string as a module constant in `tests/conftest.py` — preferred since it avoids a new dep. Use a known-good PDF like `b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/Resources<</XObject<</Im0 4 0 R>>>>/MediaBox[0 0 612 792]/Contents 5 0 R>>endobj\n4 0 obj<</Type/XObject/Subtype/Image/Width 10/Height 10/ColorSpace/DeviceRGB/BitsPerComponent 8/Length 300>>stream\n..."` (PIL-generated PNG base64-encoded inside an XObject image)
- **Decision**: Use hard-coded bytes — no new dep, fewer install issues
- **Validate**: `cd backend && pytest tests/test_docling_parser.py::TestParseCorruptPdf -v` (skipped if not yet created)

### Task 2: Refactor `process_pdf` to fetch `Document` row at start
- **File**: `backend/app/workers/tasks.py`
- **Action**: UPDATE
- **Why**: Current task body only takes `document_id: str`. We need `minio_path`, `user_id`, `page_count` for the parse step.
- **Implement**: At the top of the `with Session(engine) as session:` block (before the first `update_state`), do:
  ```python
  doc = session.get(Document, uuid.UUID(document_id))
  if doc is None:
      raise ValueError(f"Document {document_id} not found")
  ```
  Then change `update(Document).where(Document.id == ...)` calls to `update(Document).where(Document.id == doc.id)` (and use `doc.status = "..."` pattern for the in-place updates to keep `session.add` clean).
- **Validate**: existing `test_process_pdf.py` still passes (`make_document` fixture creates the row before the task runs)

### Task 3: Create `DoclingParser` service
- **File**: `backend/app/services/docling_parser.py`
- **Action**: CREATE
- **Implement**:
  ```python
  from pathlib import Path
  from pydantic import BaseModel
  from docling.datamodel.base_models import ConversionStatus, InputFormat
  from docling.datamodel.pipeline_options import PdfPipelineOptions
  from docling.document_converter import DocumentConverter, PdfFormatOption
  from docling_core.types.doc import ImageRefMode, PictureItem


  class DoclingParseError(Exception):
      def __init__(self, message: str) -> None:
          super().__init__(message)
          self.message = message


  class ExtractedImage(BaseModel):
      page_number: int
      image_index: int
      local_path: str
      width: int
      height: int


  class ParseResult(BaseModel):
      page_count: int
      markdown: str
      images: list[ExtractedImage]


  class DoclingParser:
      def __init__(self) -> None:
          self._converter: DocumentConverter | None = None

      def _get_converter(self) -> DocumentConverter:
          if self._converter is None:
              pipeline = PdfPipelineOptions()
              pipeline.generate_picture_images = True
              pipeline.generate_page_images = False
              self._converter = DocumentConverter(
                  format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline)}
              )
          return self._converter

      def parse(self, pdf_path: Path) -> ParseResult:
          converter = self._get_converter()
          result = converter.convert(source=pdf_path, raises_on_error=False)
          if result.status != ConversionStatus.SUCCESS:
              raise DoclingParseError(f"Docling conversion status: {result.status}")
          markdown = result.document.export_to_markdown(image_mode=ImageRefMode.PLACEHOLDER)
          images: list[ExtractedImage] = []
          out_dir = pdf_path.parent / "images"
          out_dir.mkdir(parents=True, exist_ok=True)
          for i, picture in enumerate(result.document.pictures):
              if not isinstance(picture, PictureItem):
                  continue
              if not picture.prov:
                  continue
              page_no = picture.prov[0].page_no
              pil_image = picture.get_image(result.document)
              if pil_image is None:
                  continue
              local = out_dir / f"page_{page_no}_{i}.png"
              pil_image.save(str(local), format="PNG")
              images.append(
                  ExtractedImage(
                      page_number=page_no,
                      image_index=i,
                      local_path=str(local),
                      width=pil_image.width,
                      height=pil_image.height,
                  )
              )
          return ParseResult(
              page_count=len(result.document.pages),
              markdown=markdown,
              images=images,
          )


  docling_parser = DoclingParser()
  ```
- **Validate**: `cd backend && python -c "from app.services.docling_parser import docling_parser, ParseResult, ExtractedImage, DoclingParseError; print('ok')"`

### Task 4: Wire `parse` into `process_pdf`
- **File**: `backend/app/workers/tasks.py`
- **Action**: UPDATE
- **Implement**:
  - Import: `import shutil`, `import tempfile`, `from pathlib import Path`, `from app.services.docling_parser import docling_parser`, `from app.services.minio_service import minio_service`, `from app.config import settings`
  - Add module-level `_parse_cache: dict[str, ParseResult] = {}`
  - Add helper `_download_pdf_to_temp(bucket, object_path, dest_dir) -> Path` that uses `minio_service._ensure_connected().fget_object(...)`
  - Inside `process_pdf` body, between the "parsing" and "captioning" steps:
    ```python
    workdir = Path(tempfile.mkdtemp(prefix=f"docling_{document_id}_"))
    try:
        pdf_path = _download_pdf_to_temp(
            settings.minio_bucket_temp,
            doc.minio_path,
            workdir,
        )
        self.update_state(
            state="PROGRESS",
            meta={"step": "parsing_pdf", "current": 2, "total": 5, "page_count": doc.page_count},
        )
        parse_result = docling_parser.parse(pdf_path)
        _parse_cache[str(document_id)] = parse_result
    finally:
        if workdir.exists():
            shutil.rmtree(workdir, ignore_errors=True)
    ```
  - In the outer `finally` (after `engine.dispose()`), add: `_parse_cache.pop(str(document_id), None)`
  - Add a new exception handler for `DoclingParseError` in the existing `except Exception` block (it's a subclass so it's already caught; no change needed unless we want specific metadata in the Langfuse event)
- **Validate**: `cd backend && pytest tests/test_process_pdf.py -v -m "not slow"`

### Task 5: Test fixtures
- **File**: `backend/tests/conftest.py`
- **Action**: UPDATE (additive)
- **Implement**:
  - `tiny_pdf_bytes()` fixture: returns a base64-decoded valid 1-page PDF with 1 embedded image, generated programmatically. Concretely: use `pdf_validator.validate()` with the bytes to confirm it's a valid 1-page PDF with 1 image. Keep the byte string short (<2KB).
  - `tmp_pdf_path(tmp_path, tiny_pdf_bytes)` fixture: writes the bytes to `tmp_path/input.pdf` and returns the `Path`.
  - `mock_minio_fget_object(monkeypatch)` fixture: patches `minio_service._ensure_connected().fget_object` to write the test PDF bytes to the requested file path (simulates download).
- **Validate**: `cd backend && pytest tests/test_docling_parser.py -v` (after Task 6)

### Task 6: `test_docling_parser.py`
- **File**: `backend/tests/test_docling_parser.py`
- **Action**: CREATE
- **Implement** (5 classes, ~10 cases):
  - `TestParseReturnsMarkdown::test_returns_non_empty_markdown` — uses `tmp_pdf_path`, calls `parse`, asserts `result.markdown != ""` and `result.page_count == 1`
  - `TestParseReturnsMarkdown::test_page_count_matches_pdf`
  - `TestParseExtractsImages::test_finds_embedded_image` — asserts `len(result.images) >= 1`, image has positive `width`/`height`, `local_path` exists on disk
  - `TestParseExtractsImages::test_image_page_number_is_positive` — asserts all `image.page_number >= 1`
  - `TestParsePreservesPageNumbers::test_multipage_pdf_page_numbers_in_range` — uses a 2-page PDF (extend `tiny_pdf_bytes` fixture or add `multipage_pdf_bytes`)
  - `TestParseCorruptPdf::test_corrupt_bytes_raises_parse_error` — write `b"not a pdf"` to a file, assert `DoclingParseError` raised
  - `TestParseCorruptPdf::test_truncated_pdf_raises_parse_error` — write first 50 bytes of a valid PDF, assert raises
  - `TestParseMissingFile::test_nonexistent_path_raises_parse_error` — point to `tmp_path/does_not_exist.pdf`, assert raises
  - `TestParseOutputDir::test_images_saved_as_png` — assert all `local_path` end with `.png` and file size > 0
  - `TestParseContract::test_result_is_parse_result_instance` — type check
  - **Marker**: gate with `@pytest.mark.slow` if Docling model download is triggered. Real Docling does download ML models on first convert; mark the whole class `@pytest.mark.slow` to be safe.
- **Validate**: `cd backend && pytest tests/test_docling_parser.py -v -m "not slow"`

### Task 7: Extend `test_process_pdf.py` for parsing step
- **File**: `backend/tests/test_process_pdf.py`
- **Action**: UPDATE (additive)
- **Implement** (1 new class, 3 cases):
  - `TestParsingPdf::test_calls_docling_parser` — patch `docling_parser.parse` to return a fake `ParseResult(page_count=2, markdown="# x", images=[])`, run the task, assert `parse` was called with a `Path` argument
  - `TestParsingPdf::test_populates_parse_cache` — same setup; after task runs, assert `_parse_cache[str(doc.id)]` is set and has the fake markdown
  - `TestParsingPdf::test_corrupt_pdf_marks_failed` — patch `docling_parser.parse` to raise `DoclingParseError("boom")`, run task with `pytest.raises(DoclingParseError)`, assert `Document.status == "failed"`
- **Note**: All three cases need a mocked `minio_service.fget_object` (since the real task body tries to download). Add a fixture or use `monkeypatch` inline.
- **Validate**: `cd backend && pytest tests/test_process_pdf.py::TestParsingPdf -v`

### Task 8: Decision log postmortem
- **File**: `.agents/decisions/story-12-docling-pdf-parser.md`
- **Action**: CREATE (after implementation, per team convention)
- **Implement**: Sections 1-6 mirroring story-11's structure: summary, key decisions, errors, workarounds, what went right/wrong, lessons learned

---

## Validation

```bash
# Import smoke
cd backend && python -c "
from app.services.docling_parser import docling_parser, ParseResult, ExtractedImage, DoclingParseError
from app.workers.tasks import process_pdf, _parse_cache
print('parser:', docling_parser)
print('cache type:', type(_parse_cache).__name__)
print('task:', process_pdf.name)
"

# Existing test suite (regression check)
cd backend && pytest tests/test_process_pdf.py tests/test_celery_worker.py tests/test_health_router.py -v -m "not slow"

# New test files
cd backend && pytest tests/test_docling_parser.py -v -m "not slow"

# Full test suite (target: 89 existing + ~13 new = ~102)
cd backend && pytest -v -m "not slow"

# End-to-end smoke (no real Docling call, but verifies imports and wiring)
cd backend && python -c "
from app.workers.tasks import process_pdf
print('task signature:', process_pdf.name, 'max_retries:', process_pdf.max_retries)
"
```

---

## Acceptance Criteria

- [ ] `docling_parser.parse(pdf_path)` returns `ParseResult` with non-empty `markdown` and a list of `ExtractedImage` for a valid 1-page PDF
- [ ] All extracted images have `page_number >= 1` matching their position in the source PDF
- [ ] Corrupt PDF bytes raise `DoclingParseError`; truncated PDFs raise `DoclingParseError`
- [ ] Missing file path raises `DoclingParseError`
- [ ] Extracted images are written to `pdf_path.parent / "images/"` as PNG with positive dimensions
- [ ] `process_pdf` calls `docling_parser.parse` for the document's MinIO path
- [ ] Parse result is stored in `_parse_cache[str(document_id)]` for downstream steps (STORY-13/14)
- [ ] `_parse_cache` entry is removed in `process_pdf`'s `finally` block
- [ ] Corrupt-PDF failure during parsing marks `Document.status="failed"` and emits a Langfuse error event
- [ ] No new top-level runtime deps; `docling` already in `requirements.txt:24`
- [ ] No comments / no docstrings in any new file
- [ ] All 89 existing tests still pass; ~13 new tests added; full suite ≥ 102 passing (default run, excluding slow)

---

## Key Design Decisions

1. **In-memory `_parse_cache` instead of DB persistence.** Avoids Alembic migration scope for this story. STORY-13/14 run in the same `process_pdf` task so the cache is alive when they need it. Cleaned in `finally` to prevent memory bloat across worker restarts.
2. **Default `StandardPdfPipeline`, no `hi_res`.** VPS has 5GB RAM cap and no GPU. The default pipeline handles 10-page manuals with embedded images in ~1-2 minutes (acceptable per the 5-min PRD target). ML model artifacts would consume hundreds of MB and add 30-60s of first-run latency.
3. **Docling errors are NOT auto-retried.** `DoclingParseError` is a subclass of `Exception`, so the existing `except Exception → status="failed"` path catches it. A "corrupted PDF" should fail fast and tell the user to re-upload, not silently retry 3 times.
4. **Per-task `tempfile.TemporaryDirectory()` for input + extracted images.** Cleaned in `finally` so the worker doesn't fill `/tmp` over time. Each `process_pdf` invocation gets its own working dir keyed by task ID.
5. **Images stay on local disk, not MinIO yet.** STORY-13 will read the local paths, generate captions, then upload the PNG + caption to MinIO. STORY-12's job is just to extract; persistence is layered on top.
6. **Lazy `DocumentConverter` initialization.** `_get_converter()` builds the converter on first use. This defers model loading to first parse and keeps the module import fast for the FastAPI process (where the parser is never invoked).
7. **`generate_page_images=False`.** We don't need full-page renders — only extracted `PictureItem`s. Saves memory and time on multi-page PDFs.
8. **`raises_on_error=False` on `convert()`.** Lets us inspect `result.status` and emit a structured `DoclingParseError` with the actual status string (`PARTIAL_SUCCESS` etc.) instead of an opaque SDK exception.
9. **`ImageRefMode.PLACEHOLDER` for markdown export.** The exported markdown contains `<!-- image -->` placeholders instead of embedded base64 — matches the downstream flow (separate image embedding, no duplication).
10. **Hard-coded test PDF bytes instead of `reportlab` dep.** Avoids adding a new dependency for a single fixture. The byte string is small (<2KB), can be inspected, and tests the real Docling path on a real PDF.
11. **`doc.minio_path` and `doc.page_count` come from a fresh `session.get(Document, ...)`** at the top of `process_pdf`. Current code does `update().where().values()` which doesn't load the row. Adding a `session.get(...)` is a minor change to the existing session lifecycle.
12. **No router changes.** STORY-12 is purely a worker-side change. The `GET /upload/status/{task_id}` polling endpoint (STORY-20) is what the frontend will use to display progress; this story only updates the `update_state` payload (adds `page_count` field).

---

## Risks

| Risk | Mitigation |
|------|------------|
| Docling model download fails in tests | Mark `test_docling_parser.py` with `@pytest.mark.slow`; CI default run skips them. Fast unit tests use mocks. |
| `tempfile.mkdtemp` leaks if `process_pdf` crashes before `finally` | Use `tempfile.TemporaryDirectory()` as a context manager (auto-cleanup) instead of `mkdtemp`+manual `rmtree`. |
| `_parse_cache` grows unbounded across many documents | `finally` block pops the entry; Celery `worker_max_tasks_per_child=50` restarts the worker periodically, fully clearing the dict. |
| `docling` library raises an unexpected exception type (not `DoclingParseError`) | Existing `except Exception` catches everything. The wrapper's `raises_on_error=False` should prevent the SDK's own exceptions, but the outer catch is the safety net. |
| Image extraction is slow for 10-page manuals (memory pressure) | Pipeline generates `picture_images` only (not `page_images`); 10 pages × ~5 images = ~50 PIL saves per doc. Should fit in 2-3 minutes on CPU. |
| `_download_pdf_to_temp` MinIO call from sync context blocks | `minio_service.fget_object` is already sync; the Celery worker is prefork and doesn't have an event loop. No wrap needed. |
| `Document.status` update timing: the `parsing_pdf` step changes status to what? | Keep `status="parsing"` throughout the parse (only the initial transition is `queued → parsing`). Final transition to `completed` happens in step 5. The intermediate `update_state` events go to Celery result backend only. |
| `docling` import is slow on first `from app.workers.tasks import process_pdf` | The parser is imported lazily inside `parse()`; `app.workers.tasks` doesn't trigger Docling initialization. |
| `pytest.raises(DoclingParseError)` doesn't catch wrapped SDK errors | Wrap any `Exception` raised inside `parse()` in `DoclingParseError(str(e))`. Update Task 3 to include `try/except` around the `converter.convert` call. |

---

## Out of Scope (deferred)

- Image upload to MinIO → **STORY-13**
- Image captioning via OpenRouter → **STORY-13**
- Text chunking / embedding / Qdrant upsert → **STORY-14**
- `chat_enabled:{user_id}` Redis flag → **STORY-14**
- Full markdown persistence to DB → post-MVP (current in-memory approach is sufficient for the monolithic `process_pdf` task)
- Hi-res Docling pipeline → post-MVP (VPS memory budget)
- Docling artifact pre-download in Docker image → not needed for default pipeline
- Retry on transient Docling failures → out per Decision 3

---

## Test Plan

| File | Test Class | Cases | Target |
|------|------------|-------|--------|
| `test_docling_parser.py` | `TestParseReturnsMarkdown` | 2 | non-empty markdown, page count matches |
| `test_docling_parser.py` | `TestParseExtractsImages` | 2 | finds image, page number positive |
| `test_docling_parser.py` | `TestParsePreservesPageNumbers` | 1 | multi-page page numbers in range |
| `test_docling_parser.py` | `TestParseCorruptPdf` | 2 | garbage bytes, truncated PDF |
| `test_docling_parser.py` | `TestParseMissingFile` | 1 | nonexistent path |
| `test_docling_parser.py` | `TestParseOutputDir` | 1 | PNG output |
| `test_docling_parser.py` | `TestParseContract` | 1 | type check |
| `test_process_pdf.py` (new) | `TestParsingPdf` | 3 | parser called, cache populated, corrupt→failed |
| **Total new** | | **13** | (incl. 1 slow default; full file `@slow`-marked) |
| **Existing** | | 89 | preserved |
| **Grand total** | | **102** | (default), **102** (with slow) |
