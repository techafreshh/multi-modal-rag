import logging
from typing import Any

from langfuse import Langfuse

from app.config import settings

logger = logging.getLogger(__name__)


class LangfuseMonitor:
    def __init__(self) -> None:
        self._client: Langfuse | None = None
        self._ready: bool = False

    def connect(self) -> None:
        if settings.langfuse_public_key and settings.langfuse_secret_key:
            self._client = Langfuse(
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key,
                host=settings.langfuse_host,
            )
            self._ready = True
        else:
            logger.info("Langfuse disabled (no public key)")
            self._ready = False

    def disconnect(self) -> None:
        self._ready = False
        if self._client:
            try:
                self._client.flush()
            except Exception:
                logger.warning("Langfuse flush failed during disconnect", exc_info=True)
            self._client = None

    def _ensure_connected(self) -> Langfuse | None:
        if not self._ready or self._client is None:
            return None
        return self._client

    def start_trace(
        self,
        name: str,
        user_id: str | None = None,
        session_id: str | None = None,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> str | None:
        client = self._ensure_connected()
        if client is None:
            return None
        try:
            trace = client.trace(
                name=name,
                user_id=user_id,
                session_id=session_id,
                input=input,
                metadata=metadata,
            )
            return trace.id
        except Exception:
            logger.warning("Langfuse start_trace failed", exc_info=True)
            return None

    def trace_retrieval(
        self,
        query: str,
        user_id: str,
        result_count: int,
        latency_ms: float,
    ) -> None:
        self.trace_retrieval_span(
            trace_id=None,
            query=query,
            user_id=user_id,
            result_count=result_count,
            latency_ms=latency_ms,
        )

    def trace_retrieval_span(
        self,
        trace_id: str | None,
        query: str,
        user_id: str,
        result_count: int,
        latency_ms: float,
    ) -> None:
        client = self._ensure_connected()
        if client is None:
            return
        try:
            client.span(
                name="retrieval",
                trace_id=trace_id,
                input=query,
                metadata={
                    "user_id": user_id,
                    "result_count": result_count,
                    "latency_ms": latency_ms,
                },
            )
        except Exception:
            logger.warning("Langfuse retrieval span failed", exc_info=True)

    def trace_generation(
        self,
        user_id: str,
        model: str,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        latency_ms: float | None = None,
        error: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        client = self._ensure_connected()
        if client is None:
            return
        try:
            client.generation(
                name="chat",
                trace_id=trace_id,
                model=model,
                usage={
                    "input": prompt_tokens,
                    "output": completion_tokens,
                } if prompt_tokens is not None or completion_tokens is not None else None,
                metadata={
                    "latency_ms": latency_ms,
                } if latency_ms is not None else None,
                error=error,
            )
        except Exception:
            logger.warning("Langfuse generation trace failed", exc_info=True)

    def trace_captioning(
        self,
        model: str,
        image_path: str,
        latency_ms: float,
        caption: str | None = None,
        tokens_used: int | None = None,
        error: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        client = self._ensure_connected()
        if client is None:
            return
        try:
            client.generation(
                name="image_captioning",
                trace_id=trace_id,
                model=model,
                input={"image_path": image_path},
                output={"caption": caption} if caption else None,
                usage={"total": tokens_used} if tokens_used else None,
                metadata={"latency_ms": latency_ms},
                error=error,
            )
        except Exception:
            logger.warning("Langfuse captioning trace failed", exc_info=True)

    def trace_parsing(
        self,
        pdf_path: str,
        page_count: int | None = None,
        image_count: int | None = None,
        latency_ms: float | None = None,
        error: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        client = self._ensure_connected()
        if client is None:
            return
        try:
            client.span(
                name="docling_parsing",
                trace_id=trace_id,
                input={"pdf_path": pdf_path},
                metadata={
                    "page_count": page_count,
                    "image_count": image_count,
                    "latency_ms": latency_ms,
                },
                error=error,
            )
        except Exception:
            logger.warning("Langfuse parsing trace failed", exc_info=True)

    def trace_embedding(
        self,
        text_count: int,
        latency_ms: float,
        model: str,
        trace_id: str | None = None,
    ) -> None:
        client = self._ensure_connected()
        if client is None:
            return
        try:
            client.span(
                name="embedding",
                trace_id=trace_id,
                metadata={
                    "text_count": text_count,
                    "model": model,
                    "latency_ms": latency_ms,
                },
            )
        except Exception:
            logger.warning("Langfuse embedding trace failed", exc_info=True)

    def trace_ingestion(
        self,
        document_id: str,
        user_id: str,
        chunks_embedded: int,
        captions_embedded: int,
        latency_ms: float,
        error: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        client = self._ensure_connected()
        if client is None:
            return
        try:
            client.span(
                name="ingestion",
                trace_id=trace_id,
                metadata={
                    "document_id": document_id,
                    "user_id": user_id,
                    "chunks_embedded": chunks_embedded,
                    "captions_embedded": captions_embedded,
                    "latency_ms": latency_ms,
                    "status": "failed" if error else "completed",
                },
                error=error,
            )
        except Exception:
            logger.warning("Langfuse ingestion trace failed", exc_info=True)

    def record_task_error(
        self,
        task_name: str,
        document_id: str,
        exc: BaseException,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if not settings.langfuse_task_error_enabled:
            return
        client = self._ensure_connected()
        if client is None:
            return
        payload: dict[str, Any] = {
            "document_id": document_id,
            "exception_type": type(exc).__name__,
            "exception_message": str(exc),
        }
        if metadata:
            payload.update(metadata)
        try:
            client.create_event(name=f"{task_name}_error", metadata=payload)
        except Exception:
            logger.warning("Langfuse error event failed", exc_info=True)

    def record_http_error(
        self,
        status_code: int,
        code: str,
        message: str,
        path: str,
        user_id: str | None = None,
    ) -> None:
        client = self._ensure_connected()
        if client is None:
            return
        payload: dict[str, Any] = {
            "status_code": status_code,
            "code": code,
            "message": message,
            "path": path,
        }
        if user_id:
            payload["user_id"] = user_id
        try:
            client.create_event(name="http_error", metadata=payload)
        except Exception:
            logger.warning("Langfuse HTTP error event failed", exc_info=True)


langfuse_monitor = LangfuseMonitor()
