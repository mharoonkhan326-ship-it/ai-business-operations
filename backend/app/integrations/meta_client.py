"""Live Meta calls.

These functions are used only for connections saved in live mode.
Development connections never reach this module.
"""

import httpx

from app.config import get_settings
from app.core.errors import AppError
from app.integrations.base import GRAPH_HOST, graph_node_url, instagram_messages_url, whatsapp_messages_url


def send_whatsapp_text(phone_number_id: str, token: str, recipient: str, text: str) -> str:
    settings = get_settings()
    url = whatsapp_messages_url(settings.meta_graph_api_version, phone_number_id)
    response = httpx.post(
        url,
        headers={"Authorization": f"Bearer {token}"},
        json={
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": recipient,
            "type": "text",
            "text": {"body": text[:4096]},
        },
        timeout=20,
    )
    return _message_id(response)


def send_instagram_text(account_id: str, token: str, recipient: str, text: str, login_method: str) -> str:
    settings = get_settings()
    url = instagram_messages_url(settings.meta_graph_api_version, account_id, login_method)
    response = httpx.post(
        url,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"recipient": {"id": recipient}, "message": {"text": text[:1000]}},
        timeout=20,
    )
    return _message_id(response)


def check_whatsapp(phone_number_id: str, token: str) -> int:
    settings = get_settings()
    url = graph_node_url("graph.facebook.com", settings.meta_graph_api_version, phone_number_id)
    response = httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    return response.status_code


def send_messenger_text(page_id: str, token: str, recipient: str, text: str) -> str:
    settings = get_settings()
    url = graph_node_url(GRAPH_HOST, settings.meta_graph_api_version, page_id) + "/messages"
    response = httpx.post(
        url,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"recipient": {"id": recipient}, "message": {"text": text[:2000]}},
        timeout=20,
    )
    return _message_id(response)


def check_instagram(account_id: str, token: str, login_method: str) -> int:
    settings = get_settings()
    host = "graph.instagram.com" if login_method == "instagram" else "graph.facebook.com"
    url = graph_node_url(host, settings.meta_graph_api_version, account_id)
    response = httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    return response.status_code


def check_messenger(page_id: str, token: str) -> int:
    settings = get_settings()
    url = graph_node_url(GRAPH_HOST, settings.meta_graph_api_version, page_id)
    response = httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    return response.status_code


def _message_id(response: httpx.Response) -> str:
    if response.status_code >= 400:
        raise AppError("channel_send_failed", f"The channel returned HTTP {response.status_code}.", 502)
    body = response.json()
    messages = body.get("messages") or []
    if messages and messages[0].get("id"):
        return str(messages[0]["id"])
    if body.get("message_id"):
        return str(body["message_id"])
    return "accepted"
