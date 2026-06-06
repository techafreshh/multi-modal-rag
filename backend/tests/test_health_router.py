import asyncio
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.routers import health


def _create_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(health.router)
    return app


class TestBase:
    async def test_root_health_returns_ok(self):
        app = _create_test_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["version"] == "0.1.0"


class TestCeleryHealth:
    async def test_200_when_workers_respond(self, celery_inspect):
        app = _create_test_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health/celery")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["workers"] == [{"name": "celery@worker1", "ok": "pong"}]

    async def test_503_when_no_workers(self, monkeypatch):
        from celery_worker import app as _app

        inspect_mock = MagicMock()
        inspect_mock.return_value.ping.return_value = None
        monkeypatch.setattr(_app.control, "inspect", inspect_mock)

        app = _create_test_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health/celery")
        assert response.status_code == 503
        assert "No Celery workers" in response.json()["detail"]

    async def test_503_on_timeout(self, monkeypatch):
        from celery_worker import app as _app

        inspect_mock = MagicMock()
        inspect_mock.return_value.ping.return_value = {}
        monkeypatch.setattr(_app.control, "inspect", inspect_mock)

        app = _create_test_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health/celery")
        assert response.status_code == 503
        assert "No Celery workers" in response.json()["detail"]

    async def test_uses_thread_to_avoid_blocking(self, monkeypatch):
        from celery_worker import app as _app

        captured = {}

        async def _fake_to_thread(func, *args, **kwargs):
            captured["func"] = func
            captured["args"] = args
            return {"celery@w1": {"ok": "pong"}}

        monkeypatch.setattr(asyncio, "to_thread", _fake_to_thread)

        inspect_mock = MagicMock()
        inspect_mock.return_value.ping.return_value = {"celery@w1": {"ok": "pong"}}
        monkeypatch.setattr(_app.control, "inspect", inspect_mock)

        app = _create_test_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health/celery")
        assert response.status_code == 200
        assert captured["func"] == inspect_mock.return_value.ping
