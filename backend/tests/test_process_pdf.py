import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from minio.error import S3Error

from app.db.models import Document, Image, User
from app.services.docling_parser import ExtractedImage, ParseResult
from app.services.image_captioner import ImageCaptionerError
from app.workers import tasks
from app.workers.tasks import process_pdf


@pytest.fixture(autouse=True)
def _no_backend_update_state():
    def _noop(*args, **kwargs):
        return None
    original = process_pdf.update_state
    process_pdf.update_state = _noop
    yield
    process_pdf.update_state = original


@pytest.fixture(autouse=True)
def _mock_minio_and_parser(monkeypatch, tmp_path, request):
    from app.services.minio_service import minio_service as _svc
    from app.services.embedder import Embedder, embedder as _emb

    _svc._client = MagicMock()
    _svc._ready = True

    fake_bytes = b"%PDF-1.4\nfake\n"

    def _fake_download(bucket, object_path, dest_dir):
        target = dest_dir / "input.pdf"
        target.write_bytes(fake_bytes)
        return target

    monkeypatch.setattr(tasks, "_download_pdf_to_temp", _fake_download)

    fake_result = ParseResult(page_count=2, markdown="# fake", images=[])

    def _fake_parse(pdf_path):
        return fake_result

    monkeypatch.setattr(tasks.docling_parser, "parse", _fake_parse)

    def _fake_caption(image_path):
        return f"caption for {Path(image_path).name}"

    monkeypatch.setattr(tasks.image_captioner, "caption", _fake_caption)

    if "TestEmbeddingPdf" not in request.node.nodeid:
        if "TestFailure" in request.node.nodeid or "TestNoLangfuse" in request.node.nodeid:
            monkeypatch.setattr(
                _emb, "chunk_markdown",
                lambda _texts: (_ for _ in ()).throw(ValueError("boom")),
            )
        else:
            monkeypatch.setattr(_emb, "upsert_points", lambda _points: None)
            monkeypatch.setattr(_emb, "chunk_markdown", lambda _texts: [])
            monkeypatch.setattr(
                _emb, "augment_text_with_captions",
                lambda chunks, _caps: [(c, c.text) for c in chunks],
            )
            monkeypatch.setattr(
                _emb, "embed_texts",
                lambda texts, *, prefix=None: [[0.01] * 768 for _ in texts],
            )
            monkeypatch.setattr(
                _emb, "build_text_point",
                lambda d, u, c, v: ("pid", v, {"stub": True}),
            )
            monkeypatch.setattr(
                _emb, "build_caption_point",
                lambda d, u, mp, cap, p, v, url: ("pid", v, {"stub": True}),
            )

    yield

    _svc._ready = False
    _svc._client = None


@pytest.fixture
def patched_engine(monkeypatch, sync_engine):
    monkeypatch.setattr(tasks, "_build_sync_engine", lambda: sync_engine)
    return sync_engine


@pytest.fixture
def make_document(sync_db_session):
    def _make(github_id: str = "u-1", status: str = "queued") -> Document:
        user = User(github_id=github_id, email=f"{github_id}@e.com", name="T")
        sync_db_session.add(user)
        sync_db_session.flush()
        doc = Document(
            user_id=user.id,
            filename="t.pdf",
            page_count=2,
            status=status,
            minio_path=f"temp/{user.id}/{uuid.uuid4()}/t.pdf",
        )
        sync_db_session.add(doc)
        sync_db_session.commit()
        return doc

    return _make


class TestRetryConfig:
    def test_max_retries_is_three(self):
        assert process_pdf.max_retries == 3

    def test_autoretry_for_includes_transient_errors(self):
        type_names = {t.__name__ for t in process_pdf.autoretry_for}
        assert "S3Error" in type_names
        assert "ConnectionError" in type_names
        assert "OSError" in type_names

    def test_retry_backoff_enabled(self):
        assert process_pdf.retry_backoff is True


class TestHappyPath:
    def test_marks_parsing_then_completed(
        self, celery_app, patched_engine, make_document, sync_db_session
    ):
        doc = make_document(status="queued")
        result = process_pdf.apply(args=[str(doc.id)]).get()

        assert result["status"] == "completed"
        assert result["document_id"] == str(doc.id)

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "completed"


