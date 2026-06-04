import pytest_asyncio
from fakeredis import aioredis as fakeredis
from qdrant_client import AsyncQdrantClient

from app.services.qdrant_setup import QdrantClientWrapper
from app.services.redis_client import RedisClient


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
