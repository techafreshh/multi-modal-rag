import json
import logging
import uuid
from collections.abc import AsyncGenerator

import httpx
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import ChatMessage
from app.services.retriever import RetrievalResult, retriever
from app.services.redis_client import redis_client

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are a helpful assistant answering questions based on the user's uploaded manual. "
    "Use the provided text and images to answer. Cite page numbers when possible. "
    "If the answer is not in the context, say so."
)
MAX_CONTEXT_CHARS = 16000


class ChatServiceError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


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
        self, query: str, user_id: uuid.UUID
    ) -> list[RetrievalResult]:
        return await retriever.search(query, user_id)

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

    async def stream_llm_response(
        self,
        query: str,
        context_text: str,
        image_results: list[RetrievalResult],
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

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=10.0)
        ) as client:
            try:
                async with client.stream(
                    "POST",
                    f"{settings.openrouter_base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                ) as response:
                    if response.status_code != 200:
                        error_text = await response.aread()
                        raise ChatServiceError(
                            f"OpenRouter error {response.status_code}: {error_text[:200]}",
                            status_code=502,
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
            except httpx.TimeoutException:
                raise ChatServiceError(
                    "OpenRouter request timed out", status_code=502
                )
            except httpx.TransportError as exc:
                raise ChatServiceError(
                    f"OpenRouter transport error: {exc}", status_code=502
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
