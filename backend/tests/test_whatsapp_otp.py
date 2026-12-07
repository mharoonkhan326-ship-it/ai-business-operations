"""WhatsApp OTP link flow. Uses Redis. Does not call Meta."""

from tests.test_platform import business_headers, create_business, register


def test_whatsapp_otp_link_and_logout(client, monkeypatch):
    monkeypatch.setenv("OPENCLAW_ENABLED", "false")
    from app.config import get_settings

    get_settings.cache_clear()
    register(client, "wa-otp@example.com")
    business = create_business(client, "OTP Shop", plan="growth")
    headers = business_headers(client, business["id"])

    started = client.post(
        "/api/integrations/whatsapp/otp/start",
        headers=headers,
        json={"display_name": "Haroon Shop", "phone": "+92 300 1234567"},
    )
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["delivery"] == "shown"
    assert body["phone"] == "923001234567"
    assert body["otp_code"]
    assert len(body["otp_code"]) == 6
    get_settings.cache_clear()

    bad = client.post(
        "/api/integrations/whatsapp/otp/verify",
        headers=headers,
        json={"phone": "923001234567", "otp_code": "000000"},
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_otp"

    linked = client.post(
        "/api/integrations/whatsapp/otp/verify",
        headers=headers,
        json={"phone": "923001234567", "otp_code": body["otp_code"]},
    )
    assert linked.status_code == 200, linked.text
    row = linked.json()
    assert row["platform"] == "whatsapp"
    assert row["otp_linked"] is True
    assert row["status"] == "otp_linked"
    assert row["live"] is False
    assert "Haroon Shop" in row["display_name"]
    assert "923001234567" in row["display_name"]

    listed = client.get("/api/integrations", headers=headers)
    assert listed.status_code == 200
    connections = listed.json()["connections"]
    otp_rows = [item for item in connections if item.get("otp_linked")]
    assert len(otp_rows) == 1

    logged_out = client.post(f"/api/integrations/{row['id']}/whatsapp-logout", headers=headers)
    assert logged_out.status_code == 200, logged_out.text
    assert logged_out.json()["status"] == "disconnected"
    assert logged_out.json()["otp_linked"] is False


def test_whatsapp_otp_rejects_short_phone(client, monkeypatch):
    monkeypatch.setenv("OPENCLAW_ENABLED", "false")
    from app.config import get_settings

    get_settings.cache_clear()
    register(client, "wa-otp-bad@example.com")
    business = create_business(client, "OTP Bad Shop")
    headers = business_headers(client, business["id"])
    response = client.post(
        "/api/integrations/whatsapp/otp/start",
        headers=headers,
        json={"display_name": "Owner", "phone": "12345678"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_phone"
    get_settings.cache_clear()


def test_whatsapp_otp_uses_openclaw_when_enabled(client, monkeypatch):
    monkeypatch.setenv("OPENCLAW_ENABLED", "true")
    monkeypatch.setenv("OPENCLAW_DOCKER_CONTAINER", "Project2")
    from app.config import get_settings

    get_settings.cache_clear()
    sent = {}

    def fake_send(*, phone_digits: str, text: str) -> str:
        sent["phone"] = phone_digits
        sent["text"] = text
        return "oc-msg-1"

    monkeypatch.setattr("app.integrations.openclaw_client.send_whatsapp_text", fake_send)
    monkeypatch.setattr("app.integrations.openclaw_client.openclaw_enabled", lambda: True)
    register(client, "wa-otp-oc@example.com")
    business = create_business(client, "OTP OpenClaw Shop", plan="growth")
    headers = business_headers(client, business["id"])
    started = client.post(
        "/api/integrations/whatsapp/otp/start",
        headers=headers,
        json={"display_name": "Haroon", "phone": "923001112233"},
    )
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["delivery"] == "openclaw"
    assert "otp_code" not in body
    assert sent["phone"] == "923001112233"
    assert "verification code" in sent["text"].casefold()
    get_settings.cache_clear()
