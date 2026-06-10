import json
import uuid
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import ChatMessage, User
from app.services.chat_service import (
    MAX_CONTEXT_CHARS,
    STREAM_MAX_RETRIES,
    ChatServiceError,
    chat_service,
)
from app.services.retriever import RetrievalResult


def _make_result(
    content="test content",
    page_number=1,
    type="text",
    image_url=None,
    score=0.95,
):
    return RetrievalResult(
        content=content,
        page_number=page_number,
        type=type,
        image_url=image_url,
        doc_id=str(uuid.uuid4()),
        score=score,
    )


class TestAssembleContext:
    def test_text_only(self):
        results = [
            _make_result(content="First aid instructions for burns", page_number=1),
            _make_result(content="Assembly guide step two", page_number=2),
        ]
        context_text, sources = chat_service.assemble_context(results)
        assert "[Page 1]\nFirst aid instructions for burns" in context_text
        assert "[Page 2]\nAssembly guide step two" in context_text
        assert "---" in context_text
        assert len(sources) == 2

    def test_with_images(self):
        results = [
            _make_result(content="Text content", page_number=1),
            _make_result(
                content="Figure showing the wiring diagram",
                page_number=3,
                type="image_caption",
                image_url="http://minio/images/wiring.jpg",
            ),
        ]
        context_text, sources = chat_service.assemble_context(results)
        assert "[Image: Figure showing the wiring diagram (Page 3)]" in context_text
        assert len(sources) == 2
        assert sources[1]["type"] == "image_caption"
        assert sources[1]["image_url"] == "http://minio/images/wiring.jpg"

    def test_truncation(self):
        long_content = "A" * MAX_CONTEXT_CHARS
        results = [_make_result(content=long_content, page_number=1)]
        context_text, sources = chat_service.assemble_context(results)
        assert len(context_text) < MAX_CONTEXT_CHARS + 50
        assert "[Context truncated due to length]" in context_text


class TestCheckChatEnabled:
    @pytest.mark.asyncio
    async def test_returns_true_when_key_exists(self, monkeypatch):
        async def _exists(key):
            return True
        monkeypatch.setattr(
            "app.services.chat_service.redis_client.exists", _exists
        )
        result = await chat_service.check_chat_enabled(uuid.uuid4())
        assert result is True

    @pytest.mark.asyncio
    async def test_returns_false_when_key_missing(self, monkeypatch):
        async def _exists(key):
            return False
        monkeypatch.setattr(
            "app.services.chat_service.redis_client.exists", _exists
        )
        result = await chat_service.check_chat_enabled(uuid.uuid4())
        assert result is False


