# Plan: Image Captioning Service with OpenRouter (STORY-13)

## Summary

Build a sync `ImageCaptioner` service that calls OpenRouter's `qwen/qwen2.5-vl-72b-instruct` vision model to caption images extracted by `DoclingParser`. Wire it into the `process_pdf` Celery task by replacing the `captioning` placeholder with: (1) per-image upload from local workdir to MinIO `manual-images` bucket, (2) OpenRouter caption generation with 3× internal retry + exponential backoff, and (3) `Image` row insert with the returned caption. Refactor the workdir `rmtree` in `tasks.py` so it outlives the captioning step (a small but necessary deviation from STORY-12). No DB migration, no new dependencies.

## User Story

> As a backend service
> I want to generate descriptive captions for extracted images
> So that they can be embedded as text and retrieved via semantic search (STORY-14)

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | `app/services/image_captioner.py` (new), `app/workers/tasks.py` (replace captioning placeholder), `tests/conftest.py` (add fixtures), `tests/test_image_captioner.py` (new), `tests/test_process_pdf.py` (extend) |
| Jira Issue | STORY-13 |

---

## Patterns to Follow

### Sync service singleton (mirror `MinIOService`)
```python
# SOURCE: backend/app/services/minio_service.py:9-26
class MinIOService:
    def __init__(self) -> None:
        self._client: Minio | None = None
        self._ready: bool = False

    def connect(self) -> None:
        try:
            self._client = Minio(
                endpoint=settings.minio_endpoint,
                access_key=settings.minio_access_key,
                secret_key=settings.minio_secret_key,
                secure=False,
            )
            self._ensure_bucket(settings.minio_bucket_temp)
            self._ensure_bucket(settings.minio_bucket_images)
            self._ready = True
        except S3Error as e:
            raise RuntimeError(f"Failed to connect to MinIO: {e}") from e
```

### Exception with `.message` (mirror `DoclingParseError`, no HTTP status code)
```python
# SOURCE: backend/app/services/docling_parser.py:6-9
class DoclingParseError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message
```

### Logging (mirror `langfuse_monitor.py:8`)
```python
# SOURCE: backend/app/services/langfuse_monitor.py:8
logger = logging.getLogger(__name__)
```

### Test fixture pattern: autouse + monkeypatch on the singleton (mirror `test_process_pdf.py`)
```python
# SOURCE: backend/tests/test_process_pdf.py:24-50
@pytest.fixture(autouse=True)
def _mock_minio_and_parser(monkeypatch, tmp_path):
    from app.services.minio_service import minio_service as _svc
    _svc._client = MagicMock()
    _svc._ready = True
    ...
    monkeypatch.setattr(tasks.docling_parser, "parse", _fake_parse)
    yield
    _svc._ready = False
    _svc._client = None
```

### Celery `update_state` progress contract
```python
# SOURCE: backend/app/workers/tasks.py:64-67
self.update_state(
    state="PROGRESS",
    meta={"step": "parsing", "current": 1, "total": 5},
)
```
Replace with `{"step": "captioning_images", "current": 3, "total": 5, "captioned": i+1, "image_count": N}`.

### MinIO upload from sync context
```python
# SOURCE: backend/app/services/minio_service.py:41-48
def upload_file(self, bucket: str, object_path: str, data: bytes, length: int) -> None:
    client = self._ensure_connected()
    client.put_object(
        bucket_name=bucket, object_name=object_path,
        data=BytesIO(data), length=length,
    )
```
Sync MinIO client — direct call from the sync Celery task (no `asyncio.to_thread`).

### Sync `Session` insert pattern
```python
# SOURCE: backend/app/workers/tasks.py:68-69
doc.status = "parsing"
session.commit()
```
In-place mutation + `session.commit()`. Reuse the existing open session in `process_pdf` to add `Image` rows.

### `_parse_cache` contract
```python
# SOURCE: backend/app/workers/tasks.py:23, 88, 127
_parse_cache: dict[str, ParseResult] = {}
...
parse_result = docling_parser.parse(pdf_path)
_parse_cache[str(document_id)] = parse_result
...
finally:
    _parse_cache.pop(str(document_id), None)
```

### Langfuse error event on permanent failure
```python
# SOURCE: backend/app/workers/tasks.py:119-124
langfuse_monitor.record_task_error(
    "process_pdf",
    document_id,
    exc,
    metadata={"status": "failed"},
)
```

