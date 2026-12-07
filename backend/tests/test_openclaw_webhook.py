"""OpenClaw inbound webhook → WhatsApp inbox reply path."""

import uuid

from tests.test_platform import business_headers, create_business, register


def test_openclaw_webhook_ingests_and_queues_reply(client, monkeypatch):
    monkeypatch.setenv("OPENCLAW_WEBHOOK_SECRET", "test-openclaw-secret")
    monkeypatch.setenv("OPENCLAW_EXTERNAL_ACCOUNT_ID", "openclaw-whatsapp")
    monkeypatch.setenv("OPENCLAW_ENABLED", "false")
    monkeypatch.setenv("AI_PROVIDER", "mock")
    from app.config import get_settings

    get_settings.cache_clear()
    sent = {}

    def fake_send(*, phone_digits: str, text: str) -> str:
        sent["phone"] = phone_digits
        sent["text"] = text
        return "oc-out-1"

    monkeypatch.setattr("app.integrations.openclaw_client.send_whatsapp_text", fake_send)

    register(client, "oc-bridge@example.com")
    business = create_business(client, "OpenClaw Bridge Shop", plan="growth")
    headers = business_headers(client, business["id"])

    started = client.post(
        "/api/integrations/whatsapp/otp/start",
        headers=headers,
        json={"display_name": "Shop", "phone": "923001112244"},
    )
    assert started.status_code == 200, started.text
    code = started.json()["otp_code"]

    monkeypatch.setenv("OPENCLAW_ENABLED", "true")
    get_settings.cache_clear()
    monkeypatch.setattr("app.integrations.openclaw_client.openclaw_enabled", lambda: True)

    linked = client.post(
        "/api/integrations/whatsapp/otp/verify",
        headers=headers,
        json={"phone": "923001112244", "otp_code": code},
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["otp_linked"] is True
    assert linked.json()["external_account_id"] == "openclaw-whatsapp"

    inbound = client.post(
        "/api/webhooks/openclaw",
        headers={"Authorization": "Bearer test-openclaw-secret"},
        json={
            "channelId": "whatsapp",
            "from": "+923009998877",
            "content": "Do you sell shirts?",
            "messageId": f"wamid.{uuid.uuid4().hex}",
            "timestamp": 1_700_000_000,
        },
    )
    assert inbound.status_code == 200, inbound.text
    assert inbound.json()["status"] == "accepted"

    customers = client.get("/api/customers", headers=headers)
    assert customers.status_code == 200, customers.text
    assert customers.json(), "expected a customer created from OpenClaw inbound"
    detail = client.get(f"/api/customers/{customers.json()[0]['id']}", headers=headers).json()
    conversation_id = detail["conversations"][0]["id"]
    messages = client.get(f"/api/conversations/{conversation_id}", headers=headers).json()["messages"]
    outbound = [item for item in messages if item["direction"] == "outbound"]
    assert outbound, messages
    assert outbound[0]["delivery_status"] == "sent"
    assert sent.get("phone") == "923009998877"
    assert sent.get("text")
    get_settings.cache_clear()


def test_openclaw_parser_keeps_self_chat_and_drops_agent_noise():
    from app.integrations.parsers import parse_openclaw

    kept, _updates = parse_openclaw(
        {
            "channelId": "whatsapp",
            "from": "+923000000001",
            "content": "blue notebook",
            "messageId": "self-1",
            "fromMe": True,
            "metadata": {"fromMe": True},
        }
    )
    assert kept and kept[0].text == "blue notebook"
    assert kept[0].external_sender_id == "923000000001"

    dropped, _updates = parse_openclaw(
        {
            "channelId": "whatsapp",
            "from": "+923000000001",
            "content": "NO_REPLY\n\nI have noted the current time for reference: Friday.",
            "messageId": "noise-1",
        }
    )
    assert dropped == []


def test_openclaw_webhook_rejects_bad_token(client, monkeypatch):
    monkeypatch.setenv("OPENCLAW_ENABLED", "true")
    monkeypatch.setenv("OPENCLAW_WEBHOOK_SECRET", "test-openclaw-secret")
    from app.config import get_settings

    get_settings.cache_clear()
    response = client.post(
        "/api/webhooks/openclaw",
        headers={"Authorization": "Bearer wrong"},
        json={"channelId": "whatsapp", "from": "+923001112233", "content": "hi"},
    )
    assert response.status_code == 403
    get_settings.cache_clear()
