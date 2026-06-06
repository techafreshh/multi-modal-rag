import time
import uuid

from celery.utils.log import get_task_logger
from minio.error import S3Error
from sqlalchemy import URL, create_engine, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.engine import make_url

from app.config import settings
from app.db.models import Document
from app.services.langfuse_monitor import langfuse_monitor
from celery_worker import app

logger = get_task_logger(__name__)


def _build_sync_engine() -> Engine:
    src = make_url(settings.database_url)
    sync_url = URL.create(
        drivername="postgresql",
        username=src.username,
        password=src.password,
        host=src.host,
        port=src.port,
        database=src.database,
    )
    return create_engine(sync_url, pool_pre_ping=True)


@app.task(
    name="app.workers.tasks.process_pdf",
    bind=True,
    autoretry_for=(S3Error, ConnectionError, OSError),
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=3,
    acks_late=True,
)
def process_pdf(self, document_id: str) -> dict:
    engine = _build_sync_engine()
    try:
        with Session(engine) as session:
            self.update_state(
                state="PROGRESS",
                meta={"step": "parsing", "current": 1, "total": 5},
            )
            session.execute(
                update(Document)
                .where(Document.id == uuid.UUID(document_id))
                .values(status="parsing")
            )
            session.commit()

            self.update_state(
                state="PROGRESS",
                meta={"step": "parsing_pdf", "current": 2, "total": 5},
            )
            time.sleep(0.01)

            self.update_state(
                state="PROGRESS",
                meta={"step": "captioning", "current": 3, "total": 5},
            )
            time.sleep(0.01)

            self.update_state(
                state="PROGRESS",
                meta={"step": "embedding", "current": 4, "total": 5},
            )
            time.sleep(0.01)

            session.execute(
                update(Document)
                .where(Document.id == uuid.UUID(document_id))
                .values(status="completed")
            )
            session.commit()
    except (S3Error, ConnectionError, OSError) as exc:
        self.update_state(
            state="RETRY",
            meta={"step": "retrying", "error": str(exc)},
        )
        raise
    except Exception as exc:
        with Session(engine) as session:
            session.execute(
                update(Document)
                .where(Document.id == uuid.UUID(document_id))
                .values(status="failed")
            )
            session.commit()
        langfuse_monitor.record_task_error(
            "process_pdf",
            document_id,
            exc,
            metadata={"status": "failed"},
        )
        self.update_state(state="FAILURE", meta={"error": str(exc)})
        raise
    finally:
        engine.dispose()

    self.update_state(
        state="SUCCESS",
        meta={"step": "completed", "current": 5, "total": 5},
    )
    return {"document_id": document_id, "status": "completed"}
