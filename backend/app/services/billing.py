"""Plans, trials, limits, and verified billing events.

Card numbers are never stored. A browser redirect is never treated as payment.
"""

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import utcnow
from app.models.tables import BillingEvent, Membership, Plan, Subscription, UsageRecord
from app.services.common import audit, month_start, notify


def list_plans(db: Session) -> list[Plan]:
    return list(db.scalars(select(Plan).order_by(Plan.code)))


def start_trial(db: Session, business, plan_code: str) -> Subscription:
    plan = _plan(db, plan_code)
    settings = get_settings()
    now = utcnow()
    end = now + timedelta(days=settings.trial_days)
    subscription = Subscription(
        tenant_id=business.id,
        plan_id=plan.id,
        status="trialing",
        current_period_start=now,
        current_period_end=end,
        grace_until=end + timedelta(days=settings.grace_days),
    )
    db.add(subscription)
    db.add(
        BillingEvent(
            tenant_id=business.id,
            provider="none",
            event_type="trial.started",
            external_id=f"trial-{business.id}",
            status="not_a_payment",
            summary="Local trial started. No payment was collected.",
        )
    )
    return subscription


def current_subscription(db: Session, tenant_id: uuid.UUID) -> tuple[Subscription, Plan]:
    row = db.execute(
        select(Subscription, Plan)
        .join(Plan, Plan.id == Subscription.plan_id)
        .where(Subscription.tenant_id == tenant_id)
        .order_by(Subscription.created_at.desc())
    ).first()
    if row is None:
        raise AppError("subscription_missing", "This business has no subscription.", 409)
    return row


def change_plan(db: Session, tenant_id: uuid.UUID, actor_id: uuid.UUID, plan_code: str) -> Subscription:
    settings = get_settings()
    if not settings.allow_unpaid_plan_changes:
        raise AppError(
            "payment_provider_required",
            "Plan changes that require payment are disabled until a payment provider is connected.",
            409,
        )
    plan = _plan(db, plan_code)
    subscription, _current = current_subscription(db, tenant_id)
    subscription.plan_id = plan.id
    subscription.updated_at = utcnow()
    db.add(
        BillingEvent(
            tenant_id=tenant_id,
            provider="manual",
            event_type="plan_change_unpaid",
            external_id=f"plan-change-{uuid.uuid4()}",
            status="not_a_payment",
            summary=f"Plan set to {plan.code} without a payment.",
        )
    )
    audit(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        action="subscription.plan_changed",
        entity_type="subscription",
        entity_id=str(subscription.id),
        details={"plan": plan.code, "paid": False},
    )
    return subscription


def usage_snapshot(db: Session, tenant_id: uuid.UUID) -> dict:
    subscription, plan = current_subscription(db, tenant_id)
    used = db.scalar(
        select(UsageRecord.quantity).where(
            UsageRecord.tenant_id == tenant_id,
            UsageRecord.metric == "inbound_messages",
            UsageRecord.period_start == month_start(),
        )
    )
    members = db.scalar(select(func.count()).select_from(Membership).where(Membership.tenant_id == tenant_id))
    from app.models.tables import ChannelConnection

    accounts = db.scalar(
        select(func.count())
        .select_from(ChannelConnection)
        .where(ChannelConnection.tenant_id == tenant_id, ChannelConnection.status != "disconnected")
    )
    return {
        "subscription_id": str(subscription.id),
        "status": subscription.status,
        "plan": plan_payload(plan),
        "period_end": subscription.current_period_end,
        "grace_until": subscription.grace_until,
        "inbound_messages": int(used or 0),
        "members": int(members or 0),
        "connected_accounts": int(accounts or 0),
        "automation_allowed": automation_allowed(subscription),
    }


def plan_payload(plan: Plan) -> dict:
    return {
        "code": plan.code,
        "name": plan.name,
        "description": plan.description,
        "limits": plan.limits,
        "price_minor": plan.price_minor,
        "currency": plan.currency,
        "price_note": "Price is not set." if plan.price_minor is None else None,
    }


def automation_allowed(subscription: Subscription) -> bool:
    if subscription.status not in {"trialing", "active", "past_due"}:
        return False
    return utcnow() <= subscription.grace_until


def consume_inbound_message(db: Session, tenant_id: uuid.UUID) -> str:
    """Return allowed, subscription_blocked, or limit_reached."""

    subscription, plan = current_subscription(db, tenant_id)
    if not automation_allowed(subscription):
        return "subscription_blocked"
    limit = int(plan.limits.get("inbound_messages_per_month", 0))
    period = month_start()
    row = db.scalar(
        select(UsageRecord)
        .where(
            UsageRecord.tenant_id == tenant_id,
            UsageRecord.metric == "inbound_messages",
            UsageRecord.period_start == period,
        )
        .with_for_update()
    )
    if row is None:
        if limit < 1:
            return "limit_reached"
        db.add(UsageRecord(tenant_id=tenant_id, period_start=period, metric="inbound_messages", quantity=1))
        return "allowed"
    if row.quantity >= limit:
        return "limit_reached"
    row.quantity += 1
    return "allowed"


