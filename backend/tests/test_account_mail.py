"""Account email and the gates that stay closed without external accounts."""

import uuid

import pytest

from app.core.errors import AppError
from app.core.security import verify_billing_signature, verify_meta_signature
from app.services.billing import change_plan
from tests.test_platform import PASSWORD, business_headers, create_business, csrf, register


def _enable_mail(monkeypatch):
    from app.services import auth as auth_service

    real_settings = auth_service.get_settings
    sent: list[tuple[str, str, str]] = []

    def settings():
        current = real_settings()
        current.mail_configured  # touch the real object
        return _MailSettings(current)

    def capture(to: str, subject: str, body: str) -> bool:
        sent.append((to, subject, body))
        return True

    monkeypatch.setattr(auth_service, "get_settings", settings)
    monkeypatch.setattr(auth_service, "send_email", capture)
    return sent


class _MailSettings:
    def __init__(self, current):
        self._current = current

    def __getattr__(self, name):
        return getattr(self._current, name)

    @property
    def mail_configured(self) -> bool:
        return True


def _token(body: str) -> str:
    start = body.index("token=") + len("token=")
    return body[start:].split()[0]


def test_reset_email_does_not_return_the_token(client, monkeypatch):
    sent = _enable_mail(monkeypatch)
    register(client, "reset@example.com")
    response = client.post("/api/auth/forgot-password", json={"email": "reset@example.com"})
    assert response.status_code == 200, response.text
    assert response.json()["delivery"] == "sent"
    token = _token(sent[-1][2])
    assert token not in response.text
    updated = client.post("/api/auth/reset-password", json={"token": token, "password": "replacement1"})
    assert updated.status_code == 200, updated.text
    client.post("/api/auth/logout", headers=csrf(client))
    signed_in = client.post(
        "/api/auth/login",
        json={"email": "reset@example.com", "password": "replacement1"},
    )
    assert signed_in.status_code == 200, signed_in.text


def test_verification_email_confirms_the_account(client, monkeypatch):
    sent = _enable_mail(monkeypatch)
    register(client, "verify@example.com")
    token = _token(sent[-1][2])
    confirmed = client.post("/api/auth/verify-email", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text
    me = client.get("/api/auth/me")
    assert me.json()["user"]["email_verified"] is True
    again = client.post("/api/auth/resend-verification", headers=csrf(client))
    assert again.json()["delivery"] == "already_verified"


def test_two_delivery_areas_keep_their_own_charges(client):
    register(client, "areas@example.com")
    business = create_business(client, "Area Shop")
    headers = business_headers(client, business["id"])
    saved = client.patch(
        "/api/business",
        headers=headers,
        json={
            "delivery_rules": [
                {"area": "Karachi", "charge_minor": 15000},
                {"area": "Lahore", "charge_minor": 25000},
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    assert [rule["area"] for rule in saved.json()["delivery_rules"]] == ["Karachi", "Lahore"]
    product = client.post(
        "/api/products",
        headers=headers,
        json={"name": "Notebook", "sku": "NOTE-1", "price_minor": 50000, "stock_quantity": 4, "is_available": True},
    )
    assert product.status_code == 200, product.text
    karachi = client.post(
        "/api/orders/quotes",
        headers=headers,
        json={"lines": [{"product_id": product.json()["id"], "quantity": 1}], "delivery_area": "Karachi"},
    )
    lahore = client.post(
        "/api/orders/quotes",
        headers=headers,
        json={"lines": [{"product_id": product.json()["id"], "quantity": 1}], "delivery_area": "Lahore"},
    )
    assert karachi.json()["delivery_minor"] == 15000
    assert lahore.json()["delivery_minor"] == 25000
    assert karachi.json()["total_minor"] == 65000
    assert lahore.json()["total_minor"] == 75000


def test_external_accounts_stay_closed_without_secrets(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("META_APP_SECRET", "")
    monkeypatch.setenv("BILLING_WEBHOOK_SECRET", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("AI_PROVIDER", "auto")
    monkeypatch.setenv("ALLOW_UNPAID_PLAN_CHANGES", "false")
    get_settings.cache_clear()
    try:
        assert get_settings().resolved_ai_provider == "mock"
        with pytest.raises(AppError) as meta_error:
            verify_meta_signature(b"{}", "sha256=abc")
        assert meta_error.value.status_code == 503
        with pytest.raises(AppError) as billing_error:
            verify_billing_signature(b"{}", "sha256=abc")
        assert billing_error.value.status_code == 503
        with pytest.raises(AppError) as plan_error:
            change_plan(None, uuid.uuid4(), uuid.uuid4(), "pro")
        assert plan_error.value.code == "payment_provider_required"
    finally:
        get_settings.cache_clear()


def test_local_reset_link_is_shown_when_mail_is_off(client, monkeypatch):
    from app.config import get_settings

    register(client, "local-reset@example.com")
    monkeypatch.setenv("EXPOSE_DEV_TOKENS", "true")
    get_settings.cache_clear()
    try:
        response = client.post("/api/auth/forgot-password", json={"email": "local-reset@example.com"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["delivery"] == "shown"
        token = body["reset_url"].split("token=", 1)[1]
        updated = client.post("/api/auth/reset-password", json={"token": token, "password": "replacement1"})
        assert updated.status_code == 200, updated.text
    finally:
        get_settings.cache_clear()


def test_missing_mail_does_not_expose_a_reset_token(client):
    response = client.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
    assert response.status_code == 200
    assert response.json()["delivery"] == "not_configured"
    assert "token" not in response.text
    assert PASSWORD not in response.text
