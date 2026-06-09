import redis as sync_redis
import redis.asyncio as aioredis

from app.config import settings


class RedisClient:
    def __init__(self) -> None:
        self._pool: aioredis.ConnectionPool | None = None
        self._client: aioredis.Redis | None = None
        self._ready: bool = False
        self._sync_client: sync_redis.Redis | None = None

    async def connect(self) -> None:
        self._pool = aioredis.ConnectionPool.from_url(
            settings.redis_url,
            max_connections=20,
            decode_responses=True,
        )
        self._client = aioredis.Redis(connection_pool=self._pool)
        await self._client.ping()
        self._ready = True

    async def disconnect(self) -> None:
        self._ready = False
        if self._client:
            await self._client.aclose()
            self._client = None
        if self._pool:
            await self._pool.disconnect()
            self._pool = None

    def _ensure_connected(self) -> aioredis.Redis:
        if not self._ready or self._client is None:
            raise RuntimeError("Redis client not connected")
        return self._client

    async def increment_with_ttl(self, key: str, ttl: int = 3600) -> int:
        client = self._ensure_connected()
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, ttl)
        return count

    async def get(self, key: str) -> str | None:
        client = self._ensure_connected()
        value = await client.get(key)
        return value

    async def set(self, key: str, value: str, ttl: int | None = None) -> bool:
        client = self._ensure_connected()
        result = await client.set(key, value, ex=ttl)
        return result

    async def delete(self, key: str) -> bool:
        client = self._ensure_connected()
        result = await client.delete(key)
        return bool(result)

    async def exists(self, key: str) -> bool:
        client = self._ensure_connected()
        result = await client.exists(key)
        return bool(result)

    async def ttl(self, key: str) -> int:
        client = self._ensure_connected()
        return await client.ttl(key)

    def _ensure_sync_connected(self) -> sync_redis.Redis:
        if self._sync_client is None:
            self._sync_client = sync_redis.from_url(
                settings.redis_url,
                decode_responses=True,
            )
        return self._sync_client

    def set_sync(self, key: str, value: str, ex: int | None = None) -> bool:
        client = self._ensure_sync_connected()
        result = client.set(key, value, ex=ex)
        return bool(result)

    def delete_sync(self, key: str) -> bool:
        client = self._ensure_sync_connected()
        result = client.delete(key)
        return bool(result)


redis_client = RedisClient()
