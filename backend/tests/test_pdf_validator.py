import struct
import zlib

import pymupdf
import pytest

from app.config import settings
from app.services.pdf_validator import (
    PdfValidationError,
    PdfValidator,
)


def _png_1x1() -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(typ: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + typ
            + data
            + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
        )

    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    idat = chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
    iend = chunk(b"IEND", b"")
    return sig + ihdr + idat + iend


def _make_pdf(page_count: int, images_per_page: int = 1) -> bytes:
    png = _png_1x1()
    doc = pymupdf.open()
    try:
        for _ in range(page_count):
            page = doc.new_page()
            for _ in range(images_per_page):
                page.insert_image(page.rect, stream=png)
        return doc.tobytes()
    finally:
        doc.close()


class TestValidateSize:
    def test_raises_413_when_oversize(self):
        validator = PdfValidator()
        size = settings.max_file_size_mb * 1024 * 1024 + 1
        with pytest.raises(PdfValidationError) as exc_info:
            validator.validate_size(size)
        assert exc_info.value.status_code == 413
        assert "Max size" in exc_info.value.message

    def test_accepts_exact_limit_size(self):
        validator = PdfValidator()
        size = settings.max_file_size_mb * 1024 * 1024
        validator.validate_size(size)


class TestValidate:
    def test_returns_page_count_and_image_count_for_valid_pdf(self):
        validator = PdfValidator()
        data = _make_pdf(page_count=3, images_per_page=1)
        result = validator.validate(data)
        assert result.page_count == 3
        assert result.image_count == 3

    def test_raises_400_for_too_many_pages(self):
        validator = PdfValidator()
        data = _make_pdf(page_count=settings.max_pages_per_document + 1, images_per_page=0)
        with pytest.raises(PdfValidationError) as exc_info:
            validator.validate(data)
        assert exc_info.value.status_code == 400
        assert "Max allowed" in exc_info.value.message

    def test_raises_400_for_no_images(self):
        validator = PdfValidator()
        data = _make_pdf(page_count=2, images_per_page=0)
        with pytest.raises(PdfValidationError) as exc_info:
            validator.validate(data)
        assert exc_info.value.status_code == 400
        assert "does not contain any images" in exc_info.value.message

    def test_raises_400_for_invalid_pdf_bytes(self):
        validator = PdfValidator()
        with pytest.raises(PdfValidationError) as exc_info:
            validator.validate(b"not a pdf")
        assert exc_info.value.status_code == 400
        assert "Invalid PDF file" in exc_info.value.message

    def test_raises_400_for_truncated_pdf(self):
        validator = PdfValidator()
        data = _make_pdf(page_count=2, images_per_page=1)
        truncated = data[:50]
        with pytest.raises(PdfValidationError) as exc_info:
            validator.validate(truncated)
        assert exc_info.value.status_code == 400
