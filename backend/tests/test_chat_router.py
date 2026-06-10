import json
import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.engine import get_session
from app.db.models import ChatMessage, User
from app.routers import chat
from app.services.chat_service import ChatServiceError
from app.services.retriever import RetrievalResult

from .conftest import TEST_NEXTAUTH_SECRET


def _create_test_app(db_session: AsyncSession) -> FastAPI:
    from app.errors import AppError
    from fastapi.responses import JSONResponse

    app = FastAPI()

    async def _mock_session():
        yield db_session

    @app.exception_handler(AppError)
    async def _app_error_handler(request, exc: AppError):
        body = {
            "detail": exc.message,
            "code": exc.code.value,
            "retry_after": exc.retry_after,
        }
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else {}
        return JSONResponse(status_code=exc.status_code, content=body, headers=headers)

    app.dependency_overrides[get_session] = _mock_session
    app.include_router(chat.router)
    return app


@pytest.fixture
def sample_results() -> list[RetrievalResult]:
    return [
        RetrievalResult(
            content="First aid instructions for burns",
            page_number=1,
            type="text",
            image_url=None,
            doc_id=str(uuid.uuid4()),
            score=0.95,
        ),
        RetrievalResult(
            content="Figure showing the wiring diagram",
            page_number=3,
            type="image_caption",
            image_url="http://minio/images/wiring.jpg",
            doc_id=str(uuid.uuid4()),
            score=0.88,
        ),
    ]


@pytest.fixture
def mock_chat_enabled(monkeypatch):
    async def _mock(*args, **kwargs):
        return True

    monkeypatch.setattr(chat.chat_service, "check_chat_enabled", _mock)


@pytest.fixture
def mock_retrieve_context(monkeypatch, sample_results):
    async def _mock(*args, **kwargs):
        return sample_results

    monkeypatch.setattr(chat.chat_service, "retrieve_context", _mock)


@pytest.fixture
def mock_stream_llm_response(monkeypatch):
    async def _stream(*args, **kwargs):
        yield "Hello "
        yield "world!"

    monkeypatch.setattr(chat.chat_service, "stream_llm_response", _stream)


@pytest.fixture
def mock_persist_messages(monkeypatch):
    async def _mock(*args, **kwargs):
        pass

    monkeypatch.setattr(chat.chat_service, "persist_messages", _mock)


class TestChatAuth:
    async def test_missing_header_raises_401_or_422(self, db_session: AsyncSession):
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/chat", json={"message": "hello"})
        assert response.status_code in (401, 422)

    async def test_invalid_token_raises_401(self, db_session: AsyncSession):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/chat",
                headers={"Authorization": "Bearer invalid-token-here"},
                json={"message": "hello"},
            )
        assert response.status_code == 401


class TestChatGuard:
    async def test_403_when_chat_not_enabled(
        self, db_session: AsyncSession, make_test_token, monkeypatch
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        async def _mock_disabled(*args, **kwargs):
            return False

        monkeypatch.setattr(chat.chat_service, "check_chat_enabled", _mock_disabled)

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": "how do I reset?"},
            )
        assert response.status_code == 403
        body = response.json()
        assert "No processed documents found" in body["detail"]
        assert body["code"] == "CHAT_NOT_ENABLED"


class TestChatEmptyQuery:
    async def test_400_when_empty_message(
        self, db_session: AsyncSession, make_test_token
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": ""},
            )
        assert response.status_code == 400
        body = response.json()
        assert "Message cannot be empty" in body["detail"]
        assert body["code"] == "CHAT_MESSAGE_EMPTY"

    async def test_400_when_whitespace_message(
        self, db_session: AsyncSession, make_test_token
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": "   "},
            )
        assert response.status_code == 400
        body = response.json()
        assert "Message cannot be empty" in body["detail"]
        assert body["code"] == "CHAT_MESSAGE_EMPTY"


