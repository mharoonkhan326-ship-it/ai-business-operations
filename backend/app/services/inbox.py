"""Store webhook events first, then turn them into tenant messages."""

import hashlib
import json
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import utcnow
from app.core.tenant import bind_context
from app.db import lookup_channel_route
from app.integrations.base import DeliveryUpdate, NormalizedInbound, new_local_message_id
from app.integrations.meta_client import send_instagram_text, send_messenger_text, send_whatsapp_text
from app.integrations.telegram_client import send_telegram_text
from app.integrations.parsers import parse_instagram, parse_messenger, parse_openclaw, parse_telegram, parse_whatsapp
from app.models.tables import (
    Business,
    ChannelConnection,
    ChannelRoute,
    Conversation,
    Customer,
    CustomerIdentity,
    Message,
    Order,
    WebhookEvent,
)
from app.services.assistant import reply_to_customer
from app.services.billing import consume_inbound_message
from app.services.channels import load_secret
from app.services.common import notify


def accept_webhook(db: Session, platform: str, raw_body: bytes, payload: dict) -> tuple[WebhookEvent, bool]:
    dedupe_key = hashlib.sha256(raw_body).hexdigest()
    existing = db.scalar(select(WebhookEvent).where(WebhookEvent.platform == platform, WebhookEvent.dedupe_key == dedupe_key))
    if existing is not None:
        return existing, False
    event = WebhookEvent(platform=platform, dedupe_key=dedupe_key, status="pending", payload=payload)
    try:
        with db.begin_nested():
            db.add(event)
            db.flush()
    except IntegrityError:
        existing = db.scalar(
            select(WebhookEvent).where(WebhookEvent.platform == platform, WebhookEvent.dedupe_key == dedupe_key)
        )
        if existing is None:
            raise
        return existing, False
    return event, True


def process_stored_event(db: Session, event_id: uuid.UUID) -> None:
    event = db.get(WebhookEvent, event_id)
    if event is None or event.status == "processed":
        return
    payload = event.payload or {}
    try:
        if event.platform == "whatsapp":
            inbound, updates = parse_whatsapp(payload)
        elif event.platform == "openclaw":
            inbound, updates = parse_openclaw(payload)
        elif event.platform == "instagram":
            inbound, updates = parse_instagram(payload)
        elif event.platform == "messenger":
            inbound, updates = parse_messenger(payload)
        elif event.platform == "telegram":
            inbound, updates = parse_telegram(payload)
        else:
            raise AppError("unknown_platform", "Unsupported platform event.", 400)
        for update in updates:
            apply_delivery_update(db, event.platform, update)
        for message in inbound:
            ingest_inbound(db, message)
        event.status = "processed"
        event.processed_at = utcnow()
        event.payload = None
        event.error = None
    except AppError as exc:
        event.status = "failed"
        event.error = exc.code
        event.processed_at = utcnow()