### "No comments, no docstrings" rule
**Verified strict**: zero comments / docstrings across all of `backend/app/services/*.py`. STORY-13's new files follow the same convention.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/image_captioner.py` | CREATE | `ImageCaptioner` sync service: `connect`/`disconnect`/`_ensure_connected` + `caption(image_path) -> str` with internal 3× retry + exponential backoff. |
| `backend/app/workers/tasks.py` | UPDATE | (a) Refactor workdir `rmtree` to run after captioning; (b) replace `time.sleep(0.01)` at line 97 with real captioning + MinIO upload + `Image` row insert. |
| `backend/tests/conftest.py` | UPDATE | Add `image_captioner` autouse fixture that stubs `caption()` to return `"caption for {filename}"`. Add `tiny_png_bytes` fixture for tests. |
| `backend/tests/test_image_captioner.py` | CREATE | ~6 tests: happy path, retry-on-transient, permanent-fail-after-3, prompt-build, response-parse, image-encoding. |
| `backend/tests/test_process_pdf.py` | UPDATE | Add `TestCaptioningPdf` class (~3 tests): uploads image to MinIO, inserts `Image` row, marks failed on captioner error. |

**No new dependencies.** `httpx>=0.27.0` is already in `requirements.txt:30` (used only for ASGI test transport so far). `respx` is **not** used — tests will use `unittest.mock.patch` on the `httpx.Client` (sync) following the existing `monkeypatch.setattr(tasks.module, "method", fake)` pattern.

---

## Detailed Design

### `image_captioner.py` shape

```python
import base64
import logging
import mimetypes
import time
from pathlib import Path

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

CAPTION_PROMPT = (
    "Describe this technical diagram in one sentence, "
    "focusing on what it shows and how it relates to the manual."
)
MAX_RETRIES = 3
INITIAL_BACKOFF_SECONDS = 1.0
BACKOFF_FACTOR = 2.0


class ImageCaptionerError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ImageCaptioner:
    def __init__(self) -> None:
        self._client: httpx.Client | None = None
        self._ready: bool = False

    def connect(self) -> None:
        self._client = httpx.Client(
            base_url=settings.openrouter_base_url,
            timeout=httpx.Timeout(60.0, connect=10.0),
        )
        self._ready = True

    def disconnect(self) -> None:
        self._ready = False
        if self._client:
            self._client.close()
            self._client = None

    def _ensure_connected(self) -> httpx.Client:
        if not self._ready or self._client is None:
            raise RuntimeError("Image captioner client not connected")
        return self._client

    def caption(self, image_path: Path | str) -> str:
        path = Path(image_path)
        if not path.exists():
            raise ImageCaptionerError(f"Image file not found: {path}")
        client = self._ensure_connected()
        data_url = self._encode_image_data_url(path)
        payload = self._build_payload(data_url)
        headers = {
            "Authorization": f"Bearer {settings.openrouter_api_key}",
            "Content-Type": "application/json",
        }
        last_exc: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                response = client.post(
                    "/chat/completions",
                    json=payload,
                    headers=headers,
                )
                if response.status_code >= 500 or response.status_code in (408, 429):
                    last_exc = ImageCaptionerError(
                        f"OpenRouter transient error {response.status_code}: {response.text[:200]}"
                    )
                    logger.warning(
                        "OpenRouter transient error on attempt %d/%d (status=%d)",
                        attempt, MAX_RETRIES, response.status_code,
                    )
                else:
                    response.raise_for_status()
                    return self._extract_caption(response.json())
            except httpx.TransportError as exc:
                last_exc = ImageCaptionerError(f"OpenRouter transport error: {exc}")
                logger.warning(
                    "OpenRouter transport error on attempt %d/%d: %s",
                    attempt, MAX_RETRIES, exc,
                )
            if attempt < MAX_RETRIES:
                time.sleep(INITIAL_BACKOFF_SECONDS * (BACKOFF_FACTOR ** (attempt - 1)))
        raise ImageCaptionerError(
            f"OpenRouter captioning failed after {MAX_RETRIES} attempts: {last_exc}"
        )

    @staticmethod
    def _encode_image_data_url(path: Path) -> str:
        mime, _ = mimetypes.guess_type(str(path))
        if mime is None:
            mime = "image/png"
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"

    @staticmethod
    def _build_payload(data_url: str) -> dict:
        return {
            "model": settings.openrouter_model_captioning,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": CAPTION_PROMPT},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }
            ],
        }

    @staticmethod
    def _extract_caption(body: dict) -> str:
        choices = body.get("choices") or []
        if not choices:
            raise ImageCaptionerError("OpenRouter response missing 'choices'")
        message = choices[0].get("message") or {}
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ImageCaptionerError("OpenRouter response missing assistant content")
        return content.strip()


image_captioner = ImageCaptioner()
```

