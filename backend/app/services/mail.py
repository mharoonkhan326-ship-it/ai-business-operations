"""Outbound mail for account links. Tokens are never returned by the API."""

import smtplib
from email.message import EmailMessage

from app.config import get_settings


class MailDeliveryError(Exception):
    pass


def send_email(to: str, subject: str, body: str) -> bool:
    settings = get_settings()
    if not settings.mail_configured:
        return False
    message = EmailMessage()
    message["To"] = to
    message["From"] = settings.smtp_from or settings.smtp_username or "noreply@localhost"
    message["Subject"] = subject
    message.set_content(body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as client:
            if settings.smtp_tls:
                client.starttls()
            if settings.smtp_username:
                client.login(settings.smtp_username, settings.smtp_password or "")
            client.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise MailDeliveryError("The mail server rejected the message.") from exc
    return True


def account_link(path: str, token: str) -> str:
    base = get_settings().public_app_url.rstrip("/")
    return f"{base}{path}?token={token}"
