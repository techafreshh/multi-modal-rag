import shutil
import tempfile
import time
import uuid
from pathlib import Path

from celery.utils.log import get_task_logger
from minio.error import S3Error
from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.engine import make_url

from app.config import settings
from app.db.models import Document, Image
from app.services.docling_parser import ParseResult, docling_parser
from app.services.embedder import embedder
from app.services.image_captioner import image_captioner
from app.services.langfuse_monitor import langfuse_monitor
from app.services.minio_service import minio_service
from app.services.redis_client import redis_client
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
    task_start = time.monotonic()
    trace_id: str | None = None
    try:
        with Session(engine) as session:
            doc = session.get(Document, uuid.UUID(document_id))
            if doc is None:
                raise ValueError(f"Document {document_id} not found")

            trace_id = langfuse_monitor.start_trace(
                name="process_pdf",
                user_id=str(doc.user_id),
                metadata={
                    "document_id": document_id,
                    "filename": doc.filename,
                    "page_count": doc.page_count,
                },
            )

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
            chunks = embedder.chunk_markdown(parse_result.page_texts)

            image_rows = (
                session.query(Image)
                .filter(Image.doc_id == doc.id)
                .order_by(Image.page_number, Image.id)
                .all()
            )
            captions_by_page: dict[int, list[str]] = {}
            for row in image_rows:
                if row.caption and row.caption.strip():
                    captions_by_page.setdefault(row.page_number, []).append(row.caption)

            pairs = embedder.augment_text_with_captions(chunks, captions_by_page)

            self.update_state(
                state="PROGRESS",
                meta={
                    "step": "embedding",
                    "current": 4,
                    "total": 5,
                    "chunk_count": len(pairs),
                    "caption_count": len(image_rows),
                },
            )

            points: list[tuple[str, list[float], dict]] = []
            if pairs:
                embedding_inputs = [_inp for _chunk, _inp in pairs]
                vectors = embedder.embed_texts(embedding_inputs)
                for (chunk, _inp), vec in zip(pairs, vectors):
                    points.append(
                        embedder.build_text_point(doc.id, doc.user_id, chunk, vec)
                    )

            for row in image_rows:
                if not row.caption or not row.caption.strip():
                    continue
                vec = embedder.embed_texts([row.caption])[0]
                presigned = minio_service.get_presigned_url(
                    settings.minio_bucket_images, row.minio_path
                )
                points.append(
                    embedder.build_caption_point(
                        doc.id, doc.user_id, row.minio_path, row.caption, row.page_number, vec, presigned
                    )
                )

            embedder.upsert_points(points)

            self.update_state(
                state="PROGRESS",
                meta={
                    "step": "embedding",
                    "current": 4,
                    "total": 5,
                    "chunks_embedded": len(pairs),
                    "captions_embedded": len(image_rows),
                },
            )

            doc.status = "completed"
            session.commit()
            try:
                redis_client.set_sync(f"chat_enabled:{doc.user_id}", "1", ex=86400)
            except Exception as exc:
                logger.warning("Failed to set chat_enabled for user %s: %s", doc.user_id, exc)

            ingestion_latency = (time.monotonic() - task_start) * 1000
            langfuse_monitor.trace_ingestion(
                document_id=document_id,
                user_id=str(doc.user_id),
                chunks_embedded=len(pairs),
                captions_embedded=len(image_rows),
                latency_ms=ingestion_latency,
                trace_id=trace_id,
            )
    except (S3Error, ConnectionError, OSError) as exc:
        self.update_state(
            state="RETRY",
            meta={"step": "retrying", "error": str(exc)},
        )
        raise
    except Exception as exc:
        ingestion_latency = (time.monotonic() - task_start) * 1000
        langfuse_monitor.trace_ingestion(
            document_id=document_id,
            user_id="unknown",
            chunks_embedded=0,
            captions_embedded=0,
            latency_ms=ingestion_latency,
            error=str(exc),
            trace_id=trace_id,
        )
        with Session(engine) as session:
            failed_doc = session.get(Document, uuid.UUID(document_id))
            if failed_doc is not None:
                failed_doc.status = "failed"
                session.commit()
                try:
                    redis_client.delete_sync(f"chat_enabled:{failed_doc.user_id}")
                except Exception as redis_exc:
                    logger.warning("Failed to clear chat_enabled for user %s: %s", failed_doc.user_id, redis_exc)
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
