# Plan: Text Embedding and Qdrant Upsert (STORY-14)

## Summary

Replace the `embedding` placeholder in `process_pdf` with a real pipeline that (a) chunks the Docling-parsed markdown into ~500-token `TextChunk`s keyed by page number, (b) augments each chunk with any image captions from the same page, (c) batch-embeds both the augmented chunks and the image captions using `sentence-transformers/nomic-embed-text-v1.5` (768-dim, CPU, lazy-loaded), and (d) upserts all points to the Qdrant `manual_chunks` collection with full per-tenant metadata. Requires a small additive change to `DoclingParser` to expose `page_texts: dict[int, str]` so the chunker can preserve page boundaries (decision 1a). A sync `QdrantClient` is owned by the `Embedder` instance and connected/disconnected in the existing Celery `worker_ready` / `worker_shutdown` signals (mirrors `ImageCaptioner` and `MinIOService` lifecycles). No new top-level deps; `sentence-transformers` and `qdrant-client` are already in `requirements.txt`.

## User Story

> As a backend service
> I want to embed text chunks and image captions into Qdrant
> So that semantic retrieval can find relevant content during chat (STORY-15)

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | `app/services/embedder.py` (new), `app/services/docling_parser.py` (additive: expose `page_texts`), `app/workers/tasks.py` (replace embedding placeholder), `app/main.py` (Celery signal wiring), `tests/conftest.py` (add fixtures), `tests/test_embedder.py` (new), `tests/test_process_pdf.py` (extend) |
| Jira Issue | STORY-14 |
| Blocked by | STORY-04 (Qdrant collection), STORY-12 (Docling), STORY-13 (captioning) |
| Blocks | STORY-15 (retrieval), STORY-16 (chat SSE), STORY-20 (upload UI) |

---

## Patterns to Follow

### Service singleton with lifecycle (mirror `ImageCaptioner`, `MinIOService`)
```python
# SOURCE: backend/app/services/image_captioner.py:28-49
class ImageCaptioner:
    def __init__(self) -> None:
        self._client: httpx.Client | None = None
        self._ready: bool = False

    def connect(self) -> None:
        ...
        self._ready = True

    def disconnect(self) -> None:
        self._ready = False
        ...
```

### Exception with `.message` (mirror `DoclingParseError`, `ImageCaptionerError`)
```python
# SOURCE: backend/app/services/docling_parser.py:6-9
class DoclingParseError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message
```

### Sync service inside sync Celery task
`process_pdf` is sync (Celery prefork, concurrency=1). All service methods called from it must be sync. No `asyncio.run()`, no `asyncio.to_thread()`.

### Celery signal wiring in `app/main.py` (mirror STORY-13's `image_captioner` pattern)
```python
# SOURCE: backend/app/main.py:44-52
@worker_ready.connect
def _on_worker_ready(sender=None, **kwargs):
    image_captioner.connect()
    logger.info("celery worker ready: %s", sender)


@worker_shutdown.connect
def _on_worker_shutdown(sender=None, **kwargs):
    image_captioner.disconnect()
    logger.info("celery worker shutting down: %s", sender)
```

### Celery `update_state` progress contract
```python
# SOURCE: backend/app/workers/tasks.py:91-99
self.update_state(
    state="PROGRESS",
    meta={
        "step": "captioning_images",
        "current": 3,
        "total": 5,
        "image_count": len(parse_result.images),
    },
)
```
Replace the `embedding` step's `time.sleep(0.01)` with two `update_state` calls: one before the embed pass (`{"step": "embedding", "chunk_count": N, "caption_count": M}`) and one after (`{"step": "embedding", "current": 4, "total": 5, "chunks_embedded": N, "captions_embedded": M}`).

### Module-level constants (mirror `image_captioner.py:13-19`)
```python
# SOURCE: backend/app/services/image_captioner.py:13-19
CAPTION_PROMPT = (...)
MAX_RETRIES = 3
INITIAL_BACKOFF_SECONDS = 1.0
BACKOFF_FACTOR = 2.0
```

### Logger (mirror `image_captioner.py:11`)
```python
# SOURCE: backend/app/services/image_captioner.py:11
logger = logging.getLogger(__name__)
```

### Presigned URL from MinIO (mirror `MinIOService.get_presigned_url`)
```python
# SOURCE: backend/app/services/minio_service.py:50-56
def get_presigned_url(self, bucket: str, object_path: str, expires: int = 900) -> str:
    client = self._ensure_connected()
    return client.presigned_get_object(bucket_name=bucket, object_name=object_path, expires=expires)
```

### Pull caption text from DB after captioning step commits (decision 7)
`Image` rows are inserted and committed during the captioning step. Re-querying them in the embedding step is idempotent across retries and works if the task is partially retried.