class TestStreamLlmResponse:
    @pytest.mark.asyncio
    async def test_yields_deltas(self, monkeypatch):
        captured = {}

        async def _fake_sse(*args, **kwargs):
            captured["payload"] = args[2]
            yield "Hello "
            yield "world!"

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        deltas = []
        async for delta in chat_service.stream_llm_response("query", "context", []):
            deltas.append(delta)

        assert deltas == ["Hello ", "world!"]
        assert captured["payload"]["model"] == settings.openrouter_model_generation
        assert captured["payload"]["stream"] is True

    @pytest.mark.asyncio
    async def test_multimodal_messages(self, monkeypatch):
        captured = {}

        async def _fake_sse(*args, **kwargs):
            captured["payload"] = args[2]
            if False:
                yield

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        image_results = [
            _make_result(
                content="Wiring diagram",
                page_number=3,
                type="image_caption",
                image_url="http://minio/images/presigned.jpg",
            ),
        ]

        async for _ in chat_service.stream_llm_response("query", "context", image_results):
            pass

        assert "payload" in captured
        messages = captured["payload"]["messages"]
        assert len(messages) == 2
        user_content = messages[1]["content"]
        image_blocks = [b for b in user_content if b.get("type") == "image_url"]
        assert len(image_blocks) == 1
        assert image_blocks[0]["image_url"]["url"] == "http://minio/images/presigned.jpg"

    @pytest.mark.asyncio
    async def test_handles_openrouter_error(self, monkeypatch):
        call_count = 0

        async def _fake_sse(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            raise ChatServiceError(
                "OpenRouter error 400: Bad Request",
                status_code=502,
            )
            if False:
                yield

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)
        monkeypatch.setattr("app.services.chat_service.asyncio.sleep", AsyncMock())

        with pytest.raises(ChatServiceError) as exc_info:
            async for _ in chat_service.stream_llm_response("query", "context", []):
                pass

        assert exc_info.value.status_code == 502
        assert call_count == 1  # Should not retry on 4xx

    @pytest.mark.asyncio
    async def test_handles_timeout(self, monkeypatch):
        async def _fake_sse(*args, **kwargs):
            raise httpx.TimeoutException("Request timed out", request=None)
            if False:
                yield

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        async def _fake_sleep(_):
            pass
        monkeypatch.setattr("app.services.chat_service.asyncio.sleep", _fake_sleep)

        with pytest.raises(ChatServiceError) as exc_info:
            async for _ in chat_service.stream_llm_response("query", "context", []):
                pass

        assert exc_info.value.status_code == 502

    @pytest.mark.asyncio
    async def test_handles_transport_error(self, monkeypatch):
        async def _fake_sse(*args, **kwargs):
            raise httpx.TransportError("connection refused", request=None)
            if False:
                yield

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        async def _fake_sleep(_):
            pass
        monkeypatch.setattr("app.services.chat_service.asyncio.sleep", _fake_sleep)

        with pytest.raises(ChatServiceError) as exc_info:
            async for _ in chat_service.stream_llm_response("query", "context", []):
                pass

        assert exc_info.value.status_code == 502

    @pytest.mark.asyncio
    async def test_retries_on_transient_error(self, monkeypatch):
        call_count = 0

        async def _fake_sse(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise ChatServiceError(
                    "OpenRouter error 500: Internal Server Error",
                    status_code=502,
                )
            yield "Hello "
            yield "world!"

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        async def _fake_sleep(_):
            pass
        monkeypatch.setattr("app.services.chat_service.asyncio.sleep", _fake_sleep)

        deltas = []
        async for delta in chat_service.stream_llm_response("query", "context", []):
            deltas.append(delta)

        assert call_count >= 2
        assert deltas == ["Hello ", "world!"]

    @pytest.mark.asyncio
    async def test_retries_on_timeout(self, monkeypatch):
        call_count = 0

        async def _fake_sse(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise httpx.TimeoutException("timed out", request=None)
            yield "Hello "
            yield "world!"

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        async def _fake_sleep(_):
            pass
        monkeypatch.setattr("app.services.chat_service.asyncio.sleep", _fake_sleep)

        deltas = []
        async for delta in chat_service.stream_llm_response("query", "context", []):
            deltas.append(delta)

        assert call_count >= 2
        assert deltas == ["Hello ", "world!"]

    @pytest.mark.asyncio
    async def test_exhausts_retries(self, monkeypatch):
        async def _fake_sse(*args, **kwargs):
            raise httpx.TransportError("connection refused", request=None)
            if False:
                yield

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        async def _fake_sleep(_):
            pass
        monkeypatch.setattr("app.services.chat_service.asyncio.sleep", _fake_sleep)

        with pytest.raises(ChatServiceError) as exc_info:
            async for _ in chat_service.stream_llm_response("query", "context", []):
                pass

        assert exc_info.value.status_code == 502
        assert str(exc_info.value.message).endswith("3 attempts: connection refused")


class TestPersistMessages:
    @pytest.mark.asyncio
    async def test_creates_two_rows(self, db_session: AsyncSession):
        user = User(github_id="persist-test", email="persist@test.com", name="Persist")
        db_session.add(user)
        await db_session.commit()

        await chat_service.persist_messages(
            session=db_session,
            user_id=user.id,
            user_message="test query",
            assistant_content="test response",
            sources=[{"type": "text", "content": "source1"}],
        )

        result = await db_session.execute(
            select(ChatMessage)
            .where(ChatMessage.user_id == user.id)
            .order_by(ChatMessage.created_at)
        )
        messages = result.scalars().all()
        assert len(messages) == 2
        assert messages[0].role == "user"
        assert messages[0].content == "test query"
        assert messages[1].role == "assistant"
        assert messages[1].content == "test response"
        sources = json.loads(messages[1].sources_json)
        assert sources[0]["type"] == "text"


class TestStreamLlmUserId:
    @pytest.mark.asyncio
    async def test_passes_user_id_to_trace_generation(self, monkeypatch):
        from unittest.mock import MagicMock, patch

        async def _fake_sse(*args, **kwargs):
            yield "Hello"
            if False:
                yield

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        with patch("app.services.chat_service.langfuse_monitor") as mock_mon:
            async for _ in chat_service.stream_llm_response(
                "query", "context", [], user_id="user-123"
            ):
                pass

            mock_mon.trace_generation.assert_called_once()
            call_kwargs = mock_mon.trace_generation.call_args.kwargs
            assert call_kwargs["user_id"] == "user-123"

    @pytest.mark.asyncio
    async def test_defaults_user_id_to_unknown(self, monkeypatch):
        from unittest.mock import patch

        async def _fake_sse(*args, **kwargs):
            yield "Hello"
            if False:
                yield

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        with patch("app.services.chat_service.langfuse_monitor") as mock_mon:
            async for _ in chat_service.stream_llm_response(
                "query", "context", []
            ):
                pass

            mock_mon.trace_generation.assert_called_once()
            call_kwargs = mock_mon.trace_generation.call_args.kwargs
            assert call_kwargs["user_id"] == "unknown"

    @pytest.mark.asyncio
    async def test_passes_trace_id_to_trace_generation(self, monkeypatch):
        from unittest.mock import patch

        async def _fake_sse(*args, **kwargs):
            yield "Hello"
            if False:
                yield

        monkeypatch.setattr(chat_service, "_stream_sse", _fake_sse)

        with patch("app.services.chat_service.langfuse_monitor") as mock_mon:
            async for _ in chat_service.stream_llm_response(
                "query", "context", [], user_id="u", trace_id="trace-abc"
            ):
                pass

            call_kwargs = mock_mon.trace_generation.call_args.kwargs
            assert call_kwargs["trace_id"] == "trace-abc"
