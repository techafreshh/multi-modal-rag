import asyncio
import logging
import uuid

from pydantic import BaseModel
from qdrant_client.http import models as qmodels

from app.config import settings
from app.services.embedder import EMBEDDING_PREFIX_QUERY, embedder
from app.services.qdrant_setup import qdrant_client

logger = logging.getLogger(__name__)


class RetrievalResult(BaseModel):
    content: str
    page_number: int
    type: str
    image_url: str | None
    doc_id: str
    score: float


class Retriever:
    async def search(
        self,
        query: str,
        user_id: uuid.UUID,
        top_k: int | None = None,
    ) -> list[RetrievalResult]:
        if not query or not query.strip():
            return []
        k = top_k if top_k is not None else settings.retrieval_top_k
        vectors = await asyncio.to_thread(
            embedder.embed_texts, [query], prefix=EMBEDDING_PREFIX_QUERY
        )
        query_vector = vectors[0]
        client = qdrant_client.get_client()
        user_filter = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_id",
                    match=qmodels.MatchValue(value=str(user_id)),
                )
            ]
        )
        response = await client.query_points(
            collection_name=settings.qdrant_collection,
            query=query_vector,
            query_filter=user_filter,
            limit=k,
            with_payload=True,
        )
        return [self._to_result(p) for p in response.points]

    @staticmethod
    def _to_result(point) -> RetrievalResult:
        payload = point.payload or {}
        return RetrievalResult(
            content=str(payload.get("content", "")),
            page_number=int(payload.get("page_number", 0)),
            type=str(payload.get("type", "text")),
            image_url=payload.get("image_url"),
            doc_id=str(payload.get("doc_id", "")),
            score=float(point.score) if point.score is not None else 0.0,
        )


retriever = Retriever()