### Test fixture pattern: non-autouse stubs in `conftest.py`, opt-in by test class
```python
# SOURCE: backend/tests/conftest.py (STORY-13's `mock_image_captioner` pattern)
@pytest.fixture
def mock_image_captioner(monkeypatch):
    from app.services import image_captioner as cap_module
    monkeypatch.setattr(cap_module.image_captioner, "caption", lambda p: f"caption for {Path(p).name}")
    yield
```

### Sync DB session to re-query `Image` rows
```python
# SOURCE: backend/app/workers/tasks.py:61-71
with Session(engine) as session:
    doc = session.get(Document, uuid.UUID(document_id))
    if doc is None:
        raise ValueError(f"Document {document_id} not found")
```
Reuse the same `Session` (it's still open in scope at the embedding step) to query `Image` rows by `doc_id`.

### "No comments, no docstrings" rule
**Verified strict**: zero comments / docstrings across `backend/app/services/*.py`. STORY-14's new file follows the same convention. Test class and method names carry intent.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/embedder.py` | CREATE | `Embedder` sync service: `connect` / `disconnect` / `_ensure_connected`, `chunk_markdown`, `augment_text_with_captions`, `embed_texts`, `build_text_point`, `build_caption_point`, `upsert_points`, `point_id`. Owns a sync `QdrantClient` and lazy-loaded `SentenceTransformer`. |
| `backend/app/services/docling_parser.py` | UPDATE (additive) | Add `page_texts: dict[int, str]` to `ParseResult`. Populate in `parse()` by iterating `result.document.pages.items()` and calling each page's `export_to_markdown(image_mode=ImageRefMode.PLACEHOLDER)`. |
| `backend/app/workers/tasks.py` | UPDATE | Replace the `embedding` placeholder block (`self.update_state(... "embedding" ...)` + `time.sleep(0.01)`) with the real chunk → augment → embed → upsert loop. Add `from app.services.embedder import embedder` to imports. |
| `backend/app/main.py` | UPDATE | Import `embedder`. Add `embedder.connect()` to `_on_worker_ready` and `embedder.disconnect()` to `_on_worker_shutdown`. |
| `backend/tests/conftest.py` | UPDATE (additive) | `mock_embedder_model` (stub `SentenceTransformer` with deterministic 768d unit vectors), `mock_qdrant_upsert` (stub sync `QdrantClient`, capture `upsert` calls), `tiny_chapter_markdown` (3-page markdown fixture). |
| `backend/tests/test_embedder.py` | CREATE | ~16 unit tests across 6 test classes (chunking, augmentation, point ID, embedding, upsert, lifecycle). |
| `backend/tests/test_process_pdf.py` | UPDATE (additive) | New `TestEmbeddingPdf` class (~5 tests). Extend the existing file-local autouse `_mock_minio_and_parser` to stub `embedder` for non-embedding tests. |
| `.agents/decisions/story-14-text-embedding-qdrant-upsert.md` | CREATE (after implementation, per team convention) | Postmortem. Mirrors `.agents/decisions/story-13-image-captioner.md` structure. |

**No new dependencies.** `sentence-transformers>=3.2.0` (line 27) and `qdrant-client>=1.12.0` (line 17) are already in `requirements.txt`.

---

## Detailed Design

### `embedder.py` shape

```python
import hashlib
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

from app.config import settings

logger = logging.getLogger(__name__)

EMBEDDING_PREFIX_DOCUMENT = "search_document: "
EMBEDDING_PREFIX_QUERY = "search_query: "
MAX_CHUNK_TOKENS = 500
CHUNK_OVERLAP_TOKENS = 50
MAX_CHARS_PER_CHUNK = MAX_CHUNK_TOKENS * 4
CHUNK_OVERLAP_CHARS = CHUNK_OVERLAP_TOKENS * 4
EMBED_BATCH_SIZE = 32
EMBEDDING_DIM = 768
POINT_ID_NAMESPACE = uuid.UUID("00000000-0000-0000-0000-000000000014")


class EmbedderError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class TextChunk:
    text: str
    page_number: int


class Embedder:
    def __init__(self) -> None:
        self._model: SentenceTransformer | None = None
        self._qdrant: QdrantClient | None = None
        self._ready: bool = False

    def connect(self) -> None:
        try:
            self._model = SentenceTransformer(
                settings.embedding_model,
                device="cpu",
            )
        except Exception as exc:
            raise EmbedderError(
                f"Failed to load embedding model {settings.embedding_model}: {exc}"
            ) from exc
        try:
            self._qdrant = QdrantClient(url=settings.qdrant_url)
            self._qdrant.get_collections()
        except Exception as exc:
            raise EmbedderError(f"Failed to connect to Qdrant: {exc}") from exc
        self._ready = True

    def disconnect(self) -> None:
        self._ready = False
        self._model = None
        if self._qdrant is not None:
            try:
                self._qdrant.close()
            except Exception:
                logger.warning("Qdrant client close failed during disconnect", exc_info=True)
            self._qdrant = None

    def _ensure_connected(self) -> tuple[SentenceTransformer, QdrantClient]:
        if not self._ready or self._model is None or self._qdrant is None:
            raise EmbedderError("Embedder not connected")
        return self._model, self._qdrant

    def chunk_markdown(self, page_texts: dict[int, str]) -> list[TextChunk]:
        chunks: list[TextChunk] = []
        for page_no in sorted(page_texts.keys()):
            text = page_texts[page_no] or ""
            if not text.strip():
                continue
            for section in self._split_by_headings(text):
                section = section.strip()
                if not section:
                    continue
                if len(section) <= MAX_CHARS_PER_CHUNK:
                    if len(section) >= 10:
                        chunks.append(TextChunk(text=section, page_number=page_no))
                else:
                    for window in self._char_window(section, MAX_CHARS_PER_CHUNK, CHUNK_OVERLAP_CHARS):
                        if len(window) >= 10:
                            chunks.append(TextChunk(text=window, page_number=page_no))
        return chunks

    @staticmethod
    def _split_by_headings(text: str) -> list[str]:
        sections: list[str] = []
        current: list[str] = []
        for line in text.splitlines():
            if line.startswith("## ") or line.startswith("### "):
                if current:
                    sections.append("\n".join(current))
                current = [line]
            else:
                current.append(line)
        if current:
            sections.append("\n".join(current))
        return sections

    @staticmethod
    def _char_window(text: str, size: int, overlap: int) -> list[str]:
        if size <= 0:
            return [text]
        step = size - overlap
        if step <= 0:
            step = size
        out: list[str] = []
        start = 0
        n = len(text)
        while start < n:
            end = min(start + size, n)
            out.append(text[start:end])
            if end == n:
                break
            start += step
        return out

    def augment_text_with_captions(
        self,
        chunks: list[TextChunk],
        captions_by_page: dict[int, list[str]],
    ) -> list[tuple[TextChunk, str]]:
        pairs: list[tuple[TextChunk, str]] = []
        for chunk in chunks:
            page_captions = [c for c in captions_by_page.get(chunk.page_number, []) if c and c.strip()]
            if not page_captions:
                pairs.append((chunk, chunk.text))
                continue
            figure_lines = "\n".join(f"[Figure: {c.strip()}]" for c in page_captions)
            augmented = f"{chunk.text}\n\n{figure_lines}"
            pairs.append((chunk, augmented))
        return pairs

    def embed_texts(
        self,
        texts: list[str],
        *,
        prefix: str = EMBEDDING_PREFIX_DOCUMENT,
    ) -> list[list[float]]:
        if not texts:
            return []
        model, _ = self._ensure_connected()
        wrapped = [prefix + t for t in texts]
        vectors = model.encode(
            wrapped,
            batch_size=EMBED_BATCH_SIZE,
            normalize_embeddings=True,
            convert_to_numpy=False,
        )
        return [v.tolist() if hasattr(v, "tolist") else list(v) for v in vectors]

    def point_id(self, doc_id: uuid.UUID, type_: str, content_hash: str) -> str:
        name = f"{doc_id}:{type_}:{content_hash}"
        return str(uuid.uuid5(POINT_ID_NAMESPACE, name))

    @staticmethod
    def _hash_content(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def build_text_point(
        self,
        doc_id: uuid.UUID,
        user_id: uuid.UUID,
        chunk: TextChunk,
        vector: list[float],
    ) -> tuple[str, list[float], dict]:
        pid = self.point_id(doc_id, "text", self._hash_content(chunk.text))
        payload = {
            "user_id": str(user_id),
            "doc_id": str(doc_id),
            "type": "text",
            "content": chunk.text,
            "page_number": chunk.page_number,
            "image_url": None,
        }
        return pid, vector, payload

    def build_caption_point(
        self,
        doc_id: uuid.UUID,
        user_id: uuid.UUID,
        minio_path: str,
        caption: str,
        page_number: int,
        vector: list[float],
        presigned_url: str,
    ) -> tuple[str, list[float], dict]:
        pid = self.point_id(doc_id, "image_caption", minio_path)
        payload = {
            "user_id": str(user_id),
            "doc_id": str(doc_id),
            "type": "image_caption",
            "content": caption,
            "page_number": page_number,
            "image_url": presigned_url,
        }
        return pid, vector, payload

    def upsert_points(self, points: list[tuple[str, list[float], dict]]) -> None:
        if not points:
            return
        from qdrant_client.http import models as qmodels

        _, qdrant = self._ensure_connected()
        structs = [
            qmodels.PointStruct(id=pid, vector=vec, payload=payload)
            for pid, vec, payload in points
        ]
        qdrant.upsert(
            collection_name=settings.qdrant_collection,
            points=structs,
            wait=True,
        )


embedder = Embedder()
```

Key design points:
- **Lazy model load** in `connect()`; if the HuggingFace download fails, raise `EmbedderError` so the Celery worker's `worker_ready` signal surfaces a clear error (matches the "fail fast at boot, not at first use" pattern).
- **Page-aware chunker** consumes `page_texts` and tags every `TextChunk` with `page_number`. Splits on `##` and `###` headings (decision 2a in final Q&A) before falling back to a char-window for long sections.
- **Caption augmentation** is a pure transformation: returns `(chunk, augmented_text)` pairs; never mutates `chunk.text` (the Qdrant `content` field is the original, not the augmented text).
- **Embedding prefix** defaults to `"search_document: "` (nomic-embed corpus side). `search_query` is exposed for STORY-15 via the `prefix=` kwarg.
- **Point ID determinism** uses `uuid.uuid5(POINT_ID_NAMESPACE, f"{doc_id}:{type_}:{content_hash|minio_path}")` so re-processing the same doc is idempotent (Qdrant upsert replaces by point ID).
- **Sync Qdrant client** lives on the `Embedder` instance (decision 2a). One client per worker process. Closed in `disconnect()`.
- **Empty-list guards** in `embed_texts` and `upsert_points` so the call sites don't need to special-case zero chunks/captions.

### `docling_parser.py` additive change

```python
class ParseResult(BaseModel):
    page_count: int
    markdown: str
    images: list[ExtractedImage]
    page_texts: dict[int, str] = Field(default_factory=dict)
```

In `parse()`, after the existing markdown export and image loop, populate `page_texts`:
```python
page_texts: dict[int, str] = {}
for page_no, page in result.document.pages.items():
    page_texts[page_no] = page.export_to_markdown(image_mode=ImageRefMode.PLACEHOLDER)
```

Existing fields (`markdown`, `images`, `page_count`) are unchanged. The `markdown` field continues to hold the full-document concatenation (kept for backward compat with any future consumers; STORY-14 only uses `page_texts`). No existing test breaks.

### `process_pdf` integration (replaces lines 134-138)

```python
self.update_state(
    state="PROGRESS",
    meta={"step": "embedding", "current": 4, "total": 5},
)
chunks = embedder.chunk_markdown(parse_result.page_texts)

image_rows = (
    session.query(Image)
    .filter(Image.doc_id == doc.id)
    .order_by(Image.page_number, Image.id)
    .all()
)
captions_by_page: dict[int, list[str]] = {}
for row in image_rows:
    if row.caption and row.caption.strip():
        captions_by_page.setdefault(row.page_number, []).append(row.caption)

pairs = embedder.augment_text_with_captions(chunks, captions_by_page)

self.update_state(
    state="PROGRESS",
    meta={
        "step": "embedding",
        "current": 4,
        "total": 5,
        "chunk_count": len(pairs),
        "caption_count": len(image_rows),
    },
)

points: list[tuple[str, list[float], dict]] = []
if pairs:
    embedding_inputs = [inp for _chunk, inp in pairs]
    vectors = embedder.embed_texts(embedding_inputs)
    for (chunk, _inp), vec in zip(pairs, vectors):
        points.append(
            embedder.build_text_point(doc.id, doc.user_id, chunk, vec)
        )

for row in image_rows:
    if not row.caption or not row.caption.strip():
        continue
    vec = embedder.embed_texts([row.caption])[0]
    presigned = minio_service.get_presigned_url(
        settings.minio_bucket_images, row.minio_path
    )
    points.append(
        embedder.build_caption_point(
            doc.id, doc.user_id, row.minio_path, row.caption, row.page_number, vec, presigned
        )
    )

embedder.upsert_points(points)

self.update_state(
    state="PROGRESS",
    meta={
        "step": "embedding",
        "current": 4,
        "total": 5,
        "chunks_embedded": len(pairs),
        "captions_embedded": len(image_rows),
    },
)

doc.status = "completed"
session.commit()
```

Key behavioral details:
- **Caption rows with empty `caption`** are skipped (decision Q5a) — same defensive logic as `ImageCaptioner._extract_caption`.
- **Text vectors are computed from the augmented input** (chunk + figure block). The Qdrant `content` field stores the original chunk so citation/display is clean.
- **Caption vectors are computed from the raw caption string** (no augmentation). The payload `content` is the caption.
- **Presigned URLs are 15-min TTL** at processing time. **Known issue** — see "Deferred to STORY-15" below. Out of scope to re-sign in this story.
- **`update_state` is called twice** (decision 5a) — once before the embed pass (with `chunk_count` / `caption_count`), once after (with `chunks_embedded` / `captions_embedded`). No per-batch updates.
- **No Celery-level retry added** for embedder/Qdrant failures; the existing `autoretry_for=(S3Error, ConnectionError, OSError)` will retry transient errors. Permanent failures (corrupt embeddings, mismatched dimensions) fall through to the existing `except Exception` handler → `Document.status = "failed"` + Langfuse error event.

### Celery signal wiring (`app/main.py`)

```python
from app.services.embedder import embedder  # add to imports


@worker_ready.connect
def _on_worker_ready(sender=None, **kwargs):
    image_captioner.connect()
    embedder.connect()
    logger.info("celery worker ready: %s", sender)


@worker_shutdown.connect
def _on_worker_shutdown(sender=None, **kwargs):
    image_captioner.disconnect()
    embedder.disconnect()
    logger.info("celery worker shutting down: %s", sender)
```

Mirrors the `image_captioner` pattern exactly. Same caveat applies: signal handlers live in `app/main.py` (the FastAPI module). STORY-13's postmortem flagged this as an unverified-in-live-worker concern. If STORY-14's live E2E reveals the signal doesn't fire, the fallback is to move these handlers into `celery_worker.py` (file the issue, do not preemptively move).

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Additive change to `DoclingParser` — expose `page_texts`

- **File**: `backend/app/services/docling_parser.py`
- **Action**: UPDATE
- **Implement**: Add `page_texts: dict[int, str] = Field(default_factory=dict)` to `ParseResult`. Populate in `parse()` by iterating `result.document.pages.items()` and calling each page's `export_to_markdown(image_mode=ImageRefMode.PLACEHOLDER)`. Include in the return value.
- **Mirror**: `backend/app/services/docling_parser.py:20-23` (model def), `:83-87` (return statement)
- **Validate**: `cd backend && pytest tests/test_docling_parser.py -v` (existing tests still pass; no semantic change to `markdown` / `images` / `page_count`)

### Task 2: Create `Embedder` service

- **File**: `backend/app/services/embedder.py`
- **Action**: CREATE
- **Implement**: Full service per the detailed design above. Includes `EmbedderError`, `TextChunk` dataclass, `Embedder` class, `connect` / `disconnect` / `_ensure_connected` / `chunk_markdown` / `_split_by_headings` / `_char_window` / `augment_text_with_captions` / `embed_texts` / `point_id` / `_hash_content` / `build_text_point` / `build_caption_point` / `upsert_points`, and module-level constants + singleton.
- **Mirror**: `backend/app/services/image_captioner.py:1-136` (sync singleton skeleton, module-level constants, error class shape, logger setup)
- **Validate**: `cd backend && python -c "from app.services.embedder import embedder, EmbedderError, TextChunk, EMBEDDING_PREFIX_DOCUMENT; print('ok')"`

### Task 3: Wire `embedder` into Celery worker signals

- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**: Add `from app.services.embedder import embedder` to imports. Add `embedder.connect()` to `_on_worker_ready`. Add `embedder.disconnect()` to `_on_worker_shutdown`.
- **Mirror**: `backend/app/main.py:44-52` (existing signal handlers)
- **Validate**: `cd backend && python -c "from app.main import _on_worker_ready, _on_worker_shutdown; print('ok')"`

### Task 4: Replace embedding placeholder in `process_pdf`

- **File**: `backend/app/workers/tasks.py`
- **Action**: UPDATE
- **Implement**: Replace the `self.update_state(... "embedding" ...) + time.sleep(0.01)` block (lines 134-138) with the chunk → augment → embed → upsert loop from the detailed design. Add `from app.services.embedder import embedder` to imports.
- **Mirror**: `backend/app/workers/tasks.py:91-99` (the captioning loop's progress reporting pattern)
- **Validate**: `cd backend && pytest tests/test_process_pdf.py::TestEmbeddingPdf -v -m "not slow"` (after Task 7 creates the test class)

### Task 5: Add fixtures to `conftest.py`

- **File**: `backend/tests/conftest.py`
- **Action**: UPDATE (additive)
- **Implement**:
  - `mock_embedder_model(monkeypatch)` — stubs `embedder._model` with a `_FakeModel` whose `encode(...)` returns `[[0.01] * 768 for _ in texts]`. Sets `embedder._ready = True`. Yields the embedder for the test. Restores on teardown.
  - `mock_qdrant_upsert(monkeypatch)` — stubs `embedder._qdrant` with a `MagicMock()`. Sets `embedder._ready = True`. Yields the mock client. Restores on teardown.
  - `tiny_chapter_markdown` — returns a dict `dict[int, str]` with 3 sample pages (one short paragraph, one with `##` / `###` headings, one with a long section that triggers the char-window).
  - `tiny_extracted_image(tmp_path, tiny_png_bytes)` — returns an `ExtractedImage` for a 1×1 PNG written to `tmp_path/page_1_0.png`.
- **Mirror**: `backend/tests/conftest.py` (STORY-13's `tiny_png_bytes`, `mock_image_captioner`, `mock_httpx_post` fixtures)
- **Validate**: `cd backend && pytest --collect-only tests/test_embedder.py` (after Task 6)

### Task 6: Create `test_embedder.py`

- **File**: `backend/tests/test_embedder.py`
- **Action**: CREATE
- **Implement** (~16 cases across 6 test classes):

  **TestChunkMarkdown** (6 tests):
  - `test_empty_input_returns_empty_list` — `chunk_markdown({})` → `[]`
  - `test_splits_by_page` — 3-page input → all chunks tagged with the correct `page_number`
  - `test_preserves_page_numbers` — out-of-order page dict → sorted output
  - `test_splits_by_h2_and_h3_headings` — markdown with `## Section` and `### Subsection` → 3 chunks (one per heading block)
  - `test_long_section_uses_char_window` — single paragraph > 2000 chars → multiple chunks with overlap
  - `test_skips_chunks_shorter_than_10_chars` — heading-only or whitespace-only chunks dropped

  **TestAugmentWithCaptions** (4 tests):
  - `test_no_captions_unchanged` — empty `captions_by_page` → `(chunk, chunk.text)` for each chunk
  - `test_appends_figure_block_per_page` — chunk on page 2, one caption → augmented text contains `[Figure: <caption>]`
  - `test_multiple_captions_same_page_concatenated` — chunk on page 4, two captions → both `[Figure: ...]` lines appended
  - `test_does_not_mutate_original_chunk_text` — chunk.text unchanged after augmentation

  **TestPointId** (3 tests):
  - `test_same_inputs_same_id` — `point_id(doc, "text", hash)` called twice → identical UUID strings
  - `test_different_content_different_id` — different `content_hash` → different IDs
  - `test_text_and_caption_disjoint` — `point_id(doc, "text", x)` ≠ `point_id(doc, "image_caption", x)`

  **TestEmbedTexts** (4 tests):
  - `test_wraps_with_search_document_prefix` — capture model.encode call; assert every input is `prefix + text`
  - `test_returns_768d_vectors` — assert `len(v) == 768` for each returned vector
  - `test_empty_list_returns_empty` — `embed_texts([])` → `[]` without calling the model
  - `test_batch_size_passed_to_model` — `model.encode` called with `batch_size=32`

  **TestUpsertPoints** (4 tests):
  - `test_calls_qdrant_upsert` — capture `qdrant.upsert` call; assert called with collection name and a list of `PointStruct`
  - `test_uses_configured_collection` — `collection_name=settings.qdrant_collection` ("manual_chunks")
  - `test_wait_true` — `upsert(..., wait=True)`
  - `test_empty_list_no_call` — `upsert_points([])` → `qdrant.upsert` not called

  **TestConnectDisconnect** (2 tests):
  - `test_lazy_loads_model` — calling `connect()` instantiates `SentenceTransformer(...)` with the configured model name
  - `test_disconnect_clears_references` — `_model` and `_qdrant` are `None` and `_ready` is `False` after `disconnect()`

- **Mirror**: `backend/tests/test_image_captioner.py` (sync service unit tests), `backend/tests/test_pdf_validator.py` (simple service tests)
- **Validate**: `cd backend && pytest tests/test_embedder.py -v` (all pass without network — model is stubbed via `mock_embedder_model`)

### Task 7: Add `TestEmbeddingPdf` to `test_process_pdf.py`

- **File**: `backend/tests/test_process_pdf.py`
- **Action**: UPDATE (additive)
- **Implement** (~5 cases):
  - `TestEmbeddingPdf::test_chunks_markdown_and_upserts` — set `parse_result.page_texts` to a small fixture; assert `embedder.chunk_markdown` called with that dict, and `embedder.upsert_points` called with a non-empty list
  - `TestEmbeddingPdf::test_text_point_payload_shape` — run task with one chunk; assert the captured text point has `type="text"`, `content=<original chunk>`, `page_number`, `image_url=None`, and the correct `user_id` / `doc_id`
  - `TestEmbeddingPdf::test_caption_point_payload_shape` — set up `Image` row with a caption; run task; assert the captured caption point has `type="image_caption"`, `image_url=<presigned URL from minio_service.get_presigned_url>`, `content=<caption>`, correct `user_id` / `doc_id` / `page_number`
  - `TestEmbeddingPdf::test_embedding_input_is_augmented_with_captions` — set up chunk + caption on same page; capture the call to `embedder.embed_texts`; assert the input list contains the `[Figure: <caption>]` block. Assert the captured Qdrant text point's `content` is the **original** chunk (not the augmented text)
  - `TestEmbeddingPdf::test_completes_when_chunks_and_captions_present` — full happy path; assert `Document.status == "completed"` and no Langfuse error event

  Also extend the file-local autouse `_mock_minio_and_parser` fixture (lines 25-56) to additionally stub `embedder.upsert_points = lambda _points: None` and `embedder.chunk_markdown = lambda _texts: []` for the **non-embedding** test classes (so they don't accidentally trigger a real SentenceTransformer load). The new `TestEmbeddingPdf` class opts into real behavior via the `mock_embedder_model` + `mock_qdrant_upsert` fixtures.

- **Mirror**: `backend/tests/test_process_pdf.py::TestCaptioningPdf` (lines 310-442) for fixture reuse, `TestStateTransitions` (lines 114-137) for `update_state` capture pattern
- **Validate**: `cd backend && pytest tests/test_process_pdf.py::TestEmbeddingPdf -v`

### Task 8: Decision log postmortem

- **File**: `.agents/decisions/story-14-text-embedding-qdrant-upsert.md`
- **Action**: CREATE (after implementation, per team convention)
- **Implement**: Sections 1-6 mirroring `story-13-image-captioner.md`'s structure. Must document: (1) Docling-aware chunker deviation (1a) and the additive `page_texts` exposure; (2) sync `QdrantClient` vs reusing async from `qdrant_setup.py`; (3) caption augmentation (3b) — chunk fusion with `[Figure: ...]` blocks; (4) UUIDv5 point ID strategy (4a); (5) lazy model load (8a) and download error handling; (6) the **presigned URL expiry in Qdrant payload** issue and handoff to STORY-15; (7) Celery signal wiring concern inherited from STORY-13; (8) test mocking approach (stub model + stub Qdrant client in fixtures).
- **Mirror**: `.agents/decisions/story-13-image-captioner.md`

---

## Validation

```bash
# Import smoke
cd backend && python -c "
from app.services.embedder import embedder, EmbedderError, TextChunk, EMBEDDING_PREFIX_DOCUMENT
from app.services.docling_parser import ParseResult
from app.workers.tasks import process_pdf
print('embedder:', embedder)
print('prefix:', EMBEDDING_PREFIX_DOCUMENT)
"

# New file tests
cd backend && pytest tests/test_embedder.py -v

# Extended process_pdf tests
cd backend && pytest tests/test_process_pdf.py::TestEmbeddingPdf -v -m "not slow"

# Regression: all existing tests still pass
cd backend && pytest -v -m "not slow"

# Confirm Additive change to DoclingParser didn't break anything
cd backend && pytest tests/test_docling_parser.py -v

# End-to-end smoke (no real model load — embedder is stubbed)
cd backend && python -c "
from app.workers.tasks import process_pdf
print('task:', process_pdf.name, 'max_retries:', process_pdf.max_retries)
"
```

---

## Acceptance Criteria

- [ ] `embedder.chunk_markdown(page_texts)` returns ≥1 `TextChunk` for non-empty input; every chunk has a `page_number` matching the source page
- [ ] `embedder.chunk_markdown` splits on `##` and `###` headings before falling back to char-window
- [ ] Chunks shorter than 10 chars are dropped (headers, whitespace)
- [ ] `embedder.augment_text_with_captions(chunks, captions_by_page)` produces augmented text containing `[Figure: <caption>]` blocks per page, **without mutating** `chunk.text`
- [ ] `embedder.embed_texts([...])` returns 768-dim vectors and prefixes every input with `"search_document: "`
- [ ] `embedder.embed_texts([])` returns `[]` without calling the model
- [ ] `embedder.upsert_points(points)` calls `QdrantClient.upsert(collection_name=settings.qdrant_collection, points=..., wait=True)`
- [ ] `embedder.upsert_points([])` does not call `QdrantClient.upsert`
- [ ] Point IDs are deterministic UUIDv5 from `(doc_id, type, content_hash | minio_path)` — same input → same ID across runs
- [ ] `process_pdf` replaces the `embedding` `time.sleep(0.01)` with: chunk → augment → embed → build points (text + caption) → upsert
- [ ] Text points have payload `{user_id, doc_id, type: "text", content, page_number, image_url: None}`
- [ ] Caption points have payload `{user_id, doc_id, type: "image_caption", content, page_number, image_url: <presigned_url>}`
- [ ] The vector for a text chunk is computed from the **augmented** text (chunk + figure block), not the original chunk
- [ ] Qdrant text point `content` is the **original** chunk (not the augmented text)
- [ ] `image_url` in caption payloads is generated via `minio_service.get_presigned_url(bucket, path, 900)` (15-min TTL)
- [ ] Document reaches `status="completed"` after embedding+upsert
- [ ] `update_state` reports `{"step": "embedding", "chunk_count", "caption_count"}` before embed and `{"step": "embedding", "chunks_embedded", "captions_embedded"}` after
- [ ] `Image` rows with empty / whitespace `caption` are skipped (no Qdrant point created)
- [ ] `DoclingParser` exposes `page_texts: dict[int, str]` on `ParseResult` (additive change; existing fields unchanged)
- [ ] No new top-level runtime deps; `sentence-transformers` and `qdrant-client` already in `requirements.txt`
- [ ] No comments / no docstrings in `embedder.py`
- [ ] All ~119 existing tests still pass; ~21 new tests added (16 unit + 5 integration); full suite ≥ 140 passing (default run, excluding `slow`)

---

## Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| `nomic-embed-text-v1.5` download fails at first `connect()` | `connect()` catches `Exception` from `SentenceTransformer(...)`, raises `EmbedderError` with a clear message including the model name. The Celery worker's `worker_ready` signal surfaces the error at boot, not at first request. |
| Model is slow on CPU | 5–10 chunks/s on a 6-vCPU VPS. PRD budgets 5 min per 10-page doc. Embedding is offline; acceptable. |
| `QdrantClient` sync call blocks the Celery worker during upsert | Worker is concurrency=1; no contention. `wait=True` ensures the upsert completes before the task returns. |
| Presigned URL embedded in Qdrant payload expires in 15 min | **Known issue.** Acceptable for STORY-14; STORY-15 (retrieval) re-signs URLs at query time. Documented in the postmortem. |
| `parse_result.page_texts` not exposed if Task 1 is forgotten | Task 1 in this plan is the additive `DoclingParser` change. It runs first. Validated by `pytest tests/test_docling_parser.py` (no regression). |
| Heading split at `##` / `###` creates sub-chunks too small | `len(chunk) >= 10` filter in `chunk_markdown` drops empty / header-only chunks. |
| Caption augmentation inflates the embedding input | Acceptable; Qdrant `content` (for display) stays small. Vector dimension is fixed at 768 regardless of input length. |
| Re-processing the same doc on retry wastes CPU | UUIDv5 point IDs + Qdrant upsert = idempotent. The only cost is re-running the model. Acceptable per decision 6. |
| `worker_ready` signal in `app/main.py` may not fire in Celery worker process | Same risk flagged in STORY-13. If live E2E reveals the signal doesn't fire, move signal handlers to `celery_worker.py` in a follow-up. Not preemptively moved; out of scope for STORY-14. |

---

## Open Decisions (locked from prior conversation; defaults applied for unresolved follow-ups)

### Locked by user
1. **Chunker strategy** (1a): Docling-aware — iterate `parse_result.page_texts`, split on `##` / `###` headings, fall back to char-window.
2. **Sync Qdrant client** (2a): Owned by the `Embedder` instance, connected in `embedder.connect()`.
3. **Caption-text fusion** (3b): Augment chunk embedding input with `[Figure: <caption>]` blocks for figures on the same page. Qdrant `content` keeps the original chunk.
4. **Point ID strategy** (4a): UUIDv5 from `(doc_id, type, content_hash | minio_path)`.
5. **Per-chunk progress** (5a): Single `update_state` before + after the embed pass. No per-batch updates.
6. **Idempotent retry**: Accepted. UUIDv5 + Qdrant upsert = idempotent.
7. **Caption text source**: Pull from `Image` rows in PostgreSQL (already committed in the captioning step).
8. **Embedding model download** (8a): Lazy-load on first `embed()` call / at `connect()` time. Fail fast on download errors.

### Defaults applied (unanswered in conversation; recommendations were accepted)
- **Q1** (DoclingParser additive): **Accepted.** `ParseResult.page_texts` exposed additively.
- **Q2** (heading granularity): **Default (a)** — split on `##` and `###`.
- **Q3** (caption augmentation format): **Default applied** — `\n\n[Figure: <caption>]` blocks, one per line.
- **Q4** (presigned URL expiry): **Defer to STORY-15** — 15-min TTL embedded at processing time. STORY-15's `retriever` re-signs at query time.
- **Q5** (empty captions): **Default (a)** — skip caption points where `caption is None` or `caption.strip() == ""`.
- **Q6** (test model strategy): **Accepted** — stub `SentenceTransformer` with `_FakeModel` returning fixed 768d vectors. No real model load in tests.

---

## Out of Scope (deferred)

- Per-batch `update_state` calls (decision 5a — one before, one after)
- Token-based sliding window with the real tokenizer — char-window heuristic (`MAX_CHUNK_TOKENS * 4 = 2000` chars) is good enough for MVP
- Sparse / hybrid retrieval (Qdrant supports it; deferred per PRD)
- Embedding-query side (`search_query: ` prefix) — exposed via the `prefix=` kwarg in `embed_texts` but not yet used; STORY-15 will call `embedder.embed_texts([query], prefix=EMBEDDING_PREFIX_QUERY)`
- Re-signing presigned URLs at chat time — STORY-15
- Multi-tenant Qdrant payload index creation — STORY-04 already created `user_id` and `doc_id` keyword indexes
- Vector normalization verification — model returns normalized vectors; we trust the library
- Moving Celery signal handlers to `celery_worker.py` — flagged in STORY-13; defer until live E2E proves the current wiring doesn't fire
- Langfuse tracing for successful embed/upsert spans — STORY-23
- Embedding quality metrics / fallback to cached embeddings — post-MVP
