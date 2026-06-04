import pytest

from app.services.redis_client import RedisClient


class TestIncrementWithTTL:
    async def test_first_call_returns_1_and_sets_ttl(self, redis_client: RedisClient):
        count = await redis_client.increment_with_ttl("counter:test", ttl=3600)
        assert count == 1
        ttl = await redis_client._client.ttl("counter:test")
        assert ttl > 0

    async def test_two_calls_return_1_then_2(self, redis_client: RedisClient):
        count1 = await redis_client.increment_with_ttl("counter:test2", ttl=3600)
        assert count1 == 1
        count2 = await redis_client.increment_with_ttl("counter:test2", ttl=3600)
        assert count2 == 2


class TestSetGet:
    async def test_set_and_get_roundtrip(self, redis_client: RedisClient):
        result = await redis_client.set("key:test", "hello")
        assert result is True
        value = await redis_client.get("key:test")
        assert value == "hello"

    async def test_get_missing_key_returns_none(self, redis_client: RedisClient):
        value = await redis_client.get("key:nonexistent")
        assert value is None


class TestExists:
    async def test_exists_true_then_false_after_delete(self, redis_client: RedisClient):
        await redis_client.set("key:exists", "value")
        assert await redis_client.exists("key:exists") is True
        await redis_client.delete("key:exists")
        assert await redis_client.exists("key:exists") is False


class TestDelete:
    async def test_delete_returns_true_then_false(self, redis_client: RedisClient):
        await redis_client.set("key:delete", "value")
        result1 = await redis_client.delete("key:delete")
        assert result1 is True
        result2 = await redis_client.delete("key:delete")
        assert result2 is False


class TestEnsureConnected:
    async def test_ensure_connected_when_not_ready_raises(self):
        client = RedisClient()
        client._ready = False
        client._client = None
        with pytest.raises(RuntimeError, match="Redis client not connected"):
            client._ensure_connected()
