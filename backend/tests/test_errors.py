import pytest

from app.errors import AppError, ErrorCode, http_exception_for


class TestAppError:
    def test_stores_all_fields(self):
        e = AppError(ErrorCode.RATE_LIMITED, "rate limit msg", 429, retry_after=60)
        assert e.code == ErrorCode.RATE_LIMITED
        assert e.message == "rate limit msg"
        assert e.status_code == 429
        assert e.retry_after == 60

    def test_retry_after_optional(self):
        e = AppError(ErrorCode.QUOTA_EXCEEDED, "quota msg", 403)
        assert e.retry_after is None

    def test_message_as_str(self):
        e = AppError(ErrorCode.STORAGE_FAILED, "storage error", 500)
        assert str(e) == "storage error"


class TestHttpExceptionFor:
    def test_builds_envelope(self):
        e = AppError(ErrorCode.RATE_LIMITED, "too many", 429, retry_after=60)
        h = http_exception_for(e)
        assert h.status_code == 429
        assert h.detail["detail"] == "too many"
        assert h.detail["code"] == "RATE_LIMITED"
        assert h.detail["retry_after"] == 60
        assert h.headers == {"Retry-After": "60"}

    def test_omits_header_when_no_retry(self):
        e = AppError(ErrorCode.QUOTA_EXCEEDED, "quota", 403)
        h = http_exception_for(e)
        assert h.status_code == 403
        assert h.detail["retry_after"] is None
        assert h.headers is None


class TestErrorCodes:
    def test_codes_are_unique(self):
        values = [c.value for c in ErrorCode]
        assert len(values) == len(set(values))
