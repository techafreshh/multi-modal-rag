import shutil
import tempfile
import time
import uuid
from pathlib import Path

from celery.utils.log import get_task_logger
from minio.error import S3Error
from sqlalchemy import URL, create_engine, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.engine import make_url

from app.config import settings
from app.db.models import Document, Image
from app.services.docling_parser import ParseResult, docling_parser
from app.services.image_captioner import image_captioner
from app.services.langfuse_monitor import langfuse_monitor
from app.services.minio_service import minio_service
from celery_worker import app

logger = get_task_logger(__name__)

_parse_cache: dict[str, ParseResult] = {}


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


def _download_pdf_to_temp(bucket: str, object_path: str, dest_dir: Path) -> Path:
    client = minio_service._ensure_connected()
    target = dest_dir / "input.pdf"
    client.fget_object(bucket_name=bucket, object_name=object_path, file_path=str(target))
    return target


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
    workdir: Path | None = None
    try:
        with Session(engine) as session:
            doc = session.get(Document, uuid.UUID(document_id))
            if doc is None:
                raise ValueError(f"Document {document_id} not found")

            self.update_state(
                state="PROGRESS",
                meta={"step": "parsing", "current": 1, "total": 5},
            )
            doc.status = "parsing"
            session.commit()

            workdir = Path(tempfile.mkdtemp(prefix=f"docling_{document_id}_"))
            pdf_path = _download_pdf_to_temp(
                settings.minio_bucket_temp,
                doc.minio_path,
                workdir,
            )
            self.update_state(
                state="PROGRESS",
                meta={
                    "step": "parsing_pdf",
                    "current": 2,
                    "total": 5,
                    "page_count": doc.page_count,
                },
            )
            parse_result = docling_parser.parse(pdf_path)
            _parse_cache[str(document_id)] = parse_result

            self.update_state(
                state="PROGRESS",
                meta={
                    "step": "captioning_images",
                    "current": 3,
                    "total": 5,
                    "image_count": len(parse_result.images),
                },
            )
            for idx, image in enumerate(parse_result.images, start=1):
                image_bytes = Path(image.local_path).read_bytes()
                object_name = (
                    f"images/{doc.user_id}/{doc.id}/"
                    f"page_{image.page_number}_img_{image.image_index}.png"
                )
                minio_service.upload_file(
                    settings.minio_bucket_images,
                    object_name,
                    image_bytes,
                    len(image_bytes),
                )
                caption_text = image_captioner.caption(image.local_path)
                image_row = Image(
                    user_id=doc.user_id,
                    doc_id=doc.id,
                    minio_path=object_name,
                    caption=caption_text,
                    page_number=image.page_number,
                )
                session.add(image_row)
                session.flush()
                self.update_state(
                    state="PROGRESS",
                    meta={
                        "step": "captioning_images",
                        "current": 3,
                        "total": 5,
                        "image_count": len(parse_result.images),
                        "captioned": idx,
                    },
                )
            session.commit()

            self.update_state(
                state="PROGRESS",
                meta={"step": "embedding", "current": 4, "total": 5},
            )
            time.sleep(0.01)

            doc.status = "completed"
            session.commit()
    except (S3Error, ConnectionError, OSError) as exc:
        self.update_state(
            state="RETRY",
            meta={"step": "retrying", "error": str(exc)},
        )
        raise
    except Exception as exc:
        with Session(engine) as session:
            failed_doc = session.get(Document, uuid.UUID(document_id))
            if failed_doc is not None:
                failed_doc.status = "failed"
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
        _parse_cache.pop(str(document_id), None)
        if workdir is not None and workdir.exists():
            shutil.rmtree(workdir, ignore_errors=True)
        engine.dispose()

    self.update_state(
        state="SUCCESS",
        meta={"step": "completed", "current": 5, "total": 5},
    )
    return {"document_id": document_id, "status": "completed"}
