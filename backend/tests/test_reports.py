"""Monthly overview and on-demand report windows."""

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.security import utcnow
from app.core.tenant import bind_context
from app.db import SessionLocal
from app.main import app
from app.models.tables import Order
from app.services.common import month_key, month_start
from tests.test_platform import add_shirt, business_headers, create_business, csrf, register, set_delivery


def test_dashboard_uses_current_month_and_reports_keep_past_months(client):
    register(client, "reports@example.com")
    business = create_business(client, "Report Shop")
    headers = business_headers(client, business["id"])
    set_delivery(client, headers)
    product = add_shirt(client, headers)
    customer = client.post(
        "/api/customers",
        headers=headers,
        json={"display_name": "Amina", "phone": "03001112233"},
    )
    assert customer.status_code == 200, customer.text
    current = client.post(
        "/api/orders",
        headers=headers,
        json={
            "customer_id": customer.json()["id"],
            "lines": [{"product_id": product["id"], "variant_id": product["variants"][0]["id"], "quantity": 1}],
            "delivery_area": "Karachi",
            "delivery_address": "House 2",
            "customer_phone": "03001112233",
            "idempotency_key": "report-current-1",
        },
    )
    assert current.status_code == 200, current.text
    paid = client.patch(
        f"/api/orders/{current.json()['id']}/payment",
        headers=headers,
        json={"payment_status": "paid", "evidence_note": "Cash counted"},
    )
    assert paid.status_code == 200, paid.text

    past = client.post(
        "/api/orders",
        headers=headers,
        json={
            "customer_id": customer.json()["id"],
            "lines": [{"product_id": product["id"], "variant_id": product["variants"][0]["id"], "quantity": 1}],
            "delivery_area": "Karachi",
            "delivery_address": "House 2",
            "customer_phone": "03001112233",
            "idempotency_key": "report-past-1",
        },
    )
    assert past.status_code == 200, past.text
    past_id = uuid.UUID(past.json()["id"])
    prior_month = month_start() - timedelta(days=1)
    prior_start = month_start(prior_month)
    db = SessionLocal()
    try:
        bind_context(db, None, uuid.UUID(business["id"]))
        order = db.get(Order, past_id)
        assert order is not None
        order.created_at = prior_start + timedelta(days=2)
        order.payment_status = "paid"
        db.commit()
    finally:
        db.close()

    dashboard = client.get("/api/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    body = dashboard.json()
    assert body["total_orders"] == 1
    assert body["verified_revenue_minor"] == 250000
    assert body["period_start"].startswith(month_key(month_start()))
    assert "period_label" in body

    months = client.get("/api/reports/months", headers=headers)
    assert months.status_code == 200, months.text
    month_ids = [item["month"] for item in months.json()["months"]]
    assert month_key(month_start()) in month_ids
    assert month_key(prior_start) in month_ids

    past_report = client.get(f"/api/reports?month={month_key(prior_start)}", headers=headers)
    assert past_report.status_code == 200, past_report.text
    past_body = past_report.json()
    assert past_body["summary"]["order_count"] == 1
    assert past_body["summary"]["paid_revenue_minor"] == 250000
    assert past_body["summary"]["customer_count"] == 1
    assert len(past_body["orders"]) == 1
    assert past_body["orders"][0]["id"] == str(past_id)
    assert past_body["customers"][0]["display_name"] == "Amina"

    current_report = client.get(f"/api/reports?month={month_key(month_start())}", headers=headers)
    assert current_report.status_code == 200, current_report.text
    current_body = current_report.json()
    assert current_body["summary"]["order_count"] == 1
    assert current_body["summary"]["paid_revenue_minor"] == 250000
    assert current_body["orders"][0]["id"] == current.json()["id"]

    bad = client.get("/api/reports?month=11-2026", headers=headers)
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_month"

    empty = client.get("/api/reports?month=2020-01", headers=headers)
    assert empty.status_code == 200, empty.text
    assert empty.json()["summary"]["order_count"] == 0
    assert empty.json()["orders"] == []
    assert empty.json()["customers"] == []


def test_reports_stay_inside_the_business(client):
    register(client, "report-a@example.com")
    business_a = create_business(client, "Report A")
    headers_a = business_headers(client, business_a["id"])
    set_delivery(client, headers_a)
    product = add_shirt(client, headers_a)
    customer = client.post(
        "/api/customers",
        headers=headers_a,
        json={"display_name": "Owner A customer", "phone": "03005556677"},
    )
    assert customer.status_code == 200, customer.text
    order = client.post(
        "/api/orders",
        headers=headers_a,
        json={
            "customer_id": customer.json()["id"],
            "lines": [{"product_id": product["id"], "variant_id": product["variants"][0]["id"], "quantity": 1}],
            "delivery_area": "Karachi",
            "delivery_address": "House A",
            "customer_phone": "03005556677",
            "idempotency_key": "report-tenant-a-1",
        },
    )
    assert order.status_code == 200, order.text
    own_months = client.get("/api/reports/months", headers=headers_a)
    assert own_months.status_code == 200, own_months.text
    assert any(item["month"] == month_key(month_start()) for item in own_months.json()["months"])
    own_report = client.get(f"/api/reports?month={month_key(month_start())}", headers=headers_a)
    assert own_report.status_code == 200, own_report.text
    assert own_report.json()["summary"]["order_count"] == 1
    assert own_report.json()["orders"][0]["id"] == order.json()["id"]
    client.post("/api/auth/logout", headers=csrf(client))

    with TestClient(app) as other:
        register(other, "report-b@example.com")
        business_b = create_business(other, "Report B")
        headers_b = business_headers(other, business_b["id"])
        months = other.get("/api/reports/months", headers=headers_b)
        assert months.status_code == 200, months.text
        month_ids = [item["month"] for item in months.json()["months"]]
        assert month_ids == [month_key(month_start())]
        report = other.get(f"/api/reports?month={month_key(month_start())}", headers=headers_b)
        assert report.status_code == 200, report.text
        body = report.json()
        assert body["summary"]["order_count"] == 0
        assert body["summary"]["paid_revenue_minor"] == 0
        assert body["orders"] == []
        assert body["customers"] == []


def test_dashboard_new_orders_use_rolling_24h_not_full_month(client):
    now = utcnow()
    older_at = now - timedelta(hours=30)
    if older_at < month_start():
        pytest.skip("Current UTC month is too young to place an order older than 24h inside it")

    register(client, "report-24h@example.com")
    business = create_business(client, "Report 24h Shop")
    headers = business_headers(client, business["id"])
    set_delivery(client, headers)
    product = add_shirt(client, headers)
    customer = client.post(
        "/api/customers",
        headers=headers,
        json={"display_name": "Older buyer", "phone": "03008889900"},
    )
    assert customer.status_code == 200, customer.text
    older = client.post(
        "/api/orders",
        headers=headers,
        json={
            "customer_id": customer.json()["id"],
            "lines": [{"product_id": product["id"], "variant_id": product["variants"][0]["id"], "quantity": 1}],
            "delivery_area": "Karachi",
            "delivery_address": "House 3",
            "customer_phone": "03008889900",
            "idempotency_key": "report-older-month-1",
        },
    )
    assert older.status_code == 200, older.text
    recent = client.post(
        "/api/orders",
        headers=headers,
        json={
            "customer_id": customer.json()["id"],
            "lines": [{"product_id": product["id"], "variant_id": product["variants"][0]["id"], "quantity": 1}],
            "delivery_area": "Karachi",
            "delivery_address": "House 3",
            "customer_phone": "03008889900",
            "idempotency_key": "report-recent-24h-1",
        },
    )
    assert recent.status_code == 200, recent.text

    older_id = uuid.UUID(older.json()["id"])
    db = SessionLocal()
    try:
        bind_context(db, None, uuid.UUID(business["id"]))
        order = db.get(Order, older_id)
        assert order is not None
        order.created_at = older_at
        db.commit()
    finally:
        db.close()

    dashboard = client.get("/api/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    body = dashboard.json()
    assert body["total_orders"] == 2
    assert body["new_orders"] == 1
