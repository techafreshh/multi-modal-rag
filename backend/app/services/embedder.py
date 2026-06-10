import hashlib
import logging
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from qdrant_client import QdrantClient

from app.config import settings
from app.services.langfuse_monitor import langfuse_monitor

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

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
            from sentence_transformers import SentenceTransformer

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
        return self._model, self._qdrant  # type: ignore[return-value]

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
        start = time.monotonic()
        vectors = model.encode(
            wrapped,
            batch_size=EMBED_BATCH_SIZE,
            normalize_embeddings=True,
            convert_to_numpy=False,
        )
        latency_ms = (time.monotonic() - start) * 1000
        try:
            langfuse_monitor.trace_embedding(
                text_count=len(texts),
                latency_ms=latency_ms,
                model=settings.embedding_model,
            )
        except Exception:
            logger.warning("Langfuse embedding trace failed", exc_info=True)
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
