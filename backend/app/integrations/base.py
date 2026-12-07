"""Channel contract. The AI engine talks to normalized messages, not to Meta."""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from app.core.errors import AppError

GRAPH_HOST = "graph.facebook.com"
INSTAGRAM_HOST = "graph.instagram.com"


@dataclass
class NormalizedInbound:
    platform: str
    external_account_id: str
    external_sender_id: str
    external_message_id: str
    text: str
    timestamp: datetime
    sender_phone: str | None = None
    sender_name: str | None = None
    media_kind: str = "text"


@dataclass
class DeliveryUpdate:
    external_account_id: str
    external_message_id: str
    status: str


def require_graph_version(version: str) -> str:
    if not re.fullmatch(r"v\d+\.\d+", version or ""):
        raise AppError("invalid_graph_version", "META_GRAPH_API_VERSION must look like v27.0.", 500)
    return version


def require_external_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,160}", value or "") or ".." in (value or ""):
        raise AppError("invalid_account_id", "The external account id contains unsupported characters.", 400)
    return value


def whatsapp_messages_url(version: str, phone_number_id: str) -> str:
    safe_version = require_graph_version(version)
    safe_id = require_external_id(phone_number_id)
    return f"https://{GRAPH_HOST}/{safe_version}/{safe_id}/messages"


def instagram_messages_url(version: str, account_id: str, login_method: str) -> str:
    safe_version = require_graph_version(version)
    safe_id = require_external_id(account_id)
    if login_method == "instagram":
        return f"https://{INSTAGRAM_HOST}/{safe_version}/{safe_id}/messages"
    if login_method == "facebook":
        return f"https://{GRAPH_HOST}/{safe_version}/{safe_id}/messages"
    raise AppError("invalid_login_method", "Instagram login method must be instagram or facebook.", 400)


def graph_node_url(host: str, version: str, node_id: str) -> str:
    if host not in {GRAPH_HOST, INSTAGRAM_HOST}:
        raise AppError("invalid_host", "Outbound calls are limited to official Meta hosts.", 400)
    return f"https://{host}/{require_graph_version(version)}/{require_external_id(node_id)}"


def unix_timestamp(value) -> datetime:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return datetime.now(timezone.utc)


def new_local_message_id() -> str:
    return f"local-{uuid.uuid4()}"