def ingest_inbound(db: Session, message: NormalizedInbound) -> Message | None:
    lookup_channel_route(db, message.platform, message.external_account_id)
    route = db.scalar(
        select(ChannelRoute).where(
            ChannelRoute.platform == message.platform,
            ChannelRoute.external_account_id == message.external_account_id,
        )
    )
    if route is None:
        return None
    bind_context(db, None, route.tenant_id)
    event_tenant = route.tenant_id
    connection = db.get(ChannelConnection, route.connection_id)
    if connection is None or connection.status == "disconnected":
        return None
    duplicate = db.scalar(
        select(Message.id).where(
            Message.platform == message.platform,
            Message.external_message_id == message.external_message_id,
        )
    )
    if duplicate is not None:
        return None
    echo = db.scalar(
        select(Message.id).where(
            Message.tenant_id == event_tenant,
            Message.platform == message.platform,
            Message.direction == "outbound",
            Message.content == message.text[:4000],
            Message.created_at >= utcnow() - timedelta(minutes=3),
        )
    )
    if echo is not None:
        return None
    customer = _customer_for(db, event_tenant, message)
    conversation = _conversation_for(db, event_tenant, customer, connection, message.platform)
    stored = Message(
        tenant_id=event_tenant,
        conversation_id=conversation.id,
        customer_id=customer.id,
        platform=message.platform,
        connected_account_id=connection.id,
        external_message_id=message.external_message_id,
        direction="inbound",
        content=message.text[:4000],
        media_kind=message.media_kind,
        delivery_status="received",
        created_at=message.timestamp,
    )
    try:
        with db.begin_nested():
            db.add(stored)
            db.flush()
    except IntegrityError:
        return None
    conversation.unread_count = int(conversation.unread_count or 0) + 1
    conversation.updated_at = utcnow()
    allowance = consume_inbound_message(db, event_tenant)
    business = db.get(Business, event_tenant)
    if business is None:
        return stored
    if allowance != "allowed":
        reason = (
            "The subscription is not active."
            if allowance == "subscription_blocked"
            else "The monthly inbound message limit has been reached."
        )
        notify(db, event_tenant, "automation_failure", "AI reply skipped", reason)
        _store_outbound(db, business, conversation, customer, connection, reason + " A person should reply.")
        return stored
    if conversation.status == "handed_over":
        return stored
    result = reply_to_customer(
        db,
        business=business,
        conversation=conversation,
        customer=customer,
        text=message.text,
        media_kind=message.media_kind,
    )
    _annotate(stored, result, message.text, business)
    _store_outbound(db, business, conversation, customer, connection, result.text, result)
    return stored


def apply_delivery_update(db: Session, platform: str, update: DeliveryUpdate) -> None:
    lookup_channel_route(db, platform, update.external_account_id)
    route = db.scalar(
        select(ChannelRoute).where(
            ChannelRoute.platform == platform,
            ChannelRoute.external_account_id == update.external_account_id,
        )
    )
    if route is None:
        return
    bind_context(db, None, route.tenant_id)
    message = db.scalar(
        select(Message).where(Message.platform == platform, Message.external_message_id == update.external_message_id)
    )
    if message is not None:
        message.delivery_status = update.status


def simulate_dashboard_message(
    db: Session,
    business: Business,
    text: str,
    conversation_id: uuid.UUID | None,
    media_kind: str = "text",
) -> dict:
    """Dashboard test chat. It is not a WhatsApp or Instagram message."""

    customer = db.scalar(select(Customer).where(Customer.display_name == "Dashboard simulator"))
    if customer is None:
        customer = Customer(tenant_id=business.id, display_name="Dashboard simulator", phone=None)
        db.add(customer)
        db.flush()
    conversation = None
    if conversation_id is not None:
        conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        conversation = Conversation(
            tenant_id=business.id,
            customer_id=customer.id,
            channel="dashboard",
            status="open",
            context={},
        )
        db.add(conversation)
        db.flush()
    inbound = Message(
        tenant_id=business.id,
        conversation_id=conversation.id,
        customer_id=customer.id,
        platform="dashboard",
        external_message_id=new_local_message_id(),
        direction="inbound",
        content=(text or "[Voice message]")[:4000],
        media_kind=media_kind if media_kind in {"text", "audio", "image"} else "text",
        delivery_status="development_not_sent",
    )
    db.add(inbound)
    conversation.unread_count = int(conversation.unread_count or 0) + 1
    conversation.updated_at = utcnow()
    allowance = consume_inbound_message(db, business.id)
    if allowance != "allowed":
        reply = "The plan limit or subscription status blocked an automatic reply. No order was created."
        handover = True
        order_id = None
        provider = "none"
        live = False
        language = "en"
        owner_text = reply
        result = None
    else:
        result = reply_to_customer(
            db,
            business=business,
            conversation=conversation,
            customer=customer,
            text=text,
            media_kind=inbound.media_kind,
        )
        reply = result.text
        handover = result.handover
        order_id = result.order_id
        provider = result.provider
        live = result.live_provider
        language = result.language
        owner_text = result.owner_text
    outbound = Message(
        tenant_id=business.id,
        conversation_id=conversation.id,
        customer_id=customer.id,
        platform="dashboard",
        external_message_id=new_local_message_id(),
        direction="outbound",
        content=reply,
        detected_language=language,
        owner_translation=owner_text,
        delivery_status="development_not_sent",
    )
    db.add(outbound)
    if result is not None:
        _annotate(inbound, result, text, business)
    return {
        "conversation_id": conversation.id,
        "reply": reply,
        "order_id": order_id,
        "handover": handover,
        "provider": provider,
        "live_provider": live,
        "development": True,
        "language": language,
        "owner_text": owner_text,
    }


