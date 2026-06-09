import base64
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
from fakeredis import aioredis as fakeredis
from jose import jwt
from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import Base
from app.db.engine import get_session
from app.services.docling_parser import ExtractedImage
from app.services.qdrant_setup import QdrantClientWrapper
from app.services.redis_client import RedisClient

TEST_NEXTAUTH_SECRET = "test-secret-key-for-jwt-signing"

_TINY_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAA"
    "DUlEQVR4nGNgYGBgAAAABQABh6FO1AAAAABJRU5ErkJggg=="
)


@pytest.fixture
def tiny_png_bytes() -> bytes:
    return base64.b64decode(_TINY_PNG_BASE64)


@pytest.fixture
def tmp_image_path(tmp_path: Path, tiny_png_bytes: bytes) -> Path:
    target = tmp_path / "img.png"
    target.write_bytes(tiny_png_bytes)
    return target


@pytest.fixture
def mock_image_captioner(monkeypatch):
    from app.services.image_captioner import image_captioner as _svc

    def _fake_caption(image_path):
        path = Path(image_path)
        return f"caption for {path.name}"

    monkeypatch.setattr(_svc, "caption", _fake_caption)
    yield _svc


@pytest.fixture
def mock_httpx_post(monkeypatch):
    from app.services import image_captioner as captioner_module

    calls: list[dict] = []
    responses: list[MagicMock | Exception] = []

    def _fake_post(self, url, json=None, headers=None, **kwargs):
        calls.append({"url": url, "json": json, "headers": headers})
        if not responses:
            raise RuntimeError("mock_httpx_post: no response queued")
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(captioner_module.httpx.Client, "post", _fake_post)

    def _queue(response):
        responses.append(response)

    return {"queue": _queue, "calls": calls, "responses": responses}


@pytest.fixture
def tiny_pdf_bytes():
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.draw_rect(pymupdf.Rect(100, 100, 200, 200))
    page.insert_text(pymupdf.Point(50, 50), "hello")
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 10), 0)
    pix.clear_with(255)
    img_data = pix.tobytes("png")
    page.insert_image(pymupdf.Rect(50, 200, 100, 250), stream=img_data)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def multipage_pdf_bytes():
    import pymupdf

    doc = pymupdf.open()
    for i in range(2):
        page = doc.new_page(width=612, height=792)
        page.insert_text(pymupdf.Point(50, 50), f"page {i + 1}")
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 10), 0)
        pix.clear_with(255)
        img_data = pix.tobytes("png")
        page.insert_image(pymupdf.Rect(50, 200, 100, 250), stream=img_data)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def tmp_pdf_path(tmp_path, tiny_pdf_bytes):
    target = tmp_path / "input.pdf"
    target.write_bytes(tiny_pdf_bytes)
    return target


@pytest.fixture
def mock_minio_fget_object(monkeypatch):
    from app.services.minio_service import minio_service as _svc

    _svc._client = MagicMock()
    _svc._ready = True

    def _fake_fget_object(bucket_name, object_name, file_path):
        Path(file_path).write_bytes(b"%PDF-1.4\nfake\n")

    original_fget = getattr(_svc._client, "fget_object", None)
    _svc._client.fget_object = _fake_fget_object
    yield _svc

    _svc._ready = False
    _svc._client = None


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


@pytest.fixture(scope="session")
def celery_app():
    from celery_worker import app as _app

    saved = {
        "task_always_eager": _app.conf.task_always_eager,
        "task_store_eager_result": _app.conf.task_store_eager_result,
    }
    _app.conf.task_always_eager = True
    _app.conf.task_store_eager_result = False
    yield _app
    _app.conf.task_always_eager = saved["task_always_eager"]
    _app.conf.task_store_eager_result = saved["task_store_eager_result"]


