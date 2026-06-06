from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import settings
from app.routers import upload
from app.services.minio_service import minio_service
from app.services.qdrant_setup import qdrant_client
from app.services.redis_client import redis_client


@asynccontextmanager
async def lifespan(app: FastAPI):
    await qdrant_client.connect()
    await redis_client.connect()
    minio_service.connect()
    try:
        yield
    finally:
        minio_service.disconnect()
        await redis_client.disconnect()
        await qdrant_client.disconnect()


app = FastAPI(
    title="Multi-Modal RAG Manual Assistant",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(upload.router)


@app.get("/health")
async def health():
    return {"status": "ok", "version": "0.1.0"}