Key design points:
- **Sync `httpx.Client`** (matches Celery prefork context; story's "async HTTP calls" is a soft preference; sync is simpler and correct)
- **Internal retries with backoff** (3×, 1s/2s/4s — meets PRD's "retry up to 3x" + exponential backoff)
- **Transient = 5xx, 408, 429, `httpx.TransportError`**. Other 4xx = permanent failure (raised immediately via `raise_for_status`)
- **Permanent failure** = `ImageCaptionerError` after all 3 attempts
- **Lazy connect**: `caption()` calls `_ensure_connected()`; if not connected, raises `RuntimeError`. The Celery task calls `connect()` once at startup via the `worker_ready` signal.
- **No tenacity**: manual retry loop (no new dep)

### `tasks.py` captioning step (replaces lines 93-97)

```python
self.update_state(
    state="PROGRESS",
    meta={
        "step": "captioning_images",
        "current": 3,
        "total": 5,
        "image_count": len(parse_result.images),
    },
)
for idx, image in enumerate(parse_result.images, start=1):
    image_bytes = Path(image.local_path).read_bytes()
    object_name = (
        f"images/{doc.user_id}/{doc.id}/"
        f"page_{image.page_number}_img_{image.image_index}.png"
    )
    minio_service.upload_file(
        settings.minio_bucket_images,
        object_name,
        image_bytes,
        len(image_bytes),
    )
    caption_text = image_captioner.caption(image.local_path)
    image_row = Image(
        user_id=doc.user_id,
        doc_id=doc.id,
        minio_path=object_name,
        caption=caption_text,
        page_number=image.page_number,
    )
    session.add(image_row)
    session.flush()
    self.update_state(
        state="PROGRESS",
        meta={
            "step": "captioning_images",
            "current": 3,
            "total": 5,
            "image_count": len(parse_result.images),
            "captioned": idx,
        },
    )
session.commit()
```

### Workdir cleanup refactor (necessary deviation from STORY-12)

**Current code (line 71-91)**:
```python
workdir = Path(tempfile.mkdtemp(prefix=f"docling_{document_id}_"))
try:
    pdf_path = _download_pdf_to_temp(...)
    self.update_state(state="PROGRESS", meta={"step": "parsing_pdf", ...})
    parse_result = docling_parser.parse(pdf_path)
    _parse_cache[str(document_id)] = parse_result
finally:
    if workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
```

**Refactor**: hoist the workdir reference and clean it up in the outer `finally`, after captioning + embedding have read whatever they need. Pseudocode:

```python
workdir: Path | None = None
try:
    workdir = Path(tempfile.mkdtemp(prefix=f"docling_{document_id}_"))
    pdf_path = _download_pdf_to_temp(...)
    self.update_state(...)
    parse_result = docling_parser.parse(pdf_path)
    _parse_cache[str(document_id)] = parse_result

    # captioning step (reads parse_result.images[i].local_path inside workdir)
    ...

    # embedding step (STORY-14 — also needs parse_result)
    ...
finally:
    _parse_cache.pop(str(document_id), None)
    if workdir is not None and workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
    engine.dispose()
```

This is a **deviation from STORY-12's plan** (which had the inner `try/finally` for the workdir). The deviation is necessary because STORY-13 needs the workdir to outlive the parsing step. The postmortem (`.agents/decisions/story-13-image-captioner.md`) will document it.

### `image_captioner` lifespan wiring

Wire into the **Celery `worker_ready` / `worker_shutdown` signals** in `app/main.py` (not the FastAPI lifespan), since only the Celery worker calls `caption()`. The FastAPI process never invokes the captioner.

```python
@worker_ready.connect
def _on_worker_ready(sender=None, **kwargs):
    image_captioner.connect()
    logger.info("celery worker ready: %s", sender)


@worker_shutdown.connect
def _on_worker_shutdown(sender=None, **kwargs):
    image_captioner.disconnect()
    logger.info("celery worker shutting down: %s", sender)
```

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Refactor workdir cleanup in `tasks.py`

- **File**: `backend/app/workers/tasks.py`
- **Action**: UPDATE
- **Implement**: Hoist `workdir: Path | None = None` to function scope. Remove the inner `try/finally`. Move `shutil.rmtree(workdir, ignore_errors=True)` into the outer `finally` (next to `_parse_cache.pop` and `engine.dispose()`).
- **Mirror**: `backend/app/workers/tasks.py:71-91` (current inner try/finally → flatten to outer finally)
- **Validate**: `cd backend && pytest tests/test_process_pdf.py -v -m "not slow"` (existing tests still pass; no semantic change yet)

### Task 2: Create `ImageCaptioner` service

- **File**: `backend/app/services/image_captioner.py`
- **Action**: CREATE
- **Implement**: Full service per the detailed design above. Includes `ImageCaptionerError`, `ImageCaptioner` class, `connect`/`disconnect`/`_ensure_connected`/`caption`, `_encode_image_data_url`, `_build_payload`, `_extract_caption` helpers, module-level `image_captioner = ImageCaptioner()`.
- **Mirror**: `backend/app/services/minio_service.py:9-72` (sync singleton skeleton)
- **Validate**: `cd backend && python -c "from app.services.image_captioner import image_captioner, ImageCaptionerError, CAPTION_PROMPT; print('ok')"`

### Task 3: Wire `image_captioner` into Celery worker signals

- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**: Add `image_captioner.connect()` to `_on_worker_ready`; add `image_captioner.disconnect()` to `_on_worker_shutdown`. Add the import.
- **Mirror**: `backend/app/main.py:43-50` (existing signal handlers)
- **Validate**: `cd backend && python -c "from app.main import _on_worker_ready, _on_worker_shutdown; print('ok')"`

### Task 4: Replace captioning placeholder in `process_pdf`

- **File**: `backend/app/workers/tasks.py`
- **Action**: UPDATE
- **Implement**: Replace the `time.sleep(0.01)` at line 97 with the per-image captioning loop. Inside the loop: read bytes, MinIO upload, call `image_captioner.caption()`, insert `Image` row, update progress, commit at the end. Add `from app.db.models import Image` to imports.
- **Mirror**: `backend/app/workers/tasks.py:93-97` (the placeholder block)
- **Validate**: `cd backend && pytest tests/test_process_pdf.py::TestCaptioningPdf -v -m "not slow"` (after Task 5 creates the test class)

### Task 5: Add fixtures to `conftest.py`

- **File**: `backend/tests/conftest.py`
- **Action**: UPDATE (additive)
- **Implement**:
  - `tiny_png_bytes()` fixture: 1×1 transparent PNG via `base64.b64decode(...)`. ~70 bytes.
  - `tmp_image_path(tmp_path, tiny_png_bytes)` fixture: writes bytes to `tmp_path/img.png` and returns the `Path`.
  - `image_captioner` autouse fixture: stubs `image_captioner.caption` to return `"caption for {path.name}"`. Mirrors `_mock_minio_and_parser` pattern in `test_process_pdf.py:24-50`.
  - `mock_httpx_client` fixture: optional, for `test_image_captioner.py` tests that want to exercise the real `caption()` method with mocked `httpx`. Provides a `MagicMock` that mimics the `httpx.Client.post` return value.
- **Mirror**: `backend/tests/conftest.py:20-58` (PDF fixtures), `:213-235` (sync_db_session)
- **Validate**: `cd backend && pytest --collect-only tests/test_image_captioner.py` (after Task 6)

### Task 6: Create `test_image_captioner.py`

- **File**: `backend/tests/test_image_captioner.py`
- **Action**: CREATE
- **Implement** (~6-10 cases across 5 test classes):
  - `TestEncodeImageDataUrl::test_png_returns_data_url` — assert `data:image/png;base64,...` prefix and roundtrip
  - `TestEncodeImageDataUrl::test_jpeg_uses_jpeg_mime` — write a `.jpg` file, assert `data:image/jpeg;base64,...`
  - `TestBuildPayload::test_payload_has_model_and_messages` — assert `payload["model"] == settings.openrouter_model_captioning` and content is `[text, image_url]` blocks
  - `TestExtractCaption::test_extracts_assistant_content` — feed a fake response dict
  - `TestExtractCaption::test_raises_on_missing_choices` — empty/malformed response → `ImageCaptionerError`
  - `TestCaptionRetries::test_retries_3_times_on_5xx` — patch `httpx.Client.post` to return 503 twice then 200; assert 3 calls + correct caption
  - `TestCaptionRetries::test_raises_after_max_retries` — patch to return 503 four times; assert `ImageCaptionerError`
  - `TestCaptionRetries::test_raises_immediately_on_4xx` — patch to return 400; assert single call + `ImageCaptionerError`
  - `TestCaptionRetries::test_retries_on_transport_error` — patch to raise `httpx.ConnectError` twice then succeed
  - `TestCaptionConnectivity::test_raises_when_not_connected` — call `caption()` without `connect()` → `RuntimeError`
  - `TestCaptionConnectivity::test_raises_on_missing_file` — pass a non-existent path → `ImageCaptionerError`
- **Mirror**: `backend/tests/test_pdf_validator.py` (sync service tests), `backend/tests/test_rate_limiter.py` (async with monkeypatch)
- **Validate**: `cd backend && pytest tests/test_image_captioner.py -v` (all pass without network)

### Task 7: Add `TestCaptioningPdf` to `test_process_pdf.py`

- **File**: `backend/tests/test_process_pdf.py`
- **Action**: UPDATE (additive)
- **Implement** (~3-4 cases):
  - `TestCaptioningPdf::test_uploads_image_to_minio` — patch `image_captioner.caption` to return `"fake caption"`; set `parse_result.images = [ExtractedImage(...)]`; run task; assert `minio_service._client.put_object` called with the expected `images/{user_id}/{doc_id}/page_1_img_0.png` path
  - `TestCaptioningPdf::test_inserts_image_row` — same setup; query `Image` rows after task; assert one row with the correct `caption`, `minio_path`, `page_number`
  - `TestCaptioningPdf::test_marks_failed_on_captioner_error` — patch `image_captioner.caption` to raise `ImageCaptionerError("boom")`; run task; assert `Document.status == "failed"` and `langfuse_monitor.record_task_error` called
  - `TestCaptioningPdf::test_reports_captioned_progress` — record `update_state` calls; assert the meta includes `{"captioned": i, "image_count": N}` for each image
- **Mirror**: `backend/tests/test_process_pdf.py:227-285` (existing `TestParsingPdf` class)
- **Validate**: `cd backend && pytest tests/test_process_pdf.py::TestCaptioningPdf -v`

### Task 8: Decision log postmortem

- **File**: `.agents/decisions/story-13-image-captioner.md`
- **Action**: CREATE (after implementation, per team convention)
- **Implement**: Sections 1-6 mirroring story-12's structure. Must document: (1) workdir refactor deviation; (2) sync httpx vs async decision; (3) internal retry vs Celery-level retry decision; (4) Celery signal handler wiring choice; (5) test mocking approach (unittest.mock vs respx).
- **Mirror**: `.agents/decisions/story-12-docling-pdf-parser.md`

---

## Validation

```bash
# Import smoke
cd backend && python -c "
from app.services.image_captioner import image_captioner, ImageCaptionerError, CAPTION_PROMPT
from app.workers.tasks import process_pdf, _parse_cache
from app.db.models import Image
print('captioner:', image_captioner)
print('prompt:', CAPTION_PROMPT[:50])
"

# New file tests
cd backend && pytest tests/test_image_captioner.py -v

# Extended process_pdf tests
cd backend && pytest tests/test_process_pdf.py::TestCaptioningPdf -v -m "not slow"

# Regression: all existing tests still pass
cd backend && pytest -v -m "not slow"

# End-to-end smoke (no real OpenRouter call — captioner is mocked)
cd backend && python -c "
from app.workers.tasks import process_pdf
print('task:', process_pdf.name, 'max_retries:', process_pdf.max_retries)
"
```

---

## Acceptance Criteria

- [ ] `image_captioner.caption(image_path)` returns a 10-50 word descriptive caption for a valid image
- [ ] On transient OpenRouter errors (5xx, 408, 429, network), `caption()` retries up to 3 times with exponential backoff (1s, 2s, 4s)
- [ ] On permanent OpenRouter errors (4xx other than 408/429) or after max retries, `caption()` raises `ImageCaptionerError`
- [ ] `process_pdf` replaces the `captioning` placeholder with real captioning + MinIO upload + `Image` row insert
- [ ] Each `Image` row has the correct `user_id`, `doc_id`, `minio_path` (e.g., `images/{user_id}/{doc_id}/page_{p}_img_{i}.png`), `caption`, `page_number`
- [ ] `process_pdf` reports per-image progress via `update_state(meta={"step": "captioning_images", "captioned": i, "image_count": N, ...})`
- [ ] Captioning failure marks `Document.status="failed"` and emits a Langfuse error event
- [ ] Workdir `rmtree` is deferred to the outer `finally` (after captioning completes) — no premature image deletion
- [ ] No new top-level runtime deps; `httpx` already in `requirements.txt:30`
- [ ] No comments / no docstrings in any new file
- [ ] All ~90 existing tests still pass; ~10-14 new tests added; full suite ≥ 100 passing (default run, excluding slow)

---

## Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| Workdir rmtree deleted images before captioning in STORY-12 code | Task 1 refactors cleanup to outer `finally`. Documented in decision log. |
| OpenRouter rate limits during 3× retry | `httpx.Timeout(60s)` per call; backoff is 1s/2s/4s; total max ~70s for 3 attempts. Within 600s task time limit. |
| `httpx.Client` connection reuse across Celery prefork worker | One client per worker process. `connect()` is called in `worker_ready` signal (one time at boot). `disconnect()` in `worker_shutdown`. |
| Celery `worker_max_tasks_per_child=50` recycles workers | Worker shutdown fires the signal → `disconnect()` closes the client. New worker process gets a fresh client via `worker_ready`. |
| Caption response has empty `content` (model declined) | `_extract_caption` raises `ImageCaptionerError` → permanent failure for that image. Per-image retry would not help (deterministic refusal). |
| Image bytes bloat the `_parse_cache` if we add them to `ExtractedImage` | We do NOT add bytes to the cache. Captioning reads from `local_path` while the workdir is alive. |
| Sync `httpx.Client` blocks the Celery worker (which is already prefork concurrency=1) | Celery is already concurrency=1; the worker is the only consumer. Sync is correct. |
| `httpx.Client` not closed on worker crash (signal not fired) | `os._exit` on crash → Python GC closes the client. Acceptable. |

---

## Open Decisions (need confirmation before implementing)

1. **Workdir refactor (Task 1)**: Moving `shutil.rmtree` from the inner `try/finally` (line 89-91) to the outer `finally`. Small but necessary deviation from STORY-12's design.
2. **Sync vs async httpx**: Going with **sync `httpx.Client`** because the Celery task is sync. The story text says "async HTTP calls" but in this context sync is simpler and correct.
3. **Retry scope**: **Internal retries inside `caption()`** (3× per image, with backoff). If all 3 fail, `ImageCaptionerError` propagates to `process_pdf`'s `except Exception` → marks doc `failed` (no Celery-level retry). **Fail-fast on any image error** (one bad image fails the whole doc).
4. **Lifespan wiring**: `image_captioner.connect()/disconnect()` into the **Celery `worker_ready` / `worker_shutdown` signals** (not the FastAPI lifespan), since only the Celery worker calls `caption()`.
5. **Test mocking approach**: `unittest.mock.patch` on `image_captioner.caption` (in `test_process_pdf.py`) and on `httpx.Client.post` (in `test_image_captioner.py`). **No new test deps** (no `respx`).
6. **Image MIME detection**: `mimetypes.guess_type()` (stdlib) with `image/png` as fallback. The extracted images are always `.png` from `docling_parser`, but this is defensive.

---

## Out of Scope (deferred)

- Text chunking / embedding / Qdrant upsert → **STORY-14**
- OpenRouter streaming for chat answers → **STORY-17**
- Langfuse tracing for successful caption events → **STORY-23**
- Caption quality metrics / fallback to cached captions → post-MVP
- Per-image failure tolerance (continue on error) → post-MVP
- Retry on transient OpenRouter errors at the Celery task level (we have 3× internal) → out per Decision 3
