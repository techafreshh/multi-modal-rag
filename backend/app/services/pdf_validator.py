import pymupdf
from pydantic import BaseModel

from app.config import settings


class PdfValidationError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class PdfValidationResult(BaseModel):
    page_count: int
    image_count: int


class PdfValidator:
    def validate_size(self, size_bytes: int) -> None:
        max_bytes = settings.max_file_size_mb * 1024 * 1024
        if size_bytes > max_bytes:
            raise PdfValidationError(
                message=f"File too large. Max size is {settings.max_file_size_mb}MB.",
                status_code=413,
            )

    def validate(self, data: bytes) -> PdfValidationResult:
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except pymupdf.FileDataError as e:
            raise PdfValidationError(
                message="Invalid PDF file.",
                status_code=400,
            ) from e
        try:
            page_count = len(doc)
            if page_count > settings.max_pages_per_document:
                raise PdfValidationError(
                    message=(
                        f"Document has {page_count} pages. "
                        f"Max allowed is {settings.max_pages_per_document} pages."
                    ),
                    status_code=400,
                )

            image_count = sum(len(page.get_images()) for page in doc)
            if image_count == 0:
                raise PdfValidationError(
                    message=(
                        "PDF does not contain any images. "
                        "This app is designed for visual manuals."
                    ),
                    status_code=400,
                )

            return PdfValidationResult(page_count=page_count, image_count=image_count)
        finally:
            doc.close()


pdf_validator = PdfValidator()
