"""Small helpers shared by services."""

import uuid
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.security import utcnow
from app.models.tables import AuditLog, Notification


def money(minor: int, currency: str) -> str:
    return f"{currency} {minor / 100:,.2f}"


def audit(
    db: Session,
    *,
    tenant_id: uuid.UUID | None,
    actor_user_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: str | None,
    details: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
            created_at=utcnow(),
        )
    )


def notify(db: Session, tenant_id: uuid.UUID, kind: str, title: str, body: str) -> Notification:
    row = Notification(
        tenant_id=tenant_id,
        type=kind,
        title=title,
        body=body,
        created_at=utcnow(),
    )
    db.add(row)
    return row


def month_start(moment: datetime | None = None) -> datetime:
    current = moment or utcnow()
    return current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_end_exclusive(start: datetime) -> datetime:
    if start.month == 12:
        return start.replace(year=start.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return start.replace(month=start.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)


def month_label(start: datetime) -> str:
    return start.strftime("%B %Y")


def month_key(start: datetime) -> str:
    return start.strftime("%Y-%m")