class TestChatStreaming:
    async def test_returns_sse_stream_with_text_chunks(
        self,
        db_session: AsyncSession,
        make_test_token,
        mock_chat_enabled,
        mock_retrieve_context,
        mock_stream_llm_response,
        mock_persist_messages,
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream(
                "POST",
                "/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": "how do I reset?"},
            ) as response:
                assert response.status_code == 200
                assert "text/event-stream" in response.headers.get("content-type", "")
                assert response.headers.get("cache-control") == "no-cache"

                chunks = []
                async for chunk in response.aiter_text():
                    chunks.append(chunk)

                full_text = "".join(chunks)
                assert "event: text_message_chunk" in full_text
                assert "Hello" in full_text
                assert "world!" in full_text
                assert "TEXT_MESSAGE_CHUNK" in full_text
                assert "role" in full_text

    async def test_sse_includes_tool_calls_for_images(
        self,
        db_session: AsyncSession,
        make_test_token,
        mock_chat_enabled,
        mock_retrieve_context,
        mock_stream_llm_response,
        mock_persist_messages,
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream(
                "POST",
                "/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": "show me the diagram"},
            ) as response:
                assert response.status_code == 200

                full_text = ""
                async for chunk in response.aiter_text():
                    full_text += chunk

                assert "event: tool_call_start" in full_text
                assert "event: tool_call_args" in full_text
                assert "show_image" in full_text
                assert "http://minio/images/wiring.jpg" in full_text
                assert "caption" in full_text

    async def test_sse_format_is_valid(
        self,
        db_session: AsyncSession,
        make_test_token,
        mock_chat_enabled,
        mock_retrieve_context,
        mock_stream_llm_response,
        mock_persist_messages,
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token()

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream(
                "POST",
                "/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": "test"},
            ) as response:
                assert response.status_code == 200

                full_text = ""
                async for chunk in response.aiter_text():
                    full_text += chunk

                events = full_text.strip().split("\n\n")
                assert len(events) >= 1
                for event in events:
                    lines = event.strip().split("\n")
                    if not lines:
                        continue
                    assert any(
                        l.startswith("event: ") or l.startswith("data: ")
                        for l in lines
                    )


class TestChatPersistence:
    async def test_creates_chat_messages_in_db(
        self,
        db_session: AsyncSession,
        make_test_token,
        mock_chat_enabled,
        mock_retrieve_context,
        mock_stream_llm_response,
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token(github_id="persist-user")

        user = User(github_id="persist-user", email="p@e.com", name="P")
        db_session.add(user)
        await db_session.commit()

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream(
                "POST",
                "/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": "how do I reset?"},
            ) as response:
                assert response.status_code == 200
                async for _ in response.aiter_text():
                    pass

        result = await db_session.execute(
            select(ChatMessage)
            .where(ChatMessage.user_id == user.id)
            .order_by(ChatMessage.created_at)
        )
        messages = result.scalars().all()
        assert len(messages) == 2
        assert messages[0].role == "user"
        assert messages[0].content == "how do I reset?"
        assert messages[1].role == "assistant"
        assert messages[1].content == "Hello world!"
        assert messages[1].sources_json is not None
        sources = json.loads(messages[1].sources_json)
        assert len(sources) == 2
        assert sources[0]["type"] == "text"
        assert sources[1]["type"] == "image_caption"


class TestChatErrorHandling:
    async def test_openrouter_failure_gives_sse_error_event(
        self,
        db_session: AsyncSession,
        make_test_token,
        monkeypatch,
        mock_chat_enabled,
        mock_retrieve_context,
    ):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token(github_id="error-user")

        user = User(github_id="error-user", email="e@e.com", name="E")
        db_session.add(user)
        await db_session.commit()

        async def _mock_stream_error(*args, **kwargs):
            raise ChatServiceError(
                "OpenRouter error 502: Bad Gateway", status_code=502
            )
            yield  # pragma: no cover

        monkeypatch.setattr(
            chat.chat_service, "stream_llm_response", _mock_stream_error
        )

        app = _create_test_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream(
                "POST",
                "/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": "how do I reset?"},
            ) as response:
                assert response.status_code == 200
                full_text = ""
                async for chunk in response.aiter_text():
                    full_text += chunk
                assert "event: error" in full_text
                assert "Failed to get response from AI model" in full_text
                assert "UPSTREAM_FAILED" in full_text