def assert_member_capacity(db: Session, tenant_id: uuid.UUID) -> None:
    _subscription, plan = current_subscription(db, tenant_id)
    limit = int(plan.limits["members"])
    count = db.scalar(select(func.count()).select_from(Membership).where(Membership.tenant_id == tenant_id))
    if int(count or 0) >= limit:
        raise AppError("plan_limit", "This plan has no remaining team seats.", 402)


def assert_channel_capacity(db: Session, tenant_id: uuid.UUID) -> None:
    from app.models.tables import ChannelConnection

    _subscription, plan = current_subscription(db, tenant_id)
    limit = int(plan.limits["connected_accounts"])
    count = db.scalar(
        select(func.count())
        .select_from(ChannelConnection)
        .where(ChannelConnection.tenant_id == tenant_id, ChannelConnection.status != "disconnected")
    )
    if int(count or 0) >= limit:
        raise AppError("plan_limit", "This plan has no remaining connected accounts.", 402)


def apply_verified_billing_event(db: Session, payload: dict) -> BillingEvent:
    """Activate a subscription only from a signature-checked webhook body.

    tenant_id inside the payload is ignored. The subscription id is the reference.
    """

    external_id = str(payload.get("id") or "")
    event_type = str(payload.get("type") or "")
    reference = str(payload.get("client_reference") or "")
    if not external_id or not event_type or not reference:
        raise AppError("invalid_billing_event", "Billing event is missing id, type, or client_reference.", 400)
    existing = db.scalar(select(BillingEvent).where(BillingEvent.external_id == external_id, BillingEvent.provider == "generic"))
    if existing:
        return existing
    try:
        subscription_id = uuid.UUID(reference)
    except ValueError as exc:
        raise AppError("invalid_billing_event", "client_reference is not a subscription id.", 400) from exc

    subscription = db.get(Subscription, subscription_id)
    if subscription is None:
        raise AppError("invalid_billing_event", "Subscription reference was not found.", 404)
    claimed_tenant = payload.get("tenant_id")
    if claimed_tenant and str(claimed_tenant) != str(subscription.tenant_id):
        raise AppError("invalid_billing_event", "Billing event tenant does not match the subscription.", 400)

    status = "recorded"
    amount = payload.get("amount_minor")
    if event_type == "subscription.payment.succeeded":
        if not isinstance(amount, int) or amount < 0:
            raise AppError("invalid_billing_event", "A succeeded payment needs a verified amount.", 400)
        now = utcnow()
        subscription.status = "active"
        subscription.current_period_start = now
        subscription.current_period_end = now + timedelta(days=30)
        subscription.grace_until = subscription.current_period_end + timedelta(days=get_settings().grace_days)
        subscription.updated_at = now
        status = "activated"
        notify(
            db,
            subscription.tenant_id,
            "payment_verified",
            "Subscription payment verified",
            "A signed billing webhook activated this subscription. No card data was stored.",
        )
    event = BillingEvent(
        tenant_id=subscription.tenant_id,
        provider="generic",
        event_type=event_type,
        external_id=external_id,
        status=status,
        amount_minor=amount if isinstance(amount, int) else None,
        currency=payload.get("currency") if isinstance(payload.get("currency"), str) else None,
        summary="Verified billing webhook. Provider-specific mapping is not connected yet.",
    )
    db.add(event)
    audit(
        db,
        tenant_id=subscription.tenant_id,
        actor_user_id=None,
        action="billing.webhook",
        entity_type="billing_event",
        entity_id=external_id,
        details={"type": event_type, "status": status},
    )
    return event


def expire_due_subscriptions() -> int:
    """Platform job. Uses the admin database role because it must see every tenant."""

    from sqlalchemy.orm import sessionmaker

    from app.db import admin_engine

    changed = 0
    engine = admin_engine()
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    db.info["platform_job"] = True
    try:
        now = utcnow()
        rows = db.scalars(select(Subscription).where(Subscription.status.in_(("trialing", "active", "past_due")))).all()
        for subscription in rows:
            if now > subscription.grace_until and subscription.status != "expired":
                subscription.status = "expired"
                subscription.updated_at = now
                changed += 1
            elif now > subscription.current_period_end and subscription.status != "past_due":
                subscription.status = "past_due"
                subscription.updated_at = now
                changed += 1
        db.commit()
        return changed
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
        engine.dispose()


def _plan(db: Session, code: str) -> Plan:
    plan = db.scalar(select(Plan).where(Plan.code == code))
    if plan is None:
        raise AppError("unknown_plan", "Choose starter, growth, or pro.", 400)
    return plan
