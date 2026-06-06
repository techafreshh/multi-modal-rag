from urllib.parse import urlparse, urlunparse

from celery import Celery

from app.config import settings


def _result_backend_url() -> str:
    parts = urlparse(settings.redis_url)
    return urlunparse(parts._replace(path=f"/{settings.celery_result_db}"))


app = Celery(
    "rag_worker",
    broker=settings.redis_url,
    backend=_result_backend_url(),
)

app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=600,
    task_soft_time_limit=540,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=50,
    worker_send_task_events=True,
    task_send_sent_event=True,
    task_default_queue="default",
    task_default_exchange="default",
    broker_connection_retry_on_startup=True,
    result_expires=3600,
)

app.autodiscover_tasks(["app.workers"])
