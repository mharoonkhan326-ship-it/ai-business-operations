"""WhatsApp OTP link for a shop.

Local development shows the code on screen. Live WhatsApp delivery needs Meta
credentials later. OTP never creates prices or orders.
"""

from __future__ import annotations

import json
import re
import secrets
import uuid

import redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import encrypt_secret, hash_token, utcnow
from app.models.tables import Business, ChannelConnection
from app.services.channels import disconnect, _upsert
from app.services.common import audit, notify

OTP_TTL_SECONDS = 600
OTP_COOLDOWN_SECONDS = 60
MAX_ATTEMPTS = 5


def normalize_whatsapp_phone(value: str) -> str:
    digits = re.sub(r"\D", "", (value or "").strip())
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) < 10 or len(digits) > 15:
        raise AppError("invalid_phone", "Enter a valid WhatsApp number with country code.", 400)
    return digits


def start_whatsapp_otp(
    db: Session,
    *,
    business: Business,
    actor_id: uuid.UUID,
    display_name: str,
    phone: str,
) -> dict:
    name = (display_name or "").strip()
    if len(name) < 2 or len(name) > 120:
        raise AppError("invalid_name", "Enter the name that should appear on this WhatsApp link.", 400)
    phone_digits = normalize_whatsapp_phone(phone)
    client = _redis()
    cooldown_key = f"wa_otp_cool:{business.id}:{phone_digits}"
    if client.exists(cooldown_key):
        raise AppError("otp_cooldown", "Wait a minute before requesting another code.", 429)

    code = f"{secrets.randbelow(1_000_000):06d}"
    payload = {
        "otp_hash": hash_token(code),
        "display_name": name,
        "phone": phone_digits,
        "actor_id": str(actor_id),
        "attempts": 0,
        "created_at": utcnow().isoformat(),
    }
    client.setex(f"wa_otp:{business.id}:{phone_digits}", OTP_TTL_SECONDS, json.dumps(payload))
    client.setex(cooldown_key, OTP_COOLDOWN_SECONDS, "1")
    audit(
        db,
        tenant_id=business.id,
        actor_user_id=actor_id,
        action="channel.whatsapp_otp_started",
        entity_type="business",
        entity_id=str(business.id),
        details={"phone_suffix": phone_digits[-4:]},
    )

    settings = get_settings()
    message = (
        f"AI Ops verification code: {code}. "
        "Enter this code in the app within 10 minutes. Do not share it."
    )
    from app.integrations.openclaw_client import openclaw_enabled, send_whatsapp_text

    if openclaw_enabled():
        try:
            send_whatsapp_text(phone_digits=phone_digits, text=message)
            return {
                "detail": "A WhatsApp code was sent through OpenClaw. Enter it below.",
                "delivery": "openclaw",
                "phone": phone_digits,
                "expires_in_seconds": OTP_TTL_SECONDS,
            }
        except AppError:
            # Fall back to on-screen code for local testing when OpenClaw send fails.
            pass

    if settings.app_env == "production" and not settings.expose_dev_tokens:
        raise AppError(
            "otp_delivery_unavailable",
            "WhatsApp OTP delivery failed. Check that OpenClaw is running and WhatsApp is linked.",
            503,
        )
    return {
        "detail": (
            "OpenClaw did not deliver the WhatsApp message, so the code is shown here. "
            "It expires in 10 minutes."
        ),
        "delivery": "shown",
        "phone": phone_digits,
        "expires_in_seconds": OTP_TTL_SECONDS,
        "otp_code": code,
    }


def verify_whatsapp_otp(
    db: Session,
    *,
    business: Business,
    actor_id: uuid.UUID,
    phone: str,
    otp_code: str,
) -> ChannelConnection:
    phone_digits = normalize_whatsapp_phone(phone)
    code = (otp_code or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        raise AppError("invalid_otp", "Enter the 6-digit code from WhatsApp.", 400)

    client = _redis()
    key = f"wa_otp:{business.id}:{phone_digits}"
    raw = client.get(key)
    if not raw:
        raise AppError("otp_expired", "That code expired or was not found. Request a new one.", 400)
    payload = json.loads(raw)
    attempts = int(payload.get("attempts") or 0)
    if attempts >= MAX_ATTEMPTS:
        client.delete(key)
        raise AppError("otp_locked", "Too many incorrect attempts. Request a new code.", 400)
    if hash_token(code) != payload.get("otp_hash"):
        payload["attempts"] = attempts + 1
        ttl = client.ttl(key)
        client.setex(key, ttl if ttl and ttl > 0 else OTP_TTL_SECONDS, json.dumps(payload))
        raise AppError("invalid_otp", "That code is not correct.", 400)

    client.delete(key)
    name = str(payload.get("display_name") or "WhatsApp").strip()[:120]
    from app.integrations.openclaw_client import openclaw_enabled

    settings = get_settings()
    # Stable account id so OpenClaw inbound webhooks can route without knowing the phone.
    external_id = (
        (settings.openclaw_external_account_id or "openclaw-whatsapp").strip()
        if openclaw_enabled()
        else f"otp-{phone_digits}"
    )

    secret = encrypt_secret(
        json.dumps(
            {
                "link_method": "openclaw" if openclaw_enabled() else "otp",
                "phone": phone_digits,
                "owner_name": name,
            }
        )
    )
    # One active OTP-linked WhatsApp per business. Older OTP links are closed first.
    existing_links = list(
        db.scalars(
            select(ChannelConnection).where(
                ChannelConnection.tenant_id == business.id,
                ChannelConnection.platform == "whatsapp",
                ChannelConnection.status == "otp_linked",
            )
        )
    )
    for row in existing_links:
        if row.external_account_id != external_id:
            disconnect(db, row, actor_id)

    connection = _upsert(
        db,
        business=business,
        actor_id=actor_id,
        platform="whatsapp",
        external_id=external_id,
        display_name=f"{name} ({phone_digits})",
        mode="development",
        status="otp_linked",
        secret=secret,
    )
    notify(
        db,
        business.id,
        "platform_connected",
        "WhatsApp linked",
        f"{name} linked WhatsApp ending in {phone_digits[-4:]}. AI replies stay on this shop until the channel is logged out.",
    )
    audit(
        db,
        tenant_id=business.id,
        actor_user_id=actor_id,
        action="channel.whatsapp_otp_verified",
        entity_type="channel",
        entity_id=str(connection.id),
        details={"phone_suffix": phone_digits[-4:]},
    )
    return connection


def logout_whatsapp_otp(db: Session, connection: ChannelConnection, actor_id: uuid.UUID) -> ChannelConnection:
    if connection.platform != "whatsapp" or connection.status != "otp_linked":
        raise AppError("not_otp_link", "That connection is not a WhatsApp OTP link.", 400)
    return disconnect(db, connection, actor_id)


def _redis():
    settings = get_settings()
    try:
        client = redis.Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
        client.ping()
        return client
    except redis.RedisError as exc:
        raise AppError("redis_unavailable", "The verification service is temporarily unavailable.", 503) from exc
