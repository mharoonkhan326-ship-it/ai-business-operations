"""Live Telegram Bot API calls. Development connections never import this behavior."""

import re

import httpx

from app.core.errors import AppError
from app.integrations.base import require_external_id


def _bot_url(token: str, method: str) -> str:
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{30,}", token or ""):
        raise AppError("invalid_token", "The Telegram bot token looks incomplete.", 400)
    if method not in {"getMe", "sendMessage"}:
        raise AppError("invalid_method", "That Telegram method is not used.", 400)
    return f"https://api.telegram.org/bot{token}/{method}"


def check_telegram(bot_id: str, token: str) -> int:
    safe_id = require_external_id(bot_id)
    try:
        response = httpx.get(_bot_url(token, "getMe"), timeout=20)
    except httpx.HTTPError:
        return 503
    if response.status_code >= 400:
        return response.status_code
    body = response.json()
    result = body.get("result") or {}
    if not body.get("ok") or str(result.get("id") or "") != safe_id:
        return 409
    return 200


def send_telegram_text(token: str, recipient: str, text: str) -> str:
    safe_recipient = require_external_id(recipient)
    try:
        response = httpx.post(
            _bot_url(token, "sendMessage"),
            json={"chat_id": safe_recipient, "text": text[:4096]},
            timeout=20,
        )
    except httpx.HTTPError as exc:
        raise AppError("channel_send_failed", "Telegram could not be reached.", 502) from exc
    if response.status_code >= 400:
        raise AppError("channel_send_failed", f"Telegram returned HTTP {response.status_code}.", 502)
    body = response.json()
    result = body.get("result") or {}
    if not body.get("ok") or result.get("message_id") is None:
        raise AppError("channel_send_failed", "Telegram did not accept the message.", 502)
    return str(result["message_id"])