@pytest.fixture
def langfuse_monitor():
    from app.services.langfuse_monitor import langfuse_monitor as _mon

    mock = MagicMock()
    _mon._client = mock
    _mon._ready = True
    yield _mon, mock
    _mon._ready = False
    _mon._client = None


@pytest.fixture
def celery_inspect(monkeypatch):
    from celery_worker import app as _app

    inspect_mock = MagicMock()
    inspect_mock.return_value.ping.return_value = {
        "celery@worker1": {"ok": "pong"}
    }
    monkeypatch.setattr(_app.control, "inspect", inspect_mock)
    return inspect_mock


@pytest.fixture
def sync_engine(tmp_path):
    from sqlalchemy import create_engine

    from app.db import Base

    db_file = tmp_path / "test_sync.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def sync_db_session(sync_engine):
    from sqlalchemy.orm import sessionmaker

    SessionFactory = sessionmaker(bind=sync_engine, expire_on_commit=False)
    session = SessionFactory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def mock_embedder_model(monkeypatch):
    from app.services import embedder as embedder_module
    from app.services.embedder import EMBEDDING_DIM

    class _FakeVector:
        def __init__(self, value: float) -> None:
            self._value = value

        def tolist(self) -> list[float]:
            return [self._value] * EMBEDDING_DIM

    class _FakeModel:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def encode(self, texts, **kwargs):
            self.calls.append({"texts": list(texts), "kwargs": dict(kwargs)})
            return [_FakeVector(0.01) for _ in texts]

    fake_model = _FakeModel()
    saved_qdrant = embedder_module.embedder._qdrant
    embedder_module.embedder._model = fake_model
    if saved_qdrant is None:
        embedder_module.embedder._qdrant = MagicMock()
    embedder_module.embedder._ready = True
    yield embedder_module.embedder, fake_model

    embedder_module.embedder._ready = False
    embedder_module.embedder._model = None
    embedder_module.embedder._qdrant = saved_qdrant


@pytest.fixture
def mock_qdrant_upsert(monkeypatch):
    from app.services import embedder as embedder_module

    mock_client = MagicMock()
    saved_model = embedder_module.embedder._model
    embedder_module.embedder._qdrant = mock_client
    if saved_model is None:
        embedder_module.embedder._model = MagicMock()
    embedder_module.embedder._ready = True
    yield embedder_module.embedder, mock_client

    embedder_module.embedder._ready = False
    embedder_module.embedder._qdrant = None
    embedder_module.embedder._model = saved_model


@pytest_asyncio.fixture
async def mock_qdrant_client(monkeypatch, qdrant_client):
    from app.services import retriever as retriever_module

    monkeypatch.setattr(retriever_module, "qdrant_client", qdrant_client)
    yield qdrant_client


@pytest.fixture
def mock_embedder_query(monkeypatch):
    from app.services import embedder as embedder_module
    from app.services.embedder import EMBEDDING_DIM

    def _fake_embed(texts, prefix=""):
        return [[0.01] * EMBEDDING_DIM for _ in texts]

    monkeypatch.setattr(embedder_module.embedder, "embed_texts", _fake_embed)
    yield embedder_module.embedder


