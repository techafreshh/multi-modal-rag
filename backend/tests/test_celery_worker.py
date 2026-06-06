from urllib.parse import urlparse

from celery.signals import worker_ready, worker_shutdown

from app.config import settings
from celery_worker import app


class TestConfig:
    def test_broker_url_matches_settings_redis_url(self):
        assert app.conf.broker_url == settings.redis_url

    def test_result_backend_uses_separate_db(self):
        parsed = urlparse(app.conf.result_backend)
        assert parsed.path == f"/{settings.celery_result_db}"

    def test_acks_late_enabled(self):
        assert app.conf.task_acks_late is True

    def test_prefetch_multiplier_is_one(self):
        assert app.conf.worker_prefetch_multiplier == 1

    def test_max_tasks_per_child_set(self):
        assert app.conf.worker_max_tasks_per_child == 50

    def test_time_limits_configured(self):
        assert app.conf.task_time_limit == 600
        assert app.conf.task_soft_time_limit == 540

    def test_serializer_is_json(self):
        assert app.conf.task_serializer == "json"
        assert "json" in app.conf.accept_content
        assert app.conf.result_serializer == "json"

    def test_result_expires_set(self):
        assert app.conf.result_expires == 3600


class TestSignals:
    def test_worker_ready_handler_registered(self):
        import app.main  # noqa: F401
        assert len(worker_ready.receivers) >= 1

    def test_worker_shutdown_handler_registered(self):
        import app.main  # noqa: F401
        assert len(worker_shutdown.receivers) >= 1
