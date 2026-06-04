from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import settings
from app.services.qdrant_setup import qdrant_client
from app.services.redis_client import redis_client


@asynccontextmanager
async def lifespan(app: FastAPI):
    await qdrant_client.connect()
    await redis_client.connect()
    try:
        yield
    finally:
        await redis_client.disconnect()
        await qdrant_client.disconnect()


app = FastAPI(
    title="Multi-Modal RAG Manual Assistant",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    return {"status": "ok", "version": "0.1.0"}
