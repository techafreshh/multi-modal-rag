import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncGenerator

import httpx
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import ChatMessage
from app.errors import AppError, ErrorCode
from app.services.langfuse_monitor import langfuse_monitor
from app.services.retriever import RetrievalResult, retriever
from app.services.redis_client import redis_client

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are a helpful assistant answering questions based on the user's uploaded manual. "
    "Use the provided text and images to answer. Cite page numbers when possible. "
    "If the answer is not in the context, say so."
)
MAX_CONTEXT_CHARS = 16000
STREAM_MAX_RETRIES = 3
STREAM_INITIAL_BACKOFF = 1.0
STREAM_BACKOFF_FACTOR = 2.0


class ChatServiceError(AppError):
    def __init__(self, message: str, status_code: int, code: ErrorCode = ErrorCode.UPSTREAM_FAILED) -> None:
        super().__init__(code=code, message=message, status_code=status_code)


class ChatContextItem(BaseModel):
    content: str
    page_number: int
    type: str
    image_url: str | None
    score: float


class ChatService:
    async def check_chat_enabled(self, user_id: uuid.UUID) -> bool:
        return await redis_client.exists(f"chat_enabled:{user_id}")

    async def retrieve_context(
        self, query: str, user_id: uuid.UUID, trace_id: str | None = None
    ) -> list[RetrievalResult]:
        start = time.monotonic()
        results = await retriever.search(query, user_id)
        elapsed = time.monotonic() - start
        langfuse_monitor.trace_retrieval_span(
            trace_id=trace_id,
            query=query,
            user_id=str(user_id),
            result_count=len(results),
            latency_ms=elapsed * 1000,
        )
        return results

    def assemble_context(
        self, results: list[RetrievalResult]
    ) -> tuple[str, list[dict]]:
        text_chunks = [r for r in results if r.type == "text"]
        image_captions = [r for r in results if r.type == "image_caption"]

        text_parts: list[str] = []
        for r in text_chunks:
            text_parts.append(f"[Page {r.page_number}]\n{r.content}")
        text_context = "\n\n---\n\n".join(text_parts)

        image_parts: list[str] = []
        for r in image_captions:
            image_parts.append(f"[Image: {r.content} (Page {r.page_number})]")
        image_context = "\n".join(image_parts)

        context_text = text_context
        if image_context:
            context_text += "\n\n" + image_context

        if len(context_text) > MAX_CONTEXT_CHARS:
            context_text = (
                context_text[:MAX_CONTEXT_CHARS]
                + "\n\n[Context truncated due to length]"
            )

        sources = [
            {
                "content": r.content,
                "page_number": r.page_number,
                "type": r.type,
                "image_url": r.image_url,
                "score": r.score,
            }
            for r in results
        ]

        return context_text, sources

    async def _stream_sse(
        self,
        client: httpx.AsyncClient,
        url: str,
        payload: dict,
        headers: dict,
    ) -> AsyncGenerator[str, None]:
        async with client.stream(
            "POST",
            url,
            json=payload,
            headers=headers,
        ) as response:
            if response.status_code != 200:
                error_text = await response.aread()
                raise ChatServiceError(
                    f"OpenRouter error {response.status_code}: {error_text[:200]}",
                    status_code=502,
                    code=ErrorCode.UPSTREAM_FAILED,
                )
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data_str = line[6:]
                if data_str.strip() == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                    choices = data.get("choices", [])
                    if choices and "delta" in choices[0]:
                        delta = choices[0]["delta"].get("content", "")
                        if delta:
                            yield delta
                except json.JSONDecodeError:
                    continue

    async def stream_llm_response(
        self,
        query: str,
        context_text: str,
        image_results: list[RetrievalResult],
        user_id: str | None = None,
        trace_id: str | None = None,
    ) -> AsyncGenerator[str, None]:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"{context_text}\n\nQuestion: {query}"}
                ],
            },
        ]

        for r in image_results:
            if r.type == "image_caption" and r.image_url:
                messages[1]["content"].append(
                    {"type": "image_url", "image_url": {"url": r.image_url}}
                )

        payload = {
            "model": settings.openrouter_model_generation,
            "messages": messages,
            "stream": True,
        }
        headers = {
            "Authorization": f"Bearer {settings.openrouter_api_key}",
            "Content-Type": "application/json",
        }
        url = f"{settings.openrouter_base_url}/chat/completions"

        start_time = time.monotonic()
        gen_error: str | None = None
        last_exc: Exception | None = None
        _is_transient_status = lambda code: code in (408, 429) or 500 <= code <= 599
        try:
            for attempt in range(1, STREAM_MAX_RETRIES + 1):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(60.0, connect=10.0)
                ) as client:
                    try:
                        async for delta in self._stream_sse(client, url, payload, headers):
                            yield delta
                        return
                    except ChatServiceError as exc:
                        if exc.status_code == 502 and attempt < STREAM_MAX_RETRIES:
                            msg = str(exc.message)
                            m = re.search(r"OpenRouter error (\d+):", msg)
                            if m:
                                http_code = int(m.group(1))
                                if _is_transient_status(http_code):
                                    last_exc = exc
                                    logger.warning(
                                        "OpenRouter transient error on attempt %d/%d (status=%d): %s",
                                        attempt,
                                        STREAM_MAX_RETRIES,
                                        http_code,
                                        msg[:100],
                                    )
                                    if attempt < STREAM_MAX_RETRIES:
                                        await asyncio.sleep(
                                            STREAM_INITIAL_BACKOFF * (STREAM_BACKOFF_FACTOR ** (attempt - 1))
                                        )
                                    continue
                        raise
                    except httpx.TimeoutException as exc:
                        last_exc = exc
                        logger.warning(
                            "OpenRouter timeout on attempt %d/%d: %s",
                            attempt,
                            STREAM_MAX_RETRIES,
                            exc,
                        )
                        if attempt < STREAM_MAX_RETRIES:
                            await asyncio.sleep(
                                STREAM_INITIAL_BACKOFF * (STREAM_BACKOFF_FACTOR ** (attempt - 1))
                            )
                    except httpx.TransportError as exc:
                        last_exc = exc
                        logger.warning(
                            "OpenRouter transport error on attempt %d/%d: %s",
                            attempt,
                            STREAM_MAX_RETRIES,
                            exc,
                        )
                        if attempt < STREAM_MAX_RETRIES:
                            await asyncio.sleep(
                                STREAM_INITIAL_BACKOFF * (STREAM_BACKOFF_FACTOR ** (attempt - 1))
                            )
            raise ChatServiceError(
                f"OpenRouter streaming failed after {STREAM_MAX_RETRIES} attempts: {last_exc}",
                status_code=502,
                code=ErrorCode.UPSTREAM_FAILED,
            )
        except ChatServiceError:
            gen_error = "streaming_failed"
            raise
        except Exception:
            gen_error = "unexpected_error"
            raise
        finally:
            latency = (time.monotonic() - start_time) * 1000
            langfuse_monitor.trace_generation(
                user_id=user_id or "unknown",
                model=settings.openrouter_model_generation,
                latency_ms=latency,
                error=gen_error,
                trace_id=trace_id,
            )

    async def persist_messages(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        user_message: str,
        assistant_content: str,
        sources: list[dict],
    ) -> None:
        user_msg = ChatMessage(
            id=uuid.uuid4(),
            user_id=user_id,
            role="user",
            content=user_message,
        )
        assistant_msg = ChatMessage(
            id=uuid.uuid4(),
            user_id=user_id,
            role="assistant",
            content=assistant_content,
            sources_json=json.dumps(sources),
        )
        session.add_all([user_msg, assistant_msg])
        await session.commit()


chat_service = ChatService()
