import uuid

import pytest
import pytest_asyncio

from app.config import settings
from app.services.embedder import EMBEDDING_DIM
from app.services.retriever import retriever, RetrievalResult


@pytest_asyncio.fixture
async def many_points_fixture(qdrant_client, monkeypatch):
    from qdrant_client.http import models as qmodels
    from app.services import retriever as retriever_module

    monkeypatch.setattr(retriever_module, "qdrant_client", qdrant_client)

    user_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    client = qdrant_client.get_client()

    points = []
    for i in range(12):
        vector = [(i + 1) / 100.0] * EMBEDDING_DIM
        points.append(
            qmodels.PointStruct(
                id=uuid.uuid4().hex,
                vector=vector,
                payload={
                    "user_id": str(user_id),
                    "doc_id": str(doc_id),
                    "type": "text",
                    "content": f"point {i}",
                    "page_number": 1,
                    "image_url": None,
                },
            )
        )
    await client.upsert(collection_name="manual_chunks", points=points, wait=True)
    yield user_id, doc_id


@pytest_asyncio.fixture
async def two_points_fixture(qdrant_client, monkeypatch):
    from qdrant_client.http import models as qmodels
    from app.services import retriever as retriever_module

    monkeypatch.setattr(retriever_module, "qdrant_client", qdrant_client)

    user_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    client = qdrant_client.get_client()

    points = [
        qmodels.PointStruct(
            id=uuid.uuid4().hex,
            vector=[0.01] * EMBEDDING_DIM,
            payload={
                "user_id": str(user_id),
                "doc_id": str(doc_id),
                "type": "text",
                "content": "point zero",
                "page_number": 1,
                "image_url": None,
            },
        ),
        qmodels.PointStruct(
            id=uuid.uuid4().hex,
            vector=[0.02] * EMBEDDING_DIM,
            payload={
                "user_id": str(user_id),
                "doc_id": str(doc_id),
                "type": "text",
                "content": "point one",
                "page_number": 2,
                "image_url": None,
            },
        ),
    ]
    await client.upsert(collection_name="manual_chunks", points=points, wait=True)
    yield user_id, doc_id


@pytest_asyncio.fixture
async def mixed_type_fixture(qdrant_client, monkeypatch):
    from qdrant_client.http import models as qmodels
    from app.services import retriever as retriever_module

    monkeypatch.setattr(retriever_module, "qdrant_client", qdrant_client)

    user_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    client = qdrant_client.get_client()

    points = []
    for i in range(3):
        points.append(
            qmodels.PointStruct(
                id=uuid.uuid4().hex,
                vector=[0.1 * (i + 1)] * EMBEDDING_DIM,
                payload={
                    "user_id": str(user_id),
                    "doc_id": str(doc_id),
                    "type": "text",
                    "content": f"text point {i}",
                    "page_number": i + 1,
                    "image_url": None,
                },
            )
        )
    for i in range(3):
        points.append(
            qmodels.PointStruct(
                id=uuid.uuid4().hex,
                vector=[0.1 * (i + 4)] * EMBEDDING_DIM,
                payload={
                    "user_id": str(user_id),
                    "doc_id": str(doc_id),
                    "type": "image_caption",
                    "content": f"caption point {i}",
                    "page_number": i + 1,
                    "image_url": f"http://minio/images/img{i}.jpg",
                },
            )
        )
    await client.upsert(collection_name="manual_chunks", points=points, wait=True)
    yield user_id


class TestUserFilter:
    async def test_returns_only_user_points(self, seeded_user_points, mock_embedder_query):
        user_id, _, info = seeded_user_points
        results = await retriever.search("first aid", user_id)
        assert len(results) == info["user_points"]

    async def test_excludes_other_users_completely(self, seeded_user_points, mock_embedder_query):
        user_id, _, info = seeded_user_points
        results = await retriever.search("test", user_id)
        assert all(r.doc_id == str(info["doc_id"]) for r in results)

    async def test_empty_for_user_with_no_points(self, seeded_user_points, mock_embedder_query):
        new_user_id = uuid.uuid4()
        results = await retriever.search("first aid", new_user_id)
        assert results == []


class TestTopK:
    async def test_default_top_k(self, many_points_fixture, mock_embedder_query):
        user_id, _ = many_points_fixture
        results = await retriever.search("test", user_id)
        assert len(results) == settings.retrieval_top_k

    async def test_custom_top_k(self, seeded_user_points, mock_embedder_query):
        user_id, _, _ = seeded_user_points
        results = await retriever.search("test", user_id, top_k=2)
        assert len(results) == 2

    async def test_returns_fewer_if_less_available(self, two_points_fixture, mock_embedder_query):
        user_id, _ = two_points_fixture
        results = await retriever.search("test", user_id, top_k=8)
        assert len(results) == 2


class TestPayloadMapping:
    async def test_text_point_mapping(self, seeded_user_points, mock_embedder_query):
        user_id, _, info = seeded_user_points
        results = await retriever.search("first aid", user_id)
        text_results = [r for r in results if r.type == "text"]
        assert len(text_results) >= 1
        r = text_results[0]
        assert isinstance(r, RetrievalResult)
        assert r.content
        assert r.page_number >= 1
        assert r.type == "text"
        assert r.image_url is None
        assert r.doc_id == str(info["doc_id"])
        assert isinstance(r.score, float)

    async def test_caption_point_mapping(self, seeded_user_points, mock_embedder_query):
        user_id, _, _ = seeded_user_points
        results = await retriever.search("wiring diagram", user_id)
        caption_results = [r for r in results if r.type == "image_caption"]
        if caption_results:
            r = caption_results[0]
            assert r.image_url is not None
            assert r.type == "image_caption"

    async def test_score_is_float(self, seeded_user_points, mock_embedder_query):
        user_id, _, _ = seeded_user_points
        results = await retriever.search("first aid", user_id)
        for r in results:
            assert isinstance(r.score, float)


class TestEmptyQuery:
    async def test_empty_string_returns_empty(self, mock_qdrant_client, mock_embedder_query):
        results = await retriever.search("", uuid.uuid4())
        assert results == []

    async def test_whitespace_only_returns_empty(self, mock_qdrant_client, mock_embedder_query):
        results = await retriever.search("   ", uuid.uuid4())
        assert results == []


class TestTypeMix:
    async def test_returns_both_text_and_caption(self, mixed_type_fixture, mock_embedder_query):
        user_id = mixed_type_fixture
        results = await retriever.search("test", user_id)
        types = {r.type for r in results}
        assert "text" in types
        assert "image_caption" in types

    async def test_ranked_by_score_descending(self, mixed_type_fixture, mock_embedder_query):
        user_id = mixed_type_fixture
        results = await retriever.search("test", user_id)
        for i in range(len(results) - 1):
            assert results[i].score >= results[i + 1].score

    async def test_uses_manual_chunks_collection(self, seeded_user_points, mock_embedder_query):
        user_id, _, _ = seeded_user_points
        results = await retriever.search("first aid", user_id)
        assert len(results) > 0
        assert settings.qdrant_collection == "manual_chunks"