def deliver_message(db: Session, message: Message, connection: ChannelConnection) -> None:
    if connection.platform == "whatsapp" and connection.status == "otp_linked":
        try:
            from app.core.security import decrypt_secret
            from app.integrations.openclaw_client import send_whatsapp_text as openclaw_send

            secret = json.loads(decrypt_secret(connection.credentials_encrypted or ""))
            phone = str(secret.get("phone") or "").strip()
            if not phone:
                raise AppError("missing_recipient", "The linked WhatsApp number is missing.", 400)
            # Prefer the conversation customer phone/id when present.
            try:
                recipient = _recipient_for(db, message)
                digits = "".join(ch for ch in recipient if ch.isdigit())
                if len(digits) >= 10:
                    phone = digits
            except AppError:
                pass
            external_id = openclaw_send(phone_digits=phone, text=message.content)
            message.external_message_id = external_id
            message.delivery_status = "sent"
        except AppError:
            message.delivery_status = "failed"
            notify(
                db,
                message.tenant_id,
                "automation_failure",
                "Outbound message failed",
                "OpenClaw could not send the WhatsApp reply.",
            )
        return
    if connection.mode != "live":
        message.delivery_status = "development_not_sent"
        return
    try:
        secret = load_secret(connection)
        recipient = _recipient_for(db, message)
        if connection.platform == "whatsapp":
            external_id = send_whatsapp_text(connection.external_account_id, secret["access_token"], recipient, message.content)
        elif connection.platform == "instagram":
            external_id = send_instagram_text(
                connection.external_account_id,
                secret["access_token"],
                recipient,
                message.content,
                secret.get("login_method") or "instagram",
            )
        elif connection.platform == "messenger":
            external_id = send_messenger_text(
                connection.external_account_id,
                secret["access_token"],
                recipient,
                message.content,
            )
        elif connection.platform == "telegram":
            external_id = send_telegram_text(secret["access_token"], recipient, message.content)
        else:
            raise AppError("channel_unavailable", "This channel cannot send messages.", 400)
        message.external_message_id = external_id
        message.delivery_status = "sent"
    except AppError:
        message.delivery_status = "failed"
        notify(
            db,
            message.tenant_id,
            "automation_failure",
            "Outbound message failed",
            f"A {connection.platform} reply could not be sent. Live mode was attempted.",
        )


def _annotate(message: Message, result, source_text: str, business: Business) -> None:
    from app.services.language import owner_gloss, settings_for

    message.detected_language = result.language
    if message.direction == "inbound":
        message.owner_translation = owner_gloss(source_text, result.language, settings_for(business)["dashboard_language"])
    else:
        message.owner_translation = result.owner_text


def _store_outbound(db, business, conversation, customer, connection, text: str, result=None) -> Message:
    deliver_live = connection.mode == "live" or connection.status == "otp_linked"
    outbound = Message(
        tenant_id=business.id,
        conversation_id=conversation.id,
        customer_id=customer.id,
        platform=connection.platform,
        connected_account_id=connection.id,
        external_message_id=new_local_message_id(),
        direction="outbound",
        content=text,
        detected_language=result.language if result is not None else "",
        owner_translation=result.owner_text if result is not None else "",
        delivery_status="queued" if deliver_live else "development_not_sent",
    )
    db.add(outbound)
    db.flush()
    if connection.status == "otp_linked":
        # Send immediately so OpenClaw inbound webhooks do not wait on Celery.
        deliver_message(db, outbound, connection)
    elif connection.mode == "live":
        _enqueue_send(outbound.id)
    return outbound


