import uuid
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
from fakeredis import aioredis as fakeredis
from jose import jwt
from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import Base
from app.db.engine import get_session
from app.services.qdrant_setup import QdrantClientWrapper
from app.services.redis_client import RedisClient

TEST_NEXTAUTH_SECRET = "test-secret-key-for-jwt-signing"


@pytest_asyncio.fixture
async def redis_client():
    fake = fakeredis.FakeRedis(decode_responses=True)
    client = RedisClient()
    client._client = fake
    client._ready = True
    yield client
    client._ready = False
    if client._client:
        await client._client.aclose()
        client._client = None


@pytest_asyncio.fixture
async def qdrant_client():
    qd = AsyncQdrantClient(":memory:")
    created_indexes: list[tuple[str, str]] = []
    original_create_payload_index = qd.create_payload_index

    async def _recording_create_payload_index(collection_name, field_name, field_schema, **kwargs):
        created_indexes.append((field_name, str(field_schema)))
        return await original_create_payload_index(
            collection_name=collection_name,
            field_name=field_name,
            field_schema=field_schema,
            **kwargs,
        )

    qd.create_payload_index = _recording_create_payload_index  # type: ignore[method-assign]

    wrapper = QdrantClientWrapper()
    wrapper._client = qd
    wrapper._ready = True
    await wrapper.setup_collection()
    wrapper._created_indexes = created_indexes  # type: ignore[attr-defined]
    yield wrapper
    wrapper._ready = False
    await qd.close()


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
def make_test_token():
    def _make_token(
        github_id: str = "12345",
        email: str | None = "test@example.com",
        name: str | None = "Test User",
        expires_in: int = 3600,
    ) -> str:
        payload: dict = {
            "github_id": github_id,
            "sub": github_id,
        }
        if email is not None:
            payload["email"] = email
        if name is not None:
            payload["name"] = name
        return jwt.encode(payload, TEST_NEXTAUTH_SECRET, algorithm="HS256")

    return _make_token


@pytest.fixture
def override_get_session(db_session: AsyncSession):
    async def _override():
        yield db_session
    return _override


@pytest_asyncio.fixture
async def minio_service():
    from app.services.minio_service import minio_service as _svc

    mock = MagicMock()
    _svc._client = mock
    _svc._ready = True
    yield _svc, mock
    _svc._ready = False
    _svc._client = None
