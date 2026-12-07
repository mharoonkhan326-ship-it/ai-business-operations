"""Parse official WhatsApp and Instagram webhook bodies into normalized messages."""

from datetime import datetime, timezone

from app.core.errors import AppError
from app.integrations.base import DeliveryUpdate, NormalizedInbound, new_local_message_id, unix_timestamp


def parse_whatsapp(payload: dict) -> tuple[list[NormalizedInbound], list[DeliveryUpdate]]:
    if payload.get("object") not in {None, "whatsapp_business_account"}:
        raise AppError("invalid_event", "This payload is not a WhatsApp business account event.", 400)
    messages: list[NormalizedInbound] = []
    updates: list[DeliveryUpdate] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            metadata = value.get("metadata") or {}
            account_id = str(metadata.get("phone_number_id") or "")
            if not account_id:
                continue
            names = {}
            for contact in value.get("contacts") or []:
                profile = contact.get("profile") or {}
                if contact.get("wa_id") and profile.get("name"):
                    names[str(contact["wa_id"])] = str(profile["name"])[:160]
            for item in value.get("messages") or []:
                kind = item.get("type") or "text"
                if kind == "text" or kind is None:
                    text = str((item.get("text") or {}).get("body") or "").strip()
                    media_kind = "text"
                elif kind == "audio":
                    text = "[Voice message]"
                    media_kind = "audio"
                elif kind == "image":
                    text = str((item.get("image") or {}).get("caption") or "[Image]").strip()
                    media_kind = "image"
                else:
                    text = "[This message type is not supported yet.]"
                    media_kind = "unsupported"
                if not item.get("id") or not item.get("from"):
                    continue
                messages.append(
                    NormalizedInbound(
                        platform="whatsapp",
                        external_account_id=account_id,
                        external_sender_id=str(item["from"]),
                        external_message_id=str(item["id"]),
                        text=text or "[Empty message]",
                        timestamp=unix_timestamp(item.get("timestamp")),
                        sender_phone=str(item["from"]),
                        sender_name=names.get(str(item["from"])),
                        media_kind=media_kind,
                    )
                )
            for status in value.get("statuses") or []:
                if status.get("id") and status.get("status"):
                    updates.append(
                        DeliveryUpdate(
                            external_account_id=account_id,
                            external_message_id=str(status["id"]),
                            status=str(status["status"])[:40],
                        )
                    )
    return messages, updates


def parse_instagram(payload: dict) -> tuple[list[NormalizedInbound], list[DeliveryUpdate]]:
    if payload.get("object") not in {None, "instagram"}:
        raise AppError("invalid_event", "This payload is not an Instagram messaging event.", 400)
    messages: list[NormalizedInbound] = []
    for entry in payload.get("entry") or []:
        account_id = str(entry.get("id") or "")
        if not account_id:
            continue
        for event in entry.get("messaging") or []:
            message = event.get("message") or {}
            if message.get("is_echo"):
                continue
            if not message.get("mid"):
                continue
            sender = str((event.get("sender") or {}).get("id") or "")
            if not sender:
                continue
            text = message.get("text")
            media_kind = "text"
            attachments = message.get("attachments") or []
            if not isinstance(text, str) or not text.strip():
                if attachments and attachments[0].get("type") == "audio":
                    text = "[Voice message]"
                    media_kind = "audio"
                elif attachments and attachments[0].get("type") == "image":
                    text = "[Image]"
                    media_kind = "image"
                else:
                    text = "[This message has no text. Only text replies are supported in this prototype.]"
            messages.append(
                NormalizedInbound(
                    platform="instagram",
                    external_account_id=account_id,
                    external_sender_id=sender,
                    external_message_id=str(message["mid"]),
                    text=text.strip(),
                    timestamp=unix_timestamp(event.get("timestamp")),
                    media_kind=media_kind,
                )
            )
    return messages, []