class TestStateTransitions:
    def test_update_state_called_for_each_step(
        self, celery_app, patched_engine, make_document, monkeypatch
    ):
        calls = []

        def _record(*args, **kwargs):
            state = kwargs.get("state")
            meta = kwargs.get("meta")
            calls.append((state, meta))

        monkeypatch.setattr(process_pdf, "update_state", _record)

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        steps = [meta["step"] for _, meta in calls if meta and "step" in meta]
        assert steps[:5] == [
            "parsing",
            "parsing_pdf",
            "captioning_images",
            "embedding",
            "embedding",
        ]


class TestFailure:
    def test_marks_failed_on_unexpected_exception(
        self, celery_app, patched_engine, make_document, sync_db_session
    ):
        doc = make_document()
        with pytest.raises(ValueError, match="boom"):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "failed"

    def test_langfuse_error_event_emitted_on_failure(
        self,
        celery_app,
        patched_engine,
        make_document,
        sync_db_session,
        langfuse_monitor,
    ):
        _mon, mock_client = langfuse_monitor

        doc = make_document()
        with pytest.raises(ValueError):
            process_pdf.apply(args=[str(doc.id)]).get()

        mock_client.create_event.assert_called_once()
        kwargs = mock_client.create_event.call_args.kwargs
        assert kwargs["name"] == "process_pdf_error"
        assert kwargs["metadata"]["exception_type"] == "ValueError"
        assert kwargs["metadata"]["status"] == "failed"
        assert kwargs["metadata"]["document_id"] == str(doc.id)

    def test_langfuse_outage_does_not_break_failure_handling(
        self,
        celery_app,
        patched_engine,
        make_document,
        sync_db_session,
        langfuse_monitor,
    ):
        _mon, mock_client = langfuse_monitor
        mock_client.create_event.side_effect = ConnectionError("langfuse down")

        doc = make_document()
        with pytest.raises(ValueError):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "failed"


class TestNoLangfuse:
    def test_graceful_skip_when_keys_absent(
        self, celery_app, patched_engine, make_document, sync_db_session
    ):
        from app.services.langfuse_monitor import langfuse_monitor as _mon

        _mon._ready = False
        _mon._client = None

        doc = make_document()
        with pytest.raises(ValueError):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "failed"


