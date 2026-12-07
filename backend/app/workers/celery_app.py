"""Celery application. Tasks stay in Postgres if the worker is down."""

from celery import Celery

from app.config import get_settings

settings = get_settings()

celery_app = Celery("aiops", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    broker_connection_retry_on_startup=True,
    task_default_retry_delay=15,
    imports=("app.workers.tasks",),
    beat_schedule={
        "sweep-webhooks": {"task": "app.workers.tasks.sweep_webhooks", "schedule": 60.0},
        "send-queued": {"task": "app.workers.tasks.send_queued_messages", "schedule": 30.0},
        "expire-subscriptions": {"task": "app.workers.tasks.expire_subscriptions", "schedule": 3600.0},
    },
)
