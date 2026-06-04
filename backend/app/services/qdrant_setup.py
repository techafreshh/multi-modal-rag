from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qmodels

from app.config import settings


DISTANCE = qmodels.Distance.COSINE


class QdrantClientWrapper:
    def __init__(self) -> None:
        self._client: AsyncQdrantClient | None = None
        self._ready: bool = False

    async def connect(self) -> None:
        self._client = AsyncQdrantClient(url=settings.qdrant_url)
        await self._client.get_collections()
        await self.setup_collection()
        self._ready = True

    async def disconnect(self) -> None:
        self._ready = False
        if self._client:
            await self._client.close()
            self._client = None

    def get_client(self) -> AsyncQdrantClient:
        self._ensure_connected()
        return self._client  # type: ignore[return-value]

    async def setup_collection(self) -> None:
        client = self._ensure_connected()
        name = settings.qdrant_collection

        if not await client.collection_exists(collection_name=name):
            await client.create_collection(
                collection_name=name,
                vectors_config=qmodels.VectorParams(
                    size=settings.qdrant_vector_size,
                    distance=DISTANCE,
                ),
            )

        await self._ensure_payload_index(client, name, "user_id", qmodels.PayloadSchemaType.KEYWORD)
        await self._ensure_payload_index(client, name, "doc_id", qmodels.PayloadSchemaType.KEYWORD)

    @staticmethod
    async def _ensure_payload_index(
        client: AsyncQdrantClient,
        collection: str,
        field: str,
        schema: qmodels.PayloadSchemaType,
    ) -> None:
        info = await client.get_collection(collection_name=collection)
        existing = (info.payload_schema or {}).get(field)
        if existing is None:
            await client.create_payload_index(
                collection_name=collection,
                field_name=field,
                field_schema=schema,
            )

    def _ensure_connected(self) -> AsyncQdrantClient:
        if not self._ready or self._client is None:
            raise RuntimeError("Qdrant client not connected")
        return self._client  # type: ignore[return-value]


qdrant_client = QdrantClientWrapper()