def _enqueue_send(message_id: uuid.UUID) -> None:
    try:
        from app.workers.tasks import send_outbound

        send_outbound.delay(str(message_id))
    except Exception:
        # The row stays queued. The worker sweep sends it later.
        return


def _customer_for(db: Session, tenant_id: uuid.UUID, message: NormalizedInbound) -> Customer:
    identity = db.scalar(
        select(CustomerIdentity).where(
            CustomerIdentity.platform == message.platform,
            CustomerIdentity.external_id == message.external_sender_id,
        )
    )
    if identity is not None:
        customer = db.get(Customer, identity.customer_id)
        if customer is not None:
            return customer
    customer = Customer(
        tenant_id=tenant_id,
        display_name=message.sender_name or "Customer",
        phone=message.sender_phone,
    )
    db.add(customer)
    db.flush()
    db.add(
        CustomerIdentity(
            tenant_id=tenant_id,
            customer_id=customer.id,
            platform=message.platform,
            external_id=message.external_sender_id,
        )
    )
    return customer


def _conversation_for(db, tenant_id, customer, connection, platform: str) -> Conversation:
    existing = db.scalar(
        select(Conversation)
        .where(
            Conversation.customer_id == customer.id,
            Conversation.channel == platform,
            Conversation.status.in_(("open", "handed_over")),
        )
        .order_by(Conversation.updated_at.desc())
    )
    if existing is not None:
        return existing
    conversation = Conversation(
        tenant_id=tenant_id,
        customer_id=customer.id,
        channel=platform,
        connected_account_id=connection.id,
        status="open",
        context={},
    )
    db.add(conversation)
    db.flush()
    return conversation


def list_inbox(db: Session, channel: str | None) -> list[dict]:
    from app.integrations.inbox_catalog import INBOX_PLATFORMS

    known = {item["id"] for item in INBOX_PLATFORMS} | {"dashboard", "manual"}
    if channel and channel not in known:
        raise AppError("unknown_channel", "That channel is not part of this inbox.", 400)
    query = select(Conversation).order_by(Conversation.updated_at.desc()).limit(100)
    if channel:
        query = query.where(Conversation.channel == channel)
    rows = []
    for conversation in db.scalars(query):
        customer = db.get(Customer, conversation.customer_id)
        last = db.scalar(
            select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at.desc())
        )
        order_count = db.scalar(
            select(func.count()).select_from(Order).where(
                Order.customer_id == conversation.customer_id,
                Order.channel == conversation.channel,
            )
        ) or 0
        rows.append(
            {
                "id": conversation.id,
                "channel": conversation.channel,
                "status": conversation.status,
                "unread_count": conversation.unread_count,
                "customer_name": customer.display_name if customer else "Customer",
                "ai_status": "handed_over" if conversation.status == "handed_over" else "automatic",
                "assignment": "not_available",
                "last_message": (last.content[:160] if last else ""),
                "updated_at": conversation.updated_at,
                "related_orders": int(order_count),
                "connected": conversation.channel in {"whatsapp", "instagram", "dashboard", "manual"},
            }
        )
    return rows


def _recipient_for(db: Session, message: Message) -> str:
    inbound = db.scalar(
        select(Message)
        .where(
            Message.conversation_id == message.conversation_id,
            Message.direction == "inbound",
        )
        .order_by(Message.created_at.desc())
    )
    if inbound is None:
        raise AppError("missing_recipient", "There is no customer address for this reply.", 400)
    identity = db.scalar(select(CustomerIdentity).where(CustomerIdentity.customer_id == message.customer_id))
    if identity is None:
        raise AppError("missing_recipient", "The customer channel id is missing.", 400)
    return identity.external_id