@pytest_asyncio.fixture
async def seeded_user_points(qdrant_client, monkeypatch):
    from app.services.embedder import EMBEDDING_DIM
    from app.services import retriever as retriever_module

    monkeypatch.setattr(retriever_module, "qdrant_client", qdrant_client)

    user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    other_doc_id = uuid.uuid4()
    client = qdrant_client.get_client()

    vectors = [[float(i + j) / (EMBEDDING_DIM * 10) for i in range(EMBEDDING_DIM)] for j in range(5)]

    points = [
        {
            "id": uuid.uuid4().hex,
            "vector": vectors[0],
            "payload": {"user_id": str(user_id), "doc_id": str(doc_id), "type": "text", "content": "first aid instruction", "page_number": 1, "image_url": None},
        },
        {
            "id": uuid.uuid4().hex,
            "vector": vectors[1],
            "payload": {"user_id": str(user_id), "doc_id": str(doc_id), "type": "text", "content": "assembly guide step two", "page_number": 2, "image_url": None},
        },
        {
            "id": uuid.uuid4().hex,
            "vector": vectors[2],
            "payload": {"user_id": str(user_id), "doc_id": str(doc_id), "type": "image_caption", "content": "Figure showing the wiring diagram", "page_number": 3, "image_url": "http://minio/images/presigned.jpg"},
        },
        {
            "id": uuid.uuid4().hex,
            "vector": vectors[3],
            "payload": {"user_id": str(other_user_id), "doc_id": str(other_doc_id), "type": "text", "content": "other user manual page", "page_number": 1, "image_url": None},
        },
        {
            "id": uuid.uuid4().hex,
            "vector": vectors[4],
            "payload": {"user_id": str(other_user_id), "doc_id": str(other_doc_id), "type": "image_caption", "content": "other user diagram", "page_number": 2, "image_url": "http://minio/images/other.jpg"},
        },
    ]

    from qdrant_client.http import models as qmodels

    structs = [
        qmodels.PointStruct(id=p["id"], vector=p["vector"], payload=p["payload"])
        for p in points
    ]
    await client.upsert(collection_name="manual_chunks", points=structs, wait=True)

    yield user_id, other_user_id, {"user_points": 3, "other_points": 2, "doc_id": doc_id, "other_doc_id": other_doc_id}

    await client.delete(
        collection_name="manual_chunks",
        points_selector=qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="doc_id",
                    match=qmodels.MatchValue(value=str(doc_id)),
                )
            ]
        ),
        wait=True,
    )
    await client.delete(
        collection_name="manual_chunks",
        points_selector=qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="doc_id",
                    match=qmodels.MatchValue(value=str(other_doc_id)),
                )
            ]
        ),
        wait=True,
    )


@pytest.fixture
def tiny_chapter_markdown() -> dict[int, str]:
    return {
        1: "# Chapter 1\n\nThis is a short paragraph on page one for testing.",
        2: (
            "## Section A\n\n"
            "First section content with more than ten characters.\n\n"
            "## Section B\n\n"
            "Second section content with more than ten characters.\n\n"
            "### Subsection B1\n\n"
            "Subsection content here."
        ),
        3: ("Long section text that exceeds the char window threshold. " * 60),
    }


@pytest.fixture
def tiny_extracted_image(tmp_path: Path, tiny_png_bytes: bytes) -> ExtractedImage:
    img_path = tmp_path / "page_1_0.png"
    img_path.write_bytes(tiny_png_bytes)
    return ExtractedImage(
        page_number=1,
        image_index=0,
        local_path=str(img_path),
        width=1,
        height=1,
    )

@pytest.fixture
def mock_celery_result_backend(monkeypatch):
    from celery_worker import app as celery_app
    from unittest.mock import MagicMock

    results = {}

    def mock_async_result(task_id):
        mock = MagicMock()
        mock.status = results.get(task_id, {}).get("status", "PENDING")
        mock.info = results.get(task_id, {}).get("info", None)
        return mock

    monkeypatch.setattr(celery_app, "AsyncResult", mock_async_result)
    yield results

@pytest.fixture
def mock_redis_sync(monkeypatch):
    from app.services import redis_client as redis_module
    from unittest.mock import MagicMock

    mock_sync_client = MagicMock()
    mock_sync_client.set.return_value = True
    mock_sync_client.delete.return_value = True

    def mock_set_sync(key, value, ex=None):
        return mock_sync_client.set(key, value, ex=ex)

    def mock_delete_sync(key):
        return mock_sync_client.delete(key)

    monkeypatch.setattr(redis_module.redis_client, "set_sync", mock_set_sync)
    monkeypatch.setattr(redis_module.redis_client, "delete_sync", mock_delete_sync)
    yield mock_sync_client
