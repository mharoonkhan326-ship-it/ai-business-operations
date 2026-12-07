"""Background jobs. Cross-tenant scans use the admin database role."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.db import SessionLocal, admin_engine
from app.models.tables import ChannelConnection, Message, WebhookEvent
from app.services.billing import expire_due_subscriptions
from app.services.inbox import deliver_message, process_stored_event
from app.workers.celery_app import celery_app


@celery_app.task(name="app.workers.tasks.process_webhook_event", bind=True, max_retries=5)
def process_webhook_event(self, event_id: str) -> None:
    db = SessionLocal()
    try:
        process_stored_event(db, uuid.UUID(event_id))
        db.commit()
    except Exception as exc:
        db.rollback()
        raise self.retry(exc=exc, countdown=min(60, 2 ** self.request.retries))
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.send_outbound", bind=True, max_retries=5)
def send_outbound(self, message_id: str) -> None:
    engine = admin_engine()
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    db.info["platform_job"] = True
    try:
        message = db.get(Message, uuid.UUID(message_id))
        if message is None or message.delivery_status in {"sent", "development_not_sent"}:
            db.commit()
            return
        connection = db.get(ChannelConnection, message.connected_account_id) if message.connected_account_id else None
        if connection is None:
            message.delivery_status = "failed"
            db.commit()
            return
        deliver_message(db, message, connection)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise self.retry(exc=exc, countdown=min(60, 2 ** self.request.retries))
    finally:
        db.close()
        engine.dispose()


@celery_app.task(name="app.workers.tasks.sweep_webhooks")
def sweep_webhooks() -> int:
    db = SessionLocal()
    try:
        pending = db.scalars(select(WebhookEvent.id).where(WebhookEvent.status == "pending").limit(100)).all()
        for event_id in pending:
            process_webhook_event.delay(str(event_id))
        db.commit()
        return len(pending)
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.send_queued_messages")
def send_queued_messages() -> int:
    engine = admin_engine()
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    db.info["platform_job"] = True
    try:
        rows = db.scalars(select(Message.id).where(Message.delivery_status == "queued").limit(50)).all()
        for message_id in rows:
            send_outbound.delay(str(message_id))
        db.commit()
        return len(rows)
    finally:
        db.close()
        engine.dispose()


@celery_app.task(name="app.workers.tasks.expire_subscriptions")
def expire_subscriptions() -> int:
    return expire_due_subscriptions()
