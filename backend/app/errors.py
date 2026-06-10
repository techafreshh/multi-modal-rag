from enum import Enum

from fastapi import HTTPException


class ErrorCode(str, Enum):
    AUTH_MISSING_BEARER = "AUTH_MISSING_BEARER"
    AUTH_INVALID_TOKEN = "AUTH_INVALID_TOKEN"
    AUTH_MISSING_CLAIM = "AUTH_MISSING_CLAIM"
    PDF_FILE_TOO_LARGE = "PDF_FILE_TOO_LARGE"
    PDF_INVALID = "PDF_INVALID"
    PDF_TOO_MANY_PAGES = "PDF_TOO_MANY_PAGES"
    PDF_NO_IMAGES = "PDF_NO_IMAGES"
    RATE_LIMITED = "RATE_LIMITED"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    STORAGE_FAILED = "STORAGE_FAILED"
    ENQUEUE_FAILED = "ENQUEUE_FAILED"
    DOCUMENT_NOT_FOUND = "DOCUMENT_NOT_FOUND"
    NOT_AUTHORIZED = "NOT_AUTHORIZED"
    DOCUMENT_STILL_PROCESSING = "DOCUMENT_STILL_PROCESSING"
    CHAT_NOT_ENABLED = "CHAT_NOT_ENABLED"
    CHAT_MESSAGE_EMPTY = "CHAT_MESSAGE_EMPTY"
    UPSTREAM_FAILED = "UPSTREAM_FAILED"


class AppError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after


def http_exception_for(exc: AppError) -> HTTPException:
    detail = {
        "detail": exc.message,
        "code": exc.code.value,
        "retry_after": exc.retry_after,
    }
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return HTTPException(status_code=exc.status_code, detail=detail, headers=headers)
