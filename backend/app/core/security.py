"""Password hashing, session tokens, and webhook signatures."""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings
from app.core.errors import AppError

_hasher = PasswordHasher()
# Used when the email does not exist, so login timing stays similar.
_DUMMY_HASH = _hasher.hash("not-a-real-password")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def verify_password_dummy() -> None:
    verify_password("not-a-real-password", _DUMMY_HASH)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def expiry(hours: int = 0, minutes: int = 0) -> datetime:
    return utcnow() + timedelta(hours=hours, minutes=minutes)


def signatures_match(expected: str, presented: str) -> bool:
    return hmac.compare_digest(expected, presented)


def meta_signature(raw_body: bytes, app_secret: str) -> str:
    digest = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_meta_signature(raw_body: bytes, header_value: str | None) -> None:
    settings = get_settings()
    if not settings.meta_app_secret:
        raise AppError(
            "webhook_not_configured",
            "Meta webhook secret is not configured. Unsigned webhooks are rejected.",
            503,
        )
    if not header_value:
        raise AppError("invalid_signature", "Missing webhook signature.", 403)
    expected = meta_signature(raw_body, settings.meta_app_secret)
    if not signatures_match(expected, header_value):
        raise AppError("invalid_signature", "Webhook signature does not match.", 403)


def verify_telegram_secret(header: str | None) -> None:
    settings = get_settings()
    secret = (settings.telegram_webhook_secret or "").strip()
    if not secret:
        raise AppError(
            "webhook_not_configured",
            "TELEGRAM_WEBHOOK_SECRET is not configured. Unsigned Telegram webhooks are rejected.",
            503,
        )
    if not header or not hmac.compare_digest(header, secret):
        raise AppError("invalid_signature", "Telegram webhook secret did not match.", 403)


def verify_billing_signature(raw_body: bytes, header_value: str | None) -> None:
    settings = get_settings()
    if not settings.billing_webhook_secret:
        raise AppError(
            "billing_not_configured",
            "Billing webhooks are disabled until a provider secret is configured.",
            503,
        )
    if not header_value:
        raise AppError("invalid_signature", "Missing billing signature.", 403)
    digest = hmac.new(
        settings.billing_webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    expected = f"sha256={digest}"
    if not signatures_match(expected, header_value):
        raise AppError("invalid_signature", "Billing signature does not match.", 403)


def encrypt_secret(value: str) -> str:
    settings = get_settings()
    if not settings.credentials_key:
        raise AppError(
            "credentials_key_missing",
            "Set CREDENTIALS_KEY before saving live integration tokens.",
            400,
        )
    try:
        fern = Fernet(settings.credentials_key.encode("utf-8"))
    except Exception as exc:
        raise AppError(
            "credentials_key_invalid",
            "CREDENTIALS_KEY is not a valid Fernet key.",
            500,
        ) from exc
    return fern.encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret(value: str) -> str:
    settings = get_settings()
    if not settings.credentials_key:
        raise AppError("credentials_key_missing", "CREDENTIALS_KEY is not configured.", 500)
    fern = Fernet(settings.credentials_key.encode("utf-8"))
    try:
        return fern.decrypt(value.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise AppError("credentials_unreadable", "Stored integration credentials could not be read.", 500) from exc
