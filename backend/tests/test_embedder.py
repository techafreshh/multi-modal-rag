import uuid
from unittest.mock import MagicMock, patch

import pytest
from qdrant_client.http import models as qmodels

from app.config import settings
from app.services.embedder import (
    EMBED_BATCH_SIZE,
    EMBEDDING_DIM,
    EMBEDDING_PREFIX_DOCUMENT,
    EMBEDDING_PREFIX_QUERY,
    Embedder,
    EmbedderError,
    TextChunk,
    embedder,
)


class TestChunkMarkdown:
    def test_empty_input_returns_empty_list(self):
        result = embedder.chunk_markdown({})
        assert result == []

    def test_splits_by_page(self, tiny_chapter_markdown):
        chunks = embedder.chunk_markdown(tiny_chapter_markdown)
        page_numbers = {c.page_number for c in chunks}
        assert page_numbers == {1, 2, 3}

    def test_preserves_page_numbers(self):
        page_texts = {3: "Page three content here.", 1: "Page one content here.", 2: "Page two content here."}
        chunks = embedder.chunk_markdown(page_texts)
        assert [c.page_number for c in chunks] == [1, 2, 3]

    def test_splits_by_h2_and_h3_headings(self):
        text = "## Section A\n\nFirst section content here.\n\n## Section B\n\nSecond section content here.\n\n### Sub B1\n\nSubsection content here."
        chunks = embedder.chunk_markdown({1: text})
        assert len(chunks) == 3
        assert all(c.text.startswith("##") or c.text.startswith("###") for c in chunks)

    def test_long_section_uses_char_window(self):
        long_text = "word " * 1000
        chunks = embedder.chunk_markdown({1: long_text})
        assert len(chunks) > 1
        for i in range(len(chunks) - 1):
            assert chunks[i + 1].text.startswith(chunks[i].text[:100])

    def test_skips_chunks_shorter_than_10_chars(self):
        page_texts = {1: "## H\n\nshort"}
        chunks = embedder.chunk_markdown(page_texts)
        assert all(len(c.text) >= 10 for c in chunks)


class TestAugmentWithCaptions:
    def test_no_captions_unchanged(self):
        chunks = [TextChunk(text="some chunk text", page_number=1)]
        result = embedder.augment_text_with_captions(chunks, {})
        assert result == [(chunks[0], "some chunk text")]

    def test_appends_figure_block_per_page(self):
        chunks = [TextChunk(text="page 2 chunk", page_number=2)]
        result = embedder.augment_text_with_captions(chunks, {2: ["A diagram"]})
        chunk, augmented = result[0]
        assert "[Figure: A diagram]" in augmented
        assert "page 2 chunk" in augmented

    def test_multiple_captions_same_page_concatenated(self):
        chunks = [TextChunk(text="page 4 chunk", page_number=4)]
        result = embedder.augment_text_with_captions(chunks, {4: ["First", "Second"]})
        _chunk, augmented = result[0]
        assert "[Figure: First]" in augmented
        assert "[Figure: Second]" in augmented

    def test_does_not_mutate_original_chunk_text(self):
        original = "page 1 chunk content here"
        chunks = [TextChunk(text=original, page_number=1)]
        embedder.augment_text_with_captions(chunks, {1: ["caption"]})
        assert chunks[0].text == original


class TestPointId:
    def test_same_inputs_same_id(self):
        doc_id = uuid.uuid4()
        id1 = embedder.point_id(doc_id, "text", "abc123")
        id2 = embedder.point_id(doc_id, "text", "abc123")
        assert id1 == id2

    def test_different_content_different_id(self):
        doc_id = uuid.uuid4()
        id1 = embedder.point_id(doc_id, "text", "abc")
        id2 = embedder.point_id(doc_id, "text", "xyz")
        assert id1 != id2

    def test_text_and_caption_disjoint(self):
        doc_id = uuid.uuid4()
        id1 = embedder.point_id(doc_id, "text", "same")
        id2 = embedder.point_id(doc_id, "image_caption", "same")
        assert id1 != id2


