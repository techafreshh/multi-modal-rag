import uuid

import pytest

from app.services.rate_limiter import RateLimiter
from app.services.redis_client import RedisClient


@pytest.fixture
def rate_limiter(monkeypatch, redis_client: RedisClient) -> RateLimiter:
    monkeypatch.setattr("app.services.rate_limiter.redis_client", redis_client)
    return RateLimiter()


class TestFirstCall:
    async def test_first_call_allowed_with_count_1(self, rate_limiter: RateLimiter):
        user_id = uuid.uuid4()
        result = await rate_limiter.check_and_increment(user_id, limit=5)
        assert result.allowed is True
        assert result.count == 1
        assert result.limit == 5
        assert result.retry_after_seconds == 0


class TestAtLimit:
    async def test_call_at_limit_allowed(self, rate_limiter: RateLimiter):
        user_id = uuid.uuid4()
        for _ in range(4):
            await rate_limiter.check_and_increment(user_id, limit=5)
        result = await rate_limiter.check_and_increment(user_id, limit=5)
        assert result.allowed is True
        assert result.count == 5


class TestOverLimit:
    async def test_sixth_call_denied_with_retry_after(self, rate_limiter: RateLimiter):
        user_id = uuid.uuid4()
        for _ in range(5):
            await rate_limiter.check_and_increment(user_id, limit=5)
        result = await rate_limiter.check_and_increment(user_id, limit=5)
        assert result.allowed is False
        assert result.count == 6
        assert result.retry_after_seconds > 0


class TestTtl:
    async def test_ttl_set_on_first_call(
        self, rate_limiter: RateLimiter, redis_client: RedisClient
    ):
        user_id = uuid.uuid4()
        await rate_limiter.check_and_increment(user_id, limit=5, ttl=3600)
        ttl = await redis_client.ttl(f"upload_count:{user_id}")
        assert ttl > 0


class TestGetCount:
    async def test_returns_zero_when_no_key(self, rate_limiter: RateLimiter):
        user_id = uuid.uuid4()
        count = await rate_limiter.get_count(user_id)
        assert count == 0

    async def test_returns_current_count(self, rate_limiter: RateLimiter):
        user_id = uuid.uuid4()
        await rate_limiter.check_and_increment(user_id, limit=5)
        await rate_limiter.check_and_increment(user_id, limit=5)
        count = await rate_limiter.get_count(user_id)
        assert count == 2

    async def test_does_not_increment(self, rate_limiter: RateLimiter):
        user_id = uuid.uuid4()
        await rate_limiter.check_and_increment(user_id, limit=5)
        count1 = await rate_limiter.get_count(user_id)
        count2 = await rate_limiter.get_count(user_id)
        assert count1 == count2 == 1
