import uuid

from pydantic import BaseModel

from app.services.redis_client import redis_client


class RateLimitResult(BaseModel):
    allowed: bool
    count: int
    limit: int
    retry_after_seconds: int


class RateLimiter:
    async def get_count(self, user_id: uuid.UUID, key_prefix: str = "upload_count") -> int:
        key = f"{key_prefix}:{user_id}"
        value = await redis_client.get(key)
        return int(value) if value else 0

    async def check_and_increment(
        self,
        user_id: uuid.UUID,
        limit: int,
        ttl: int = 3600,
        key_prefix: str = "upload_count",
    ) -> RateLimitResult:
        key = f"{key_prefix}:{user_id}"
        count = await redis_client.increment_with_ttl(key, ttl)
        if count > limit:
            ttl_remaining = await redis_client.ttl(key)
            retry_after = ttl_remaining if ttl_remaining > 0 else 1
            return RateLimitResult(
                allowed=False,
                count=count,
                limit=limit,
                retry_after_seconds=retry_after,
            )
        return RateLimitResult(
            allowed=True,
            count=count,
            limit=limit,
            retry_after_seconds=0,
        )


rate_limiter = RateLimiter()
