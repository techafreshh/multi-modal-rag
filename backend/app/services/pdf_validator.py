import pymupdf
from pydantic import BaseModel

from app.config import settings
from app.errors import AppError, ErrorCode


class PdfValidationError(AppError):
    def __init__(self, message: str, status_code: int, code: ErrorCode = ErrorCode.PDF_INVALID) -> None:
        super().__init__(code=code, message=message, status_code=status_code)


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
                code=ErrorCode.PDF_FILE_TOO_LARGE,
            )

    def validate(self, data: bytes) -> PdfValidationResult:
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except pymupdf.FileDataError as e:
            raise PdfValidationError(
                message="Invalid PDF file.",
                status_code=400,
                code=ErrorCode.PDF_INVALID,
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
                    code=ErrorCode.PDF_TOO_MANY_PAGES,
                )

            image_count = sum(len(page.get_images()) for page in doc)
            if image_count == 0:
                raise PdfValidationError(
                    message=(
                        "PDF does not contain any images. "
                        "This app is designed for visual manuals."
                    ),
                    status_code=400,
                    code=ErrorCode.PDF_NO_IMAGES,
                )

            return PdfValidationResult(page_count=page_count, image_count=image_count)
        finally:
            doc.close()


pdf_validator = PdfValidator()
