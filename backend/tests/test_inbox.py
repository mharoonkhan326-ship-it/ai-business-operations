"""Central inbox and marketplace rules. No live Daraz, Alibaba, AliExpress, or Shopify calls."""

import uuid

from sqlalchemy import func, select

from app.core.tenant import bind_context
from app.db import SessionLocal
from app.models.tables import Business, Conversation, Customer, Order, WebhookEvent
from app.services.assistant import reply_to_customer
from app.services.inbox import process_stored_event
from tests.test_platform import add_shirt, business_headers, create_business, register


def test_unsupported_inboxes_cannot_be_connected(client):
    register(client, "inbox-owner@example.com")
    business = create_business(client, "Inbox Shop")
    headers = business_headers(client, business["id"])
    catalog = {item["id"]: item for item in client.get("/api/integrations", headers=headers).json()["platforms"]}
    assert catalog["whatsapp"]["available"] is True
    assert catalog["instagram"]["available"] is True
    assert catalog["messenger"]["available"] is True
    assert catalog["telegram"]["available"] is True
    connected = client.post("/api/integrations/development", headers=headers, json={"platform": "messenger"})
    assert connected.status_code == 200, connected.text
    assert connected.json()["development"] is True
    assert connected.json()["live"] is False
    closed = client.post(
        "/api/webhooks/telegram/123456",
        json={"message": {"message_id": 1, "chat": {"id": 9}, "text": "hi"}},
    )
    assert closed.status_code == 503
    assert closed.json()["code"] == "webhook_not_configured"
    for platform in ("daraz", "aliexpress", "shopify", "tiktok", "temu"):
        assert catalog[platform]["available"] is True
        assert catalog[platform]["customer_inbox"] is False
        assert catalog[platform]["sales"] is True
    assert "spotify" not in catalog
    assert "alibaba" not in catalog
    denied = client.post("/api/integrations/development", headers=headers, json={"platform": "alibaba"})
    assert denied.status_code == 400
    assert denied.json()["code"] == "channel_unavailable"
    missing = client.post("/api/integrations/development", headers=headers, json={"platform": "spotify"})
    assert missing.status_code == 400
    assert missing.json()["code"] == "channel_unavailable"
    empty = client.get("/api/inbox?channel=daraz", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["conversations"] == []
    for shop in ("temu", "tiktok"):
        listed = client.get(f"/api/inbox?channel={shop}", headers=headers)
        assert listed.status_code == 200, listed.text
        names = [item["name"] for item in listed.json()["platforms"]]
        assert "Temu" in names
        assert "TikTok Shop" in names
        assert "Alibaba.com" not in names
    assert "does not call Daraz" in catalog["daraz"]["note"]


def test_marketplace_commitments_do_not_create_orders(client):
    register(client, "trade@example.com")
    business = create_business(client, "Trade Shop")
    headers = business_headers(client, business["id"])
    add_shirt(client, headers)
    db = SessionLocal()
    try:
        bind_context(db, None, uuid.UUID(business["id"]))
        shop = db.get(Business, uuid.UUID(business["id"]))
        buyer = Customer(tenant_id=shop.id, display_name="Buyer", phone=None)
        db.add(buyer)
        db.flush()
        enquiry = Conversation(tenant_id=shop.id, customer_id=buyer.id, channel="aliexpress", status="open", context={})
        db.add(enquiry)
        db.flush()
        held = reply_to_customer(
            db,
            business=shop,
            conversation=enquiry,
            customer=buyer,
            text="Can you accept an MOQ of 50 at a custom price and new payment terms?",
        )
        assert held.handover is True
        assert "cannot agree" in held.text.lower()
        assert enquiry.status == "handed_over"
        listing = Conversation(tenant_id=shop.id, customer_id=buyer.id, channel="daraz", status="open", context={})
        db.add(listing)
        db.flush()
        answer = reply_to_customer(
            db,
            business=shop,
            conversation=listing,
            customer=buyer,
            text="Do you have the black shirt?",
        )
        assert answer.handover is False
        assert "2,300.00" in answer.text
        assert "will not create an order" in answer.text.lower()
        assert db.scalar(select(func.count()).select_from(Order)) == 0
    finally:
        db.close()


def test_inbox_stays_inside_the_business(client):
    register(client, "shared@example.com")
    first = create_business(client, "First Shop")
    second = create_business(client, "Second Shop")
    sent = client.post(
        "/api/ai/simulate",
        headers=business_headers(client, first["id"]),
        json={"message": "Hello"},
    )
    assert sent.status_code == 200, sent.text
    own = client.get("/api/inbox", headers=business_headers(client, first["id"]))
    assert own.status_code == 200
    assert len(own.json()["conversations"]) == 1
    assert own.json()["conversations"][0]["channel"] == "dashboard"
    other = client.get("/api/inbox", headers=business_headers(client, second["id"]))
    assert other.json()["conversations"] == []


def test_shopify_sales_sync_stores_the_reported_total_once(client, monkeypatch):
    register(client, "sales@example.com")
    business = create_business(client, "Sales Shop")
    headers = business_headers(client, business["id"])
    shirt = add_shirt(client, headers)
    development = client.post("/api/integrations/development", headers=headers, json={"platform": "shopify"})
    assert development.status_code == 200, development.text
    quiet = client.post(f"/api/integrations/{development.json()['id']}/sync-sales", headers=headers)
    assert quiet.status_code == 200, quiet.text
    assert quiet.json()["called"] is False
    assert quiet.json()["imported"] == 0
    client.post(f"/api/integrations/{development.json()['id']}/disconnect", headers=headers)
    saved = client.post(
        "/api/integrations/live",
        headers=headers,
        json={
            "platform": "shopify",
            "external_account_id": "haroon-shop.myshopify.com",
            "access_token": "shpat_test_token_value_123456",
            "display_name": "Haroon Shopify",
        },
    )
    assert saved.status_code == 200, saved.text

    class Response:
        status_code = 200

        def json(self):
            return {
                "orders": [
                    {
                        "id": 9001,
                        "total_price": "25.00",
                        "currency": "PKR",
                        "financial_status": "paid",
                        "total_shipping_price_set": {"shop_money": {"amount": "2.00"}},
                        "shipping_address": {"address1": "1 Street", "city": "Karachi", "phone": "+923001112233"},
                        "customer": {"id": 7, "first_name": "Ayesha", "last_name": "Khan"},
                        "line_items": [{"name": "Blue Mug", "sku": "MUG", "quantity": 1, "price": "23.00"}],
                    }
                ]
            }

    monkeypatch.setattr("app.services.sales_sync.httpx.get", lambda *args, **kwargs: Response())
    first = client.post(f"/api/integrations/{saved.json()['id']}/sync-sales", headers=headers)
    second = client.post(f"/api/integrations/{saved.json()['id']}/sync-sales", headers=headers)
    assert first.status_code == 200, first.text
    assert first.json() == {"imported": 1, "skipped": 0, "called": True}
    assert second.json()["imported"] == 0
    assert second.json()["skipped"] == 1
    orders = client.get("/api/orders", headers=headers).json()
    assert orders[0]["total_minor"] == 2500
    assert orders[0]["channel"] == "shopify"
    products = client.get("/api/products", headers=headers).json()
    matched = next(row for row in products if row["id"] == shirt["id"])
    assert matched["stock_quantity"] == 0
    assert matched["variants"][0]["stock_quantity"] == 5


def test_temu_sales_sync_keeps_cent_amounts_and_catalog_replies(client, monkeypatch):
    register(client, "temu@example.com")
    business = create_business(client, "Temu Shop")
    headers = business_headers(client, business["id"])
    add_shirt(client, headers)
    saved = client.post(
        "/api/integrations/live",
        headers=headers,
        json={
            "platform": "temu",
            "external_account_id": "eu",
            "access_token": "temu_access_token_value_123456",
            "app_key": "temu-app",
            "app_secret": "temu-secret-value",
            "display_name": "Temu EU",
        },
    )
    assert saved.status_code == 200, saved.text

    def post(url, **kwargs):
        body = kwargs["json"]
        assert url == "https://openapi-b-eu.temu.com/openapi/router"
        assert body["sign"]
        if body["type"] == "bg.order.list.get":
            payload = {
                "result": {
                    "pageItems": [
                        {
                            "parentOrderMap": {"parentOrderSn": "PO-100", "parentOrderStatus": 2},
                            "orderList": [{"goodsName": "Blue Mug", "skuId": "SKU1", "quantity": 1, "orderSn": "076-1"}],
                        }
                    ]
                },
                "success": True,
                "errorCode": 1000000,
            }
        else:
            payload = {
                "result": {
                    "parentOrderMap": {
                        "parentOrderSn": "PO-100",
                        "estimatedRevenue": {"amount": 409, "currency": "EUR"},
                        "shippingAmountTotal": {"amount": 100, "currency": "EUR"},
                    }
                },
                "success": True,
                "errorCode": 1000000,
            }

        class Response:
            status_code = 200

            def json(self):
                return payload

        return Response()

    monkeypatch.setattr("app.services.sales_sync.httpx.post", post)
    synced = client.post(f"/api/integrations/{saved.json()['id']}/sync-sales", headers=headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["imported"] == 1
    orders = client.get("/api/orders", headers=headers).json()
    assert orders[0]["channel"] == "temu"
    assert orders[0]["total_minor"] == 409
    assert orders[0]["currency"] == "EUR"
    db = SessionLocal()
    try:
        bind_context(db, None, uuid.UUID(business["id"]))
        shop = db.get(Business, uuid.UUID(business["id"]))
        buyer = Customer(tenant_id=shop.id, display_name="Temu buyer", phone=None)
        db.add(buyer)
        db.flush()
        chat = Conversation(tenant_id=shop.id, customer_id=buyer.id, channel="temu", status="open", context={})
        db.add(chat)
        db.flush()
        answer = reply_to_customer(db, business=shop, conversation=chat, customer=buyer, text="Do you have the black shirt?")
        assert "2,300.00" in answer.text
        assert "temu" in answer.text.casefold()
        held = reply_to_customer(
            db,
            business=shop,
            conversation=chat,
            customer=buyer,
            text="Can you accept a custom price?",
        )
        assert held.handover is True
    finally:
        db.close()


def test_unknown_platform_event_is_not_processed_as_live(client):
    db = SessionLocal()
    try:
        event = WebhookEvent(platform="daraz", dedupe_key="daraz-test-event", status="pending", payload={"text": "hello"})
        db.add(event)
        db.commit()
        process_stored_event(db, event.id)
        assert event.status == "failed"
        assert event.error == "unknown_platform"
    finally:
        db.close()