class TestParsingPdf:
    def test_calls_docling_parser(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        seen_paths: list[Path] = []

        def _spy_parse(pdf_path):
            seen_paths.append(pdf_path)
            return ParseResult(page_count=3, markdown="# x", images=[])

        monkeypatch.setattr(tasks.docling_parser, "parse", _spy_parse)

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        assert len(seen_paths) == 1
        assert isinstance(seen_paths[0], Path)
        assert seen_paths[0].name == "input.pdf"

    def test_parse_cache_lifecycle(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        from app.workers import tasks as tasks_module

        fake = ParseResult(page_count=4, markdown="# cached", images=[])
        parse_called_with: list[Path] = []

        def _spy_parse(pdf_path):
            parse_called_with.append(pdf_path)
            return fake

        monkeypatch.setattr(tasks.docling_parser, "parse", _spy_parse)

        doc = make_document()
        tasks_module._parse_cache.pop(str(doc.id), None)

        process_pdf.apply(args=[str(doc.id)]).get()

        assert len(parse_called_with) == 1
        assert str(doc.id) not in tasks_module._parse_cache

    def test_corrupt_pdf_marks_failed(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        from app.services.docling_parser import DoclingParseError

        def _raise_parse(pdf_path):
            raise DoclingParseError("corrupt")

        monkeypatch.setattr(tasks.docling_parser, "parse", _raise_parse)

        doc = make_document()
        with pytest.raises(DoclingParseError, match="corrupt"):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "failed"


def _make_extracted_image(tmp_path: Path, page_number: int = 1, image_index: int = 0) -> ExtractedImage:
    img_path = tmp_path / f"page_{page_number}_{image_index}.png"
    img_path.write_bytes(b"\x89PNG\r\n\x1a\nfake image bytes")
    return ExtractedImage(
        page_number=page_number,
        image_index=image_index,
        local_path=str(img_path),
        width=10,
        height=10,
    )


def _patch_parse_with_images(monkeypatch, images: list[ExtractedImage]) -> None:
    result = ParseResult(page_count=2, markdown="# fake", images=images)
    monkeypatch.setattr(tasks.docling_parser, "parse", lambda _pdf_path: result)


class TestCaptioningPdf:
    def test_uploads_image_to_minio(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, tmp_path
    ):
        from app.services.minio_service import minio_service as _svc

        extracted = _make_extracted_image(tmp_path, page_number=1, image_index=0)
        _patch_parse_with_images(monkeypatch, [extracted])

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        assert _svc._client.put_object.called
        call_kwargs = _svc._client.put_object.call_args.kwargs
        assert call_kwargs["bucket_name"] == "manual-images"
        expected_path = f"images/{doc.user_id}/{doc.id}/page_1_img_0.png"
        assert call_kwargs["object_name"] == expected_path
        assert call_kwargs["length"] == len(Path(extracted.local_path).read_bytes())

    def test_inserts_image_row(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, tmp_path
    ):
        extracted = _make_extracted_image(tmp_path, page_number=2, image_index=1)
        _patch_parse_with_images(monkeypatch, [extracted])

        captured_caption = "ROUTER WIRING DIAGRAM"
        monkeypatch.setattr(
            tasks.image_captioner, "caption", lambda _path: captured_caption
        )

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        rows = sync_db_session.query(Image).filter_by(doc_id=doc.id).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.user_id == doc.user_id
        assert row.doc_id == doc.id
        assert row.caption == captured_caption
        assert row.minio_path == f"images/{doc.user_id}/{doc.id}/page_2_img_1.png"
        assert row.page_number == 2

    def test_inserts_multiple_image_rows(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, tmp_path
    ):
        img1 = _make_extracted_image(tmp_path, page_number=1, image_index=0)
        img2 = _make_extracted_image(tmp_path, page_number=2, image_index=1)
        _patch_parse_with_images(monkeypatch, [img1, img2])

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        rows = sync_db_session.query(Image).filter_by(doc_id=doc.id).order_by(Image.page_number).all()
        assert len(rows) == 2
        assert rows[0].page_number == 1
        assert rows[1].page_number == 2
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "completed"

    def test_marks_failed_on_captioner_error(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, tmp_path, langfuse_monitor
    ):
        _mon, mock_client = langfuse_monitor
        extracted = _make_extracted_image(tmp_path)
        _patch_parse_with_images(monkeypatch, [extracted])

        def _raise_captioner(_path):
            raise ImageCaptionerError("boom")

        monkeypatch.setattr(tasks.image_captioner, "caption", _raise_captioner)

        doc = make_document()
        with pytest.raises(ImageCaptionerError, match="boom"):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "failed"

        mock_client.create_event.assert_called_once()
        kwargs = mock_client.create_event.call_args.kwargs
        assert kwargs["name"] == "process_pdf_error"
        assert kwargs["metadata"]["exception_type"] == "ImageCaptionerError"

    def test_reports_captioned_progress(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, tmp_path
    ):
        img1 = _make_extracted_image(tmp_path, page_number=1, image_index=0)
        img2 = _make_extracted_image(tmp_path, page_number=1, image_index=1)
        _patch_parse_with_images(monkeypatch, [img1, img2])

        calls: list[tuple] = []

        def _record(*args, **kwargs):
            calls.append((kwargs.get("state"), kwargs.get("meta")))

        monkeypatch.setattr(process_pdf, "update_state", _record)

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        captioning_metas = [
            meta for _, meta in calls
            if meta and meta.get("step") == "captioning_images"
        ]
        assert any(
            m.get("captioned") == 1 and m.get("image_count") == 2
            for m in captioning_metas
        )
        assert any(
            m.get("captioned") == 2 and m.get("image_count") == 2
            for m in captioning_metas
        )

    def test_no_images_skips_captioning_loop(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        _patch_parse_with_images(monkeypatch, [])

        def _fail_caption(_path):
            raise AssertionError("caption should not be called when no images")

        monkeypatch.setattr(tasks.image_captioner, "caption", _fail_caption)

        doc = make_document()
        result = process_pdf.apply(args=[str(doc.id)]).get()

        assert result["status"] == "completed"
        sync_db_session.expire_all()
        rows = sync_db_session.query(Image).filter_by(doc_id=doc.id).all()
        assert rows == []


class TestEmbeddingPdf:
    def test_chunks_markdown_and_upserts(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, mock_embedder_model, mock_qdrant_upsert
    ):
        from app.services.embedder import Embedder, embedder as _emb

        page_texts = {1: "This is page one with content for embedding.", 2: "Page two content here also."}
        parse_with_text = ParseResult(
            page_count=2, markdown="# fake", images=[], page_texts=page_texts
        )
        monkeypatch.setattr(tasks.docling_parser, "parse", lambda _pdf_path: parse_with_text)

        seen_chunk_input: list[dict] = []

        def _spy_chunk(page_texts):
            seen_chunk_input.append(page_texts)
            return Embedder.chunk_markdown(_emb, page_texts)

        monkeypatch.setattr(_emb, "chunk_markdown", _spy_chunk)

        captured_points: list = []

        def _spy_upsert(points):
            captured_points.extend(points)

        monkeypatch.setattr(_emb, "upsert_points", _spy_upsert)

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        assert len(seen_chunk_input) == 1
        assert seen_chunk_input[0] == page_texts
        assert len(captured_points) > 0

    def test_text_point_payload_shape(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, mock_embedder_model, mock_qdrant_upsert
    ):
        from app.services.embedder import embedder as _emb

        page_texts = {1: "Single page with text content for embedding."}
        parse_with_text = ParseResult(
            page_count=1, markdown="# fake", images=[], page_texts=page_texts
        )
        monkeypatch.setattr(tasks.docling_parser, "parse", lambda _pdf_path: parse_with_text)

        captured_points: list = []

        def _spy_upsert(points):
            captured_points.extend(points)

        monkeypatch.setattr(_emb, "upsert_points", _spy_upsert)

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        text_points = [p for p in captured_points if p[2]["type"] == "text"]
        assert len(text_points) >= 1
        _pid, _vec, payload = text_points[0]
        assert payload["user_id"] == str(doc.user_id)
        assert payload["doc_id"] == str(doc.id)
        assert payload["type"] == "text"
        assert payload["content"] == "Single page with text content for embedding."
        assert payload["page_number"] == 1
        assert payload["image_url"] is None

    def test_caption_point_payload_shape(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, tmp_path, mock_embedder_model, mock_qdrant_upsert
    ):
        from app.services.embedder import embedder as _emb

        page_texts = {1: "Page with diagram.", 2: "Page two."}
        extracted = _make_extracted_image(tmp_path, page_number=1, image_index=0)
        parse_with_text = ParseResult(
            page_count=2, markdown="# fake", images=[extracted], page_texts=page_texts
        )
        monkeypatch.setattr(tasks.docling_parser, "parse", lambda _pdf_path: parse_with_text)

        monkeypatch.setattr(tasks.image_captioner, "caption", lambda _p: "Router wiring diagram")

        captured_points: list = []

        def _spy_upsert(points):
            captured_points.extend(points)

        monkeypatch.setattr(_emb, "upsert_points", _spy_upsert)

        from app.services.minio_service import minio_service as _minio

        def _fake_presigned(bucket, path, expires=900):
            return f"http://minio.test/{bucket}/{path}?expires={expires}"

        monkeypatch.setattr(_minio, "get_presigned_url", _fake_presigned)

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        caption_points = [p for p in captured_points if p[2]["type"] == "image_caption"]
        assert len(caption_points) == 1
        _pid, _vec, payload = caption_points[0]
        assert payload["user_id"] == str(doc.user_id)
        assert payload["doc_id"] == str(doc.id)
        assert payload["type"] == "image_caption"
        assert payload["content"] == "Router wiring diagram"
        assert payload["page_number"] == 1
        expected_path = f"images/{doc.user_id}/{doc.id}/page_1_img_0.png"
        assert payload["image_url"] == f"http://minio.test/manual-images/{expected_path}?expires=900"

    def test_embedding_input_is_augmented_with_captions(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, tmp_path, mock_embedder_model, mock_qdrant_upsert
    ):
        from app.services.embedder import embedder as _emb

        page_texts = {1: "Original chunk text for the diagram page here."}
        extracted = _make_extracted_image(tmp_path, page_number=1, image_index=0)
        parse_with_text = ParseResult(
            page_count=1, markdown="# fake", images=[extracted], page_texts=page_texts
        )
        monkeypatch.setattr(tasks.docling_parser, "parse", lambda _pdf_path: parse_with_text)

        monkeypatch.setattr(tasks.image_captioner, "caption", lambda _p: "A test diagram caption")

        embed_calls: list[list[str]] = []
        original_embed_texts = _emb.embed_texts

        def _spy_embed_texts(texts, *, prefix=None):
            embed_calls.append(list(texts))
            return original_embed_texts(texts, prefix=prefix) if prefix else original_embed_texts(texts)

        monkeypatch.setattr(_emb, "embed_texts", _spy_embed_texts)

        captured_points: list = []

        def _spy_upsert(points):
            captured_points.extend(points)

        monkeypatch.setattr(_emb, "upsert_points", _spy_upsert)

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        assert len(embed_calls) >= 1
        text_input = embed_calls[0]
        augmented_text = text_input[0]
        assert "[Figure: A test diagram caption]" in augmented_text
        assert "Original chunk text for the diagram page here." in augmented_text

        text_points = [p for p in captured_points if p[2]["type"] == "text"]
        assert len(text_points) >= 1
        text_payload = text_points[0][2]
        assert text_payload["content"] == "Original chunk text for the diagram page here."

    def test_completes_when_chunks_and_captions_present(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, tmp_path, mock_embedder_model, mock_qdrant_upsert
    ):
        page_texts = {1: "Content for embedding here on page one."}
        extracted = _make_extracted_image(tmp_path, page_number=1, image_index=0)
        parse_with_text = ParseResult(
            page_count=1, markdown="# fake", images=[extracted], page_texts=page_texts
        )
        monkeypatch.setattr(tasks.docling_parser, "parse", lambda _pdf_path: parse_with_text)

        monkeypatch.setattr(tasks.image_captioner, "caption", lambda _p: "Figure caption")

        doc = make_document()
        result = process_pdf.apply(args=[str(doc.id)]).get()

        assert result["status"] == "completed"
        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "completed"

    def test_skips_captions_with_empty_text(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, tmp_path, mock_embedder_model, mock_qdrant_upsert
    ):
        from app.services.embedder import embedder as _emb

        page_texts = {1: "Page with no real caption."}
        extracted = _make_extracted_image(tmp_path, page_number=1, image_index=0)
        parse_with_text = ParseResult(
            page_count=1, markdown="# fake", images=[extracted], page_texts=page_texts
        )
        monkeypatch.setattr(tasks.docling_parser, "parse", lambda _pdf_path: parse_with_text)

        monkeypatch.setattr(tasks.image_captioner, "caption", lambda _p: "")

        captured_points: list = []

        def _spy_upsert(points):
            captured_points.extend(points)

        monkeypatch.setattr(_emb, "upsert_points", _spy_upsert)

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        caption_points = [p for p in captured_points if p[2]["type"] == "image_caption"]
        assert caption_points == []


def _make_s3_error() -> S3Error:
    return S3Error(
        response=MagicMock(),
        code="NoSuchKey",
        message="missing",
        resource=None,
        request_id=None,
        host_id=None,
    )


@pytest.mark.slow
class TestAutoretry:
    def test_s3_error_does_not_immediately_mark_failed(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        def _raise_s3(*_args, **_kwargs):
            raise _make_s3_error()

        monkeypatch.setattr(tasks, "_download_pdf_to_temp", _raise_s3)

        doc = make_document()
        with pytest.raises(Exception):
            process_pdf.apply(args=[str(doc.id)]).get()

        sync_db_session.expire_all()
        refreshed = sync_db_session.get(Document, doc.id)
        assert refreshed.status == "parsing"

    def test_s3_error_retries_three_times(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        from celery.exceptions import MaxRetriesExceededError, Retry

        def _raise_s3(*_args, **_kwargs):
            raise _make_s3_error()

        monkeypatch.setattr(tasks, "_download_pdf_to_temp", _raise_s3)

        original_retry = process_pdf.retry
        retry_attempts = {"n": 0}

        def _counting_retry(*args, **kwargs):
            try:
                return original_retry(*args, **kwargs)
            except MaxRetriesExceededError:
                raise
            except Retry:
                retry_attempts["n"] += 1
                raise

        monkeypatch.setattr(process_pdf, "retry", _counting_retry)

        doc = make_document()
        with pytest.raises(Exception):
            process_pdf.apply(args=[str(doc.id)]).get()

        assert retry_attempts["n"] == 3


class TestChatEnabledFlag:
    async def test_sets_chat_enabled_on_happy_path(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, mock_redis_sync
    ):
        doc = make_document(status="queued")
        monkeypatch.setattr(tasks.redis_client, "set_sync", mock_redis_sync.set)
        process_pdf.apply(args=[str(doc.id)]).get()
        mock_redis_sync.set.assert_called_once()
        call_args = mock_redis_sync.set.call_args
        assert call_args[0][0] == f"chat_enabled:{doc.user_id}"
        assert call_args[0][1] == "1"
        assert call_args[1]["ex"] == 86400

    async def test_clears_chat_enabled_on_permanent_failure(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch, mock_redis_sync
    ):
        doc = make_document(status="queued")
        monkeypatch.setattr(tasks.redis_client, "delete_sync", mock_redis_sync.delete)
        def _fail_chunk(*args, **kwargs):
            raise RuntimeError("permanent failure")
        monkeypatch.setattr(tasks.embedder, "chunk_markdown", _fail_chunk)
        with pytest.raises(RuntimeError, match="permanent failure"):
            process_pdf.apply(args=[str(doc.id)]).get()
        mock_redis_sync.delete.assert_called_once()
        call_args = mock_redis_sync.delete.call_args
        assert call_args[0][0] == f"chat_enabled:{doc.user_id}"

    async def test_redis_outage_does_not_fail_task(
        self, celery_app, patched_engine, make_document, sync_db_session, monkeypatch
    ):
        doc = make_document(status="queued")
        def _raise(*args, **kwargs):
            raise ConnectionError("redis down")
        monkeypatch.setattr(tasks.redis_client, "set_sync", _raise)
        result = process_pdf.apply(args=[str(doc.id)]).get()
        assert result["status"] == "completed"


class TestIngestionTracing:
    def test_creates_ingestion_trace_on_success(
        self, celery_app, patched_engine, make_document, sync_db_session, langfuse_monitor
    ):
        _mon, mock_client = langfuse_monitor

        doc = make_document()
        process_pdf.apply(args=[str(doc.id)]).get()

        mock_client.trace.assert_called_once()
        trace_call_kwargs = mock_client.trace.call_args.kwargs
        assert trace_call_kwargs["name"] == "process_pdf"
        assert trace_call_kwargs["user_id"] == str(doc.user_id)
        assert trace_call_kwargs["metadata"]["document_id"] == str(doc.id)

        mock_client.span.assert_called()
        ingestion_calls = [
            c for c in mock_client.span.call_args_list
            if c.kwargs.get("name") == "ingestion"
        ]
        assert len(ingestion_calls) == 1
        ingestion_kwargs = ingestion_calls[0].kwargs
        assert ingestion_kwargs["metadata"]["document_id"] == str(doc.id)
        assert ingestion_kwargs["metadata"]["status"] == "completed"

    def test_records_error_on_failure(
        self,
        celery_app,
        patched_engine,
        make_document,
        sync_db_session,
        langfuse_monitor,
        monkeypatch,
    ):
        _mon, mock_client = langfuse_monitor

        def _fail_chunk(*args, **kwargs):
            raise RuntimeError("permanent failure")

        monkeypatch.setattr(tasks.embedder, "chunk_markdown", _fail_chunk)

        doc = make_document()
        with pytest.raises(RuntimeError, match="permanent failure"):
            process_pdf.apply(args=[str(doc.id)]).get()

        ingestion_calls = [
            c for c in mock_client.span.call_args_list
            if c.kwargs.get("name") == "ingestion"
        ]
        assert len(ingestion_calls) == 1
        ingestion_kwargs = ingestion_calls[0].kwargs
        assert ingestion_kwargs["metadata"]["status"] == "failed"
        assert ingestion_kwargs["error"] is not None