class TestEmbedTexts:
    def test_wraps_with_search_document_prefix(self, mock_embedder_model):
        _emb, fake_model = mock_embedder_model
        _emb.embed_texts(["hello", "world"])
        assert len(fake_model.calls) == 1
        wrapped_texts = fake_model.calls[0]["texts"]
        assert wrapped_texts == [
            f"{EMBEDDING_PREFIX_DOCUMENT}hello",
            f"{EMBEDDING_PREFIX_DOCUMENT}world",
        ]

    def test_returns_768d_vectors(self, mock_embedder_model):
        _emb, _fake = mock_embedder_model
        result = _emb.embed_texts(["hello"])
        assert len(result) == 1
        assert len(result[0]) == EMBEDDING_DIM

    def test_empty_list_returns_empty(self, mock_embedder_model):
        _emb, fake_model = mock_embedder_model
        result = _emb.embed_texts([])
        assert result == []
        assert fake_model.calls == []

    def test_batch_size_passed_to_model(self, mock_embedder_model):
        _emb, fake_model = mock_embedder_model
        _emb.embed_texts(["hello"])
        assert fake_model.calls[0]["kwargs"]["batch_size"] == EMBED_BATCH_SIZE

    def test_query_prefix_used_when_specified(self, mock_embedder_model):
        _emb, fake_model = mock_embedder_model
        _emb.embed_texts(["query text"], prefix=EMBEDDING_PREFIX_QUERY)
        assert fake_model.calls[0]["texts"] == [f"{EMBEDDING_PREFIX_QUERY}query text"]


class TestUpsertPoints:
    def test_calls_qdrant_upsert(self, mock_embedder_model, mock_qdrant_upsert):
        _emb, _fake_model = mock_embedder_model
        _emb, mock_client = mock_qdrant_upsert
        points = [
            ("pid1", [0.1] * EMBEDDING_DIM, {"user_id": "u", "type": "text"}),
            ("pid2", [0.2] * EMBEDDING_DIM, {"user_id": "u", "type": "image_caption"}),
        ]
        _emb.upsert_points(points)
        assert mock_client.upsert.call_count == 1
        call_kwargs = mock_client.upsert.call_args.kwargs
        assert len(call_kwargs["points"]) == 2
        assert all(isinstance(p, qmodels.PointStruct) for p in call_kwargs["points"])

    def test_uses_configured_collection(self, mock_embedder_model, mock_qdrant_upsert):
        _emb, _fake_model = mock_embedder_model
        _emb, mock_client = mock_qdrant_upsert
        points = [("pid1", [0.1] * EMBEDDING_DIM, {})]
        _emb.upsert_points(points)
        assert mock_client.upsert.call_args.kwargs["collection_name"] == settings.qdrant_collection
        assert settings.qdrant_collection == "manual_chunks"

    def test_wait_true(self, mock_embedder_model, mock_qdrant_upsert):
        _emb, _fake_model = mock_embedder_model
        _emb, mock_client = mock_qdrant_upsert
        points = [("pid1", [0.1] * EMBEDDING_DIM, {})]
        _emb.upsert_points(points)
        assert mock_client.upsert.call_args.kwargs["wait"] is True

    def test_empty_list_no_call(self, mock_embedder_model, mock_qdrant_upsert):
        _emb, _fake_model = mock_embedder_model
        _emb, mock_client = mock_qdrant_upsert
        _emb.upsert_points([])
        assert not mock_client.upsert.called


class TestConnectDisconnect:
    def test_lazy_loads_model(self):
        from app.services import embedder as embedder_module

        fake_st_module = MagicMock()
        fake_sentence_transformer = MagicMock()
        fake_st_module.SentenceTransformer = fake_sentence_transformer
        fake_sentence_transformer.return_value = MagicMock()

        fake_qdrant_client = MagicMock()

        import sys

        with patch.dict(sys.modules, {"sentence_transformers": fake_st_module}), \
             patch("app.services.embedder.QdrantClient", fake_qdrant_client):
            fresh = Embedder()
            fresh.connect()
            try:
                fake_sentence_transformer.assert_called_once_with(
                    settings.embedding_model,
                    device="cpu",
                )
                assert fresh._ready is True
                assert fresh._model is not None
            finally:
                fresh.disconnect()
        embedder_module.embedder._ready = False
        embedder_module.embedder._model = None

    def test_disconnect_clears_references(self):
        fresh = Embedder()
        fresh._model = MagicMock()
        fresh._qdrant = MagicMock()
        fresh._ready = True
        fresh.disconnect()
        assert fresh._ready is False
        assert fresh._model is None
        assert fresh._qdrant is None

    def test_ensure_connected_raises_when_not_ready(self):
        fresh = Embedder()
        with pytest.raises(EmbedderError, match="not connected"):
            fresh.embed_texts(["hello"])

    def test_upsert_points_raises_when_not_connected(self):
        fresh = Embedder()
        with pytest.raises(EmbedderError, match="not connected"):
            fresh.upsert_points([("pid", [0.0] * EMBEDDING_DIM, {})])

    def test_disconnect_safe_when_already_disconnected(self):
        fresh = Embedder()
        fresh.disconnect()
        fresh.disconnect()
        assert fresh._ready is False
