import logging
from contextlib import asynccontextmanager

from celery.signals import worker_ready, worker_shutdown
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import settings
from app.errors import AppError
from app.routers import chat, documents, health, upload
from app.services.embedder import embedder
from app.services.image_captioner import image_captioner
from app.services.langfuse_monitor import langfuse_monitor
from app.services.minio_service import minio_service
from app.services.qdrant_setup import qdrant_client
from app.services.redis_client import redis_client
from celery_worker import app as celery_app

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await qdrant_client.connect()
    await redis_client.connect()
    minio_service.connect()
    langfuse_monitor.connect()
    embedder.connect()
    try:
        yield
    finally:
        embedder.disconnect()
        langfuse_monitor.disconnect()
        minio_service.disconnect()
        await redis_client.disconnect()
        await qdrant_client.disconnect()


app = FastAPI(
    title="Multi-Modal RAG Manual Assistant",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(upload.router)
app.include_router(chat.router)
app.include_router(documents.router)


@app.exception_handler(AppError)
async def _app_error_handler(request: Request, exc: AppError):
    body = {
        "detail": exc.message,
        "code": exc.code.value,
        "retry_after": exc.retry_after,
    }
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else {}
    try:
        langfuse_monitor.record_http_error(
            status_code=exc.status_code,
            code=exc.code.value,
            message=exc.message,
            path=str(request.url.path),
            user_id=str(request.state.user_id) if hasattr(request.state, "user_id") else None,
        )
    except Exception:
        logger.warning("Langfuse HTTP error logging failed", exc_info=True)
    return JSONResponse(status_code=exc.status_code, content=body, headers=headers)


@worker_ready.connect
def _on_worker_ready(sender=None, **kwargs):
    image_captioner.connect()
    embedder.connect()
    logger.info("celery worker ready: %s", sender)


@worker_shutdown.connect
def _on_worker_shutdown(sender=None, **kwargs):
    image_captioner.disconnect()
    embedder.disconnect()
    logger.info("celery worker shutting down: %s", sender)
