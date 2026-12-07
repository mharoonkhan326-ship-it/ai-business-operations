"""Send WhatsApp text through a local OpenClaw gateway (WhatsApp Web session)."""

from __future__ import annotations

import shlex
import subprocess

from app.config import get_settings
from app.core.errors import AppError


def openclaw_enabled() -> bool:
    settings = get_settings()
    return bool(settings.openclaw_enabled and settings.openclaw_docker_container.strip())


def send_whatsapp_text(*, phone_digits: str, text: str) -> str:
    """Deliver a WhatsApp text via OpenClaw. phone_digits are digits only, with country code."""

    settings = get_settings()
    if not openclaw_enabled():
        raise AppError("openclaw_disabled", "OpenClaw WhatsApp delivery is not enabled.", 503)
    target = "+" + phone_digits.lstrip("+")
    body = (text or "").strip()
    if not body:
        raise AppError("empty_message", "Message text is required.", 400)
    container = settings.openclaw_docker_container.strip()
    # Keep the message as a single argv element; never interpolate into a shell string.
    command = [
        "docker",
        "exec",
        container,
        "openclaw",
        "message",
        "send",
        "--channel",
        "whatsapp",
        "--target",
        target,
        "--message",
        body[:3500],
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=settings.openclaw_timeout_seconds,
            check=False,
        )
    except FileNotFoundError as exc:
        raise AppError("openclaw_unavailable", "Docker is not available to reach OpenClaw.", 503) from exc
    except subprocess.TimeoutExpired as exc:
        raise AppError("openclaw_unavailable", "OpenClaw timed out while sending WhatsApp.", 503) from exc
    output = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    if completed.returncode != 0:
        raise AppError("openclaw_unavailable", "OpenClaw could not send the WhatsApp message.", 503)
    for line in output.splitlines():
        if "Message ID:" in line:
            return line.split("Message ID:", 1)[1].strip() or "openclaw"
    return "openclaw"


def describe_send_command(phone_digits: str) -> str:
    settings = get_settings()
    return (
        f"docker exec {shlex.quote(settings.openclaw_docker_container)} "
        f"openclaw message send --channel whatsapp --target +{phone_digits}"
    )
