from pathlib import Path

import pytest

from app.services.docling_parser import (
    DoclingParseError,
    ExtractedImage,
    ParseResult,
    docling_parser,
)


pytestmark = pytest.mark.slow


class TestParseReturnsMarkdown:
    def test_returns_non_empty_markdown(self, tmp_pdf_path):
        result = docling_parser.parse(tmp_pdf_path)
        assert result.markdown != ""
        assert result.page_count == 1

    def test_page_count_matches_pdf(self, tmp_pdf_path):
        result = docling_parser.parse(tmp_pdf_path)
        assert result.page_count == 1


class TestParseExtractsImages:
    def test_finds_embedded_image(self, tmp_pdf_path):
        result = docling_parser.parse(tmp_pdf_path)
        assert len(result.images) >= 1
        first = result.images[0]
        assert first.width > 0
        assert first.height > 0
        assert Path(first.local_path).exists()

    def test_image_page_number_is_positive(self, tmp_pdf_path):
        result = docling_parser.parse(tmp_pdf_path)
        assert all(img.page_number >= 1 for img in result.images)


class TestParsePreservesPageNumbers:
    def test_multipage_pdf_page_numbers_in_range(self, tmp_path, multipage_pdf_bytes):
        pdf_path = tmp_path / "multi.pdf"
        pdf_path.write_bytes(multipage_pdf_bytes)
        result = docling_parser.parse(pdf_path)
        for img in result.images:
            assert 1 <= img.page_number <= result.page_count


class TestParseCorruptPdf:
    def test_corrupt_bytes_raises_parse_error(self, tmp_path):
        bad = tmp_path / "bad.pdf"
        bad.write_bytes(b"not a pdf")
        with pytest.raises(DoclingParseError):
            docling_parser.parse(bad)

    def test_truncated_pdf_raises_parse_error(self, tmp_path):
        truncated = tmp_path / "trunc.pdf"
        truncated.write_bytes(b"%PDF-1.4\n" + b"x" * 50)
        with pytest.raises(DoclingParseError):
            docling_parser.parse(truncated)


class TestParseMissingFile:
    def test_nonexistent_path_raises_parse_error(self, tmp_path):
        missing = tmp_path / "does_not_exist.pdf"
        with pytest.raises(DoclingParseError):
            docling_parser.parse(missing)


class TestParseOutputDir:
    def test_images_saved_as_png(self, tmp_pdf_path):
        result = docling_parser.parse(tmp_pdf_path)
        for image in result.images:
            assert image.local_path.endswith(".png")
            assert Path(image.local_path).stat().st_size > 0


class TestParseContract:
    def test_result_is_parse_result_instance(self, tmp_pdf_path):
        result = docling_parser.parse(tmp_pdf_path)
        assert isinstance(result, ParseResult)
        assert hasattr(result, "page_count")
        assert hasattr(result, "markdown")
        assert hasattr(result, "images")

    def test_singleton_parser_instance(self):
        assert docling_parser is not None
        assert hasattr(docling_parser, "parse")
        assert hasattr(docling_parser, "_get_converter")
