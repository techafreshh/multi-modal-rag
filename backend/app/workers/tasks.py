import asyncio
import uuid

from sqlalchemy import update

from app.db.engine import AsyncSessionFactory
from app.db.models import Document
from celery_worker import app


async def _mark_parsing(document_id: str) -> None:
    async with AsyncSessionFactory() as session:
        await session.execute(
            update(Document)
            .where(Document.id == uuid.UUID(document_id))
            .values(status="parsing")
        )
        await session.commit()


@app.task(name="app.workers.tasks.process_pdf", bind=True, max_retries=0)
def process_pdf(self, document_id: str) -> dict:
    asyncio.run(_mark_parsing(document_id))
    return {"document_id": document_id, "status": "parsing"}