def parse_messenger(payload: dict) -> tuple[list[NormalizedInbound], list[DeliveryUpdate]]:
    if payload.get("object") not in {None, "page"}:
        raise AppError("invalid_event", "This payload is not a Messenger page event.", 400)
    messages: list[NormalizedInbound] = []
    for entry in payload.get("entry") or []:
        account_id = str(entry.get("id") or "")
        if not account_id:
            continue
        for event in entry.get("messaging") or []:
            message = event.get("message") or {}
            if message.get("is_echo") or not message.get("mid"):
                continue
            sender = str((event.get("sender") or {}).get("id") or "")
            if not sender:
                continue
            text = message.get("text")
            media_kind = "text"
            attachments = message.get("attachments") or []
            if not isinstance(text, str) or not text.strip():
                if attachments and attachments[0].get("type") == "image":
                    text = "[Image]"
                    media_kind = "image"
                elif attachments and attachments[0].get("type") == "audio":
                    text = "[Voice message]"
                    media_kind = "audio"
                else:
                    text = "[This message has no text.]"
            messages.append(
                NormalizedInbound(
                    platform="messenger",
                    external_account_id=account_id,
                    external_sender_id=sender,
                    external_message_id=str(message["mid"]),
                    text=text.strip(),
                    timestamp=unix_timestamp(event.get("timestamp")),
                    media_kind=media_kind,
                )
            )
    return messages, []


def _openclaw_outbound_echo(text: str) -> bool:
    """Skip texts this bridge already sent, so self-chat does not loop."""

    folded = text.casefold()
    if folded.startswith("ai ops verification code:"):
        return True
    if "no_reply" in folded or "i have noted the current time for reference" in folded:
        return True
    return False


def parse_openclaw(payload: dict) -> tuple[list[NormalizedInbound], list[DeliveryUpdate]]:
    """Normalize OpenClaw message:received forwards into WhatsApp inbox events."""

    channel = str(payload.get("channelId") or payload.get("channel") or "").strip().lower()
    if channel and channel != "whatsapp":
        return [], []
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    text = str(payload.get("content") or payload.get("text") or payload.get("body") or "").strip()
    if not text or _openclaw_outbound_echo(text):
        return [], []
    raw_from = str(
        payload.get("from")
        or meta.get("senderE164")
        or meta.get("senderId")
        or payload.get("sender")
        or ""
    ).strip()
    digits = "".join(ch for ch in raw_from if ch.isdigit())
    if len(digits) < 8:
        return [], []
    message_id = str(payload.get("messageId") or payload.get("id") or "").strip() or new_local_message_id()
    account_id = str(payload.get("external_account_id") or "openclaw-whatsapp").strip() or "openclaw-whatsapp"
    sender_name = str(meta.get("senderName") or payload.get("senderName") or "").strip() or None
    ts = payload.get("timestamp")
    if isinstance(ts, (int, float)) and ts > 1_000_000_000_000:
        timestamp = datetime.fromtimestamp(float(ts) / 1000.0, tz=timezone.utc)
    else:
        timestamp = unix_timestamp(ts)
    return (
        [
            NormalizedInbound(
                platform="whatsapp",
                external_account_id=account_id,
                external_sender_id=digits,
                external_message_id=f"oc-{message_id}"[:160],
                text=text[:4000],
                timestamp=timestamp,
                sender_phone=digits,
                sender_name=sender_name,
            )
        ],
        [],
    )


def parse_telegram(payload: dict) -> tuple[list[NormalizedInbound], list[DeliveryUpdate]]:
    account_id = str(payload.get("_bot_id") or "")
    message = payload.get("message") or payload.get("edited_message") or {}
    sender = message.get("from") or {}
    chat = message.get("chat") or {}
    if not account_id or not message.get("message_id") or not chat.get("id"):
        return [], []
    text = message.get("text") or message.get("caption")
    media_kind = "text"
    if not isinstance(text, str) or not text.strip():
        if message.get("photo"):
            text = "[Image]"
            media_kind = "image"
        elif message.get("voice") or message.get("audio"):
            text = "[Voice message]"
            media_kind = "audio"
        else:
            text = "[This message has no text.]"
    name = " ".join(part for part in (sender.get("first_name"), sender.get("last_name")) if part)
    messages = [
        NormalizedInbound(
            platform="telegram",
            external_account_id=account_id,
            external_sender_id=str(chat["id"]),
            external_message_id=str(message["message_id"]),
            text=str(text).strip(),
            timestamp=unix_timestamp(message.get("date")),
            sender_name=name[:160] or None,
            media_kind=media_kind,
        )
    ]
    return messages, []
