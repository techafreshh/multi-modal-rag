import pytest
from qdrant_client import AsyncQdrantClient

from app.services.qdrant_setup import QdrantClientWrapper


class TestCollectionCreation:
    async def test_creates_collection_with_768_dim_cosine(self, qdrant_client: QdrantClientWrapper):
        info = await qdrant_client.get_client().get_collection(
            collection_name="manual_chunks"
        )
        vectors = info.config.params.vectors
        assert vectors.size == 768
        assert vectors.distance.name == "COSINE" or str(vectors.distance) == "Distance.COSINE"


class TestPayloadIndexes:
    async def test_user_id_keyword_index_exists(self, qdrant_client: QdrantClientWrapper):
        created = getattr(qdrant_client, "_created_indexes", [])
        user_id_indexes = [s for f, s in created if f == "user_id"]
        assert user_id_indexes, "user_id payload index was not created"
        assert all("keyword" in s.lower() for s in user_id_indexes)

    async def test_doc_id_keyword_index_exists(self, qdrant_client: QdrantClientWrapper):
        created = getattr(qdrant_client, "_created_indexes", [])
        doc_id_indexes = [s for f, s in created if f == "doc_id"]
        assert doc_id_indexes, "doc_id payload index was not created"
        assert all("keyword" in s.lower() for s in doc_id_indexes)


class TestIdempotency:
    async def test_setup_collection_twice_does_not_error(self, qdrant_client: QdrantClientWrapper):
        await qdrant_client.setup_collection()
        assert await qdrant_client.get_client().collection_exists(
            collection_name="manual_chunks"
        )


class TestGetClient:
    async def test_returns_underlying_async_client(self, qdrant_client: QdrantClientWrapper):
        assert isinstance(qdrant_client.get_client(), AsyncQdrantClient)

    def test_raises_when_not_ready(self):
        wrapper = QdrantClientWrapper()
        wrapper._ready = False
        wrapper._client = None
        with pytest.raises(RuntimeError, match="Qdrant client not connected"):
            wrapper.get_client()
