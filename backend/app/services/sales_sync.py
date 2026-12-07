"""Pull marketplace orders into this business. Prices stay the amounts the shop already charged.

Development connections do not call out. Alibaba.com is not a sales source.
"""

import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.integrations.base import require_external_id
from app.models.tables import Business, Customer, CustomerIdentity, Order, OrderItem
from app.services.common import audit, notify
from app.services.orders import request_hash

DARAZ_CURRENCY = {"pk": "PKR", "bd": "BDT", "lk": "LKR", "np": "NPR", "mm": "MMK"}
DARAZ_HOSTS = {
    "pk": "https://api.daraz.pk/rest",
    "bd": "https://api.daraz.com.bd/rest",
    "lk": "https://api.daraz.lk/rest",
    "np": "https://api.daraz.com.np/rest",
    "mm": "https://api.shop.com.mm/rest",
}
SALES_PLATFORMS = {"shopify", "daraz", "aliexpress", "tiktok", "temu"}
TEMU_HOSTS = {
    "us": "https://openapi-b-us.temu.com/openapi/router",
    "eu": "https://openapi-b-eu.temu.com/openapi/router",
    "global": "https://openapi-b-global.temu.com/openapi/router",
}
_NIL = uuid.UUID("00000000-0000-0000-0000-000000000000")


def sync_sales(db: Session, business: Business, connection, actor_id: uuid.UUID) -> dict:
    if connection.platform not in SALES_PLATFORMS:
        raise AppError("not_a_sales_source", "That connection does not publish orders.", 400)
    if connection.mode != "live":
        return {"imported": 0, "skipped": 0, "called": False}
    from app.services.channels import load_secret

    secret = load_secret(connection)
    fetched = fetch_orders(connection.platform, connection.external_account_id, secret)
    imported = 0
    skipped = 0
    for item in fetched:
        if _store(db, business, connection.platform, item):
            imported += 1
        else:
            skipped += 1
    if imported:
        notify(
            db,
            business.id,
            "new_order",
            f"{imported} {connection.platform} sales saved",
            "Marketplace totals were stored as reported. Local stock was not changed.",
        )
    audit(
        db,
        tenant_id=business.id,
        actor_user_id=actor_id,
        action="sales.synced",
        entity_type="channel",
        entity_id=str(connection.id),
        details={"platform": connection.platform, "imported": imported, "skipped": skipped},
    )
    return {"imported": imported, "skipped": skipped, "called": True}


def check_sales(platform: str, account_id: str, secret: dict) -> int:
    try:
        fetch_orders(platform, account_id, secret)
    except AppError as exc:
        if exc.status_code == 502:
            return 502
        return 400
    return 200


def fetch_orders(platform: str, account_id: str, secret: dict) -> list[dict]:
    token = str(secret.get("access_token") or "")
    if platform == "shopify":
        return _shopify(account_id, token)
    if platform == "daraz":
        return _daraz(account_id, token, str(secret.get("app_key") or ""), str(secret.get("app_secret") or ""))
    if platform == "aliexpress":
        return _aliexpress(token, str(secret.get("app_key") or ""), str(secret.get("app_secret") or ""))
    if platform == "tiktok":
        return _tiktok(account_id, token, str(secret.get("app_key") or ""), str(secret.get("app_secret") or ""))
    if platform == "temu":
        return _temu(account_id, token, str(secret.get("app_key") or ""), str(secret.get("app_secret") or ""))
    raise AppError("not_a_sales_source", "That connection does not publish orders.", 400)


def _shopify(shop: str, token: str) -> list[dict]:
    host = shop.strip().casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", host):
        raise AppError("invalid_account_id", "The Shopify account id must be a shop name ending in .myshopify.com.", 400)
    response = _get(
        f"https://{host}/admin/api/2024-10/orders.json",
        headers={"X-Shopify-Access-Token": token},
        params={"status": "any", "limit": 50},
    )
    body = _json(response)
    orders = []
    for row in body.get("orders") or []:
        lines = []
        for item in row.get("line_items") or []:
            lines.append(
                {
                    "name": str(item.get("name") or "Item")[:200],
                    "sku": str(item.get("sku") or "")[:80],
                    "quantity": int(item.get("quantity") or 1),
                    "unit": _minor(item.get("price") or "0"),
                }
            )
        shipping = ((row.get("total_shipping_price_set") or {}).get("shop_money") or {}).get("amount")
        address = row.get("shipping_address") or {}
        customer = row.get("customer") or {}
        orders.append(
            {
                "external_id": str(row.get("id") or ""),
                "buyer_id": str(customer.get("id") or row.get("id") or ""),
                "buyer_name": " ".join(part for part in (customer.get("first_name"), customer.get("last_name")) if part)[:160] or "Shopify customer",
                "phone": str(address.get("phone") or "")[:40],
                "address": ", ".join(part for part in (address.get("address1"), address.get("city"), address.get("country")) if part)[:500],
                "currency": str(row.get("currency") or "USD")[:3],
                "delivery_minor": _minor(shipping or "0"),
                "total_minor": _minor(row.get("total_price") or "0"),
                "paid": str(row.get("financial_status") or "") == "paid",
                "cancelled": row.get("cancelled_at") is not None,
                "lines": lines or [{"name": "Shopify order", "sku": "", "quantity": 1, "unit": _minor(row.get("total_price") or "0")}],
            }
        )
    return [item for item in orders if item["external_id"]]


def _daraz(country: str, token: str, app_key: str, app_secret: str) -> list[dict]:
    host = DARAZ_HOSTS.get(country.strip().casefold())
    if host is None:
        raise AppError("invalid_account_id", "Daraz account id must be pk, bd, lk, np, or mm.", 400)
    _require_app(app_key, app_secret)
    created_after = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    params = {
        "app_key": app_key,
        "access_token": token,
        "sign_method": "sha256",
        "timestamp": str(int(datetime.now(timezone.utc).timestamp() * 1000)),
        "created_after": created_after,
        "limit": "20",
    }
    params["sign"] = _daraz_sign("/orders/get", params, app_secret)
    response = _get(host + "/orders/get", params=params)
    body = _json(response)
    if str(body.get("code") or "0") not in {"0", "00"}:
        raise AppError("channel_send_failed", "Daraz rejected the order request.", 502)
    data = body.get("data") or {}
    rows = data.get("orders") or []
    orders = []
    for row in rows:
        price = _minor(row.get("price") or "0")
        orders.append(
            {
                "external_id": str(row.get("order_id") or row.get("order_number") or ""),
                "buyer_id": str(row.get("order_id") or ""),
                "buyer_name": " ".join(part for part in (row.get("customer_first_name"), row.get("customer_last_name")) if part)[:160] or "Daraz customer",
                "phone": "",
                "address": _daraz_address(row.get("address_shipping") or {}),
                "currency": DARAZ_CURRENCY.get(country.strip().casefold(), "USD"),
                "delivery_minor": _minor(row.get("shipping_fee") or "0"),
                "total_minor": price + _minor(row.get("shipping_fee") or "0"),
                "paid": "unpaid" not in " ".join(row.get("statuses") or []).casefold(),
                "cancelled": "cancel" in " ".join(row.get("statuses") or []).casefold(),
                "lines": [{"name": f"Daraz order {row.get('order_number') or row.get('order_id')}", "sku": "", "quantity": int(row.get("items_count") or 1), "unit": price}],
            }
        )
    return [item for item in orders if item["external_id"]]


def _aliexpress(token: str, app_key: str, app_secret: str) -> list[dict]:
    _require_app(app_key, app_secret)
    query = json.dumps({"current_page": 1, "page_size": 20}, separators=(",", ":"))
    params = {
        "method": "aliexpress.trade.seller.orderlist.get",
        "app_key": app_key,
        "session": token,
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "format": "json",
        "v": "2.0",
        "sign_method": "hmac",
        "param_aeop_order_query": query,
    }
    params["sign"] = _top_sign(params, app_secret)
    response = _post("https://eco.taobao.com/router/rest", data=params)
    body = _json(response)
    if body.get("error_response"):
        raise AppError("channel_send_failed", "AliExpress rejected the order request.", 502)
    result = body.get("aliexpress_trade_seller_orderlist_get_response", {}).get("result") or {}
    target = result.get("target_list") or {}
    rows = target.get("aeop_order_item_dto") or result.get("target_list") or []
    if isinstance(rows, dict):
        rows = [rows]
    orders = []
    for row in rows:
        amount = row.get("pay_amount") or {}
        if isinstance(amount, dict):
            total = _minor(amount.get("amount") or "0")
            currency = str(amount.get("currency_code") or "USD")[:3]
        else:
            total = _minor(amount or "0")
            currency = "USD"
        orders.append(
            {
                "external_id": str(row.get("order_id") or ""),
                "buyer_id": str(row.get("buyer_login_id") or row.get("order_id") or ""),
                "buyer_name": str(row.get("buyer_signer_fullname") or "AliExpress customer")[:160],
                "phone": "",
                "address": "AliExpress order",
                "currency": currency,
                "delivery_minor": 0,
                "total_minor": total,
                "paid": str(row.get("order_status") or "") not in {"PLACE_ORDER_SUCCESS", ""},
                "cancelled": "CANCEL" in str(row.get("order_status") or ""),
                "lines": [{"name": str(row.get("product_name") or "AliExpress order")[:200], "sku": "", "quantity": 1, "unit": total}],
            }
        )
    return [item for item in orders if item["external_id"]]


def _tiktok(shop_cipher: str, token: str, app_key: str, app_secret: str) -> list[dict]:
    _require_app(app_key, app_secret)
    require_external_id(shop_cipher)
    path = "/order/202309/orders/search"
    body = "{}"
    query = {
        "app_key": app_key,
        "timestamp": str(int(datetime.now(timezone.utc).timestamp())),
        "shop_cipher": shop_cipher,
        "page_size": "20",
    }
    query["sign"] = _tiktok_sign(path, query, body, app_secret)
    response = _post(
        "https://open-api.tiktokglobalshop.com" + path + "?" + urlencode(query),
        headers={"x-tts-access-token": token, "content-type": "application/json"},
        content=body,
    )
    payload = _json(response)
    if payload.get("code") not in {0, "0", None}:
        raise AppError("channel_send_failed", "TikTok Shop rejected the order request.", 502)
    orders = []
    for row in (payload.get("data") or {}).get("orders") or []:
        payment = row.get("payment") or {}
        lines = []
        for item in row.get("line_items") or []:
            lines.append(
                {
                    "name": str(item.get("product_name") or "TikTok item")[:200],
                    "sku": str(item.get("seller_sku") or "")[:80],
                    "quantity": 1,
                    "unit": _minor(item.get("sale_price") or "0"),
                }
            )
        address = row.get("recipient_address") or {}
        orders.append(
            {
                "external_id": str(row.get("id") or ""),
                "buyer_id": str(row.get("user_id") or row.get("id") or ""),
                "buyer_name": str(address.get("name") or "TikTok customer")[:160],
                "phone": str(address.get("phone_number") or "")[:40],
                "address": str(address.get("full_address") or address.get("address_line1") or "TikTok Shop order")[:500],
                "currency": str(payment.get("currency") or "USD")[:3],
                "delivery_minor": _minor(payment.get("shipping_fee") or "0"),
                "total_minor": _minor(payment.get("total_amount") or "0"),
                "paid": str(row.get("status") or "") not in {"UNPAID", ""},
                "cancelled": str(row.get("status") or "") == "CANCELLED",
                "lines": lines or [{"name": "TikTok Shop order", "sku": "", "quantity": 1, "unit": _minor(payment.get("total_amount") or "0")}],
            }
        )
    return [item for item in orders if item["external_id"]]


def _temu(region: str, token: str, app_key: str, app_secret: str) -> list[dict]:
    host = TEMU_HOSTS.get(region.strip().casefold())
    if host is None:
        raise AppError("invalid_account_id", "Temu account id must be us, eu, or global.", 400)
    _require_app(app_key, app_secret)
    now = int(datetime.now(timezone.utc).timestamp())
    listed = _temu_call(
        host,
        app_secret,
        {
            "type": "bg.order.list.get",
            "app_key": app_key,
            "access_token": token,
            "data_type": "JSON",
            "timestamp": str(now),
            "pageNumber": 1,
            "pageSize": 20,
            "updateAtStart": now - 30 * 24 * 60 * 60,
            "updateAtEnd": now,
        },
    )
    page = _temu_result(listed)
    orders = []
    for row in page.get("pageItems") or []:
        parent = row.get("parentOrderMap") or {}
        parent_sn = str(parent.get("parentOrderSn") or "")
        if not parent_sn:
            continue
        amount = _temu_call(
            host,
            app_secret,
            {
                "type": "bg.order.amount.query",
                "app_key": app_key,
                "access_token": token,
                "data_type": "JSON",
                "timestamp": str(int(datetime.now(timezone.utc).timestamp())),
                "parentOrderSn": parent_sn,
            },
        )
        money_row = (_temu_result(amount).get("parentOrderMap") or {})
        revenue = (money_row.get("estimatedRevenue") or {}).get("amount")
        if revenue is None:
            continue
        status = int(parent.get("parentOrderStatus") or 0)
        names = row.get("orderList") or []
        lines = []
        for item in names:
            lines.append(
                {
                    "name": str(item.get("goodsName") or "Temu item")[:200],
                    "sku": str(item.get("skuId") or item.get("orderSn") or "")[:80],
                    "quantity": int(item.get("quantity") or 1),
                    "unit": 0,
                }
            )
        if lines:
            lines[0]["unit"] = int(revenue)
            lines[0]["quantity"] = 1
        shipping = (money_row.get("shippingAmountTotal") or {}).get("amount") or 0
        orders.append(
            {
                "external_id": parent_sn,
                "buyer_id": parent_sn,
                "buyer_name": "Temu customer",
                "phone": "",
                "address": f"Temu {region.strip().casefold()} order",
                "currency": str((money_row.get("estimatedRevenue") or {}).get("currency") or "USD")[:3],
                "delivery_minor": int(shipping),
                "total_minor": int(revenue),
                "paid": status != 0,
                "cancelled": status == 3,
                "lines": lines or [{"name": f"Temu order {parent_sn}", "sku": "", "quantity": 1, "unit": int(revenue)}],
            }
        )
    return orders


def _temu_call(host: str, app_secret: str, body: dict) -> dict:
    signed = dict(body)
    signed["sign"] = _temu_sign(signed, app_secret)
    response = _post(host, json=signed)
    payload = _json(response)
    result = _temu_result(payload)
    if payload.get("success") is False or result.get("success") is False:
        raise AppError("channel_send_failed", "Temu rejected the order request.", 502)
    return payload


def _temu_result(payload: dict) -> dict:
    result = payload.get("result") or {}
    if not isinstance(result, dict):
        return {}
    nested = result.get("result")
    if isinstance(nested, dict):
        return nested
    return result


def _temu_sign(params: dict, secret: str) -> str:
    plain = "".join(f"{key}{_temu_text(params[key])}" for key in sorted(params) if key != "sign")
    return hashlib.md5(f"{secret}{plain}{secret}".encode("utf-8")).hexdigest().upper()


def _temu_text(value) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return str(value)


def _store(db: Session, business: Business, platform: str, item: dict) -> bool:
    key = f"{platform}:{item['external_id']}"[:80]
    existing = db.scalar(select(Order).where(Order.idempotency_key == key))
    if existing is not None:
        return False
    customer = _customer(db, business.id, platform, item)
    lines = []
    for line in item["lines"]:
        quantity = max(1, min(int(line["quantity"]), 100))
        unit = int(line["unit"])
        lines.append(
            {
                "product_id": str(uuid.uuid5(_NIL, f"{platform}:{line.get('sku') or line['name']}")),
                "variant_id": None,
                "product_name": line["name"],
                "variant_name": None,
                "quantity": quantity,
                "unit_price_minor": unit,
                "line_total_minor": unit * quantity,
            }
        )
    quote = {
        "lines": lines,
        "area": platform,
        "delivery_minor": int(item["delivery_minor"]),
        "total_minor": int(item["total_minor"]),
        "currency": item["currency"] or business.currency,
    }
    address = item["address"] or f"{platform} order"
    phone = item["phone"] or "not-provided"
    order = Order(
        tenant_id=business.id,
        customer_id=customer.id,
        conversation_id=None,
        channel=platform,
        idempotency_key=key,
        request_hash=request_hash(quote, address, phone),
        delivery_address=address,
        customer_phone=phone[:40],
        delivery_minor=quote["delivery_minor"],
        total_minor=quote["total_minor"],
        currency=quote["currency"][:3],
        payment_status="paid" if item["paid"] and not item["cancelled"] else "unpaid",
        order_status="cancelled" if item["cancelled"] else "confirmed",
        source="import",
    )
    db.add(order)
    db.flush()
    for line in lines:
        db.add(
            OrderItem(
                tenant_id=business.id,
                order_id=order.id,
                product_id=uuid.UUID(line["product_id"]),
                variant_id=None,
                product_name=line["product_name"],
                variant_name=None,
                quantity=line["quantity"],
                unit_price_minor=line["unit_price_minor"],
                line_total_minor=line["line_total_minor"],
            )
        )
    return True


def _customer(db: Session, tenant_id: uuid.UUID, platform: str, item: dict) -> Customer:
    external = (item["buyer_id"] or item["external_id"])[:160]
    identity = db.scalar(
        select(CustomerIdentity).where(
            CustomerIdentity.platform == platform,
            CustomerIdentity.external_id == external,
        )
    )
    if identity is not None:
        found = db.get(Customer, identity.customer_id)
        if found is not None:
            return found
    customer = Customer(tenant_id=tenant_id, display_name=item["buyer_name"] or "Customer", phone=None, notes=f"{platform} buyer")
    db.add(customer)
    db.flush()
    db.add(CustomerIdentity(tenant_id=tenant_id, customer_id=customer.id, platform=platform, external_id=external))
    return customer


def _daraz_sign(path: str, params: dict, secret: str) -> str:
    plain = path + "".join(key + params[key] for key in sorted(params) if key != "sign" and params[key] != "")
    return hmac.new(secret.encode("utf-8"), plain.encode("utf-8"), hashlib.sha256).hexdigest().upper()


def _top_sign(params: dict, secret: str) -> str:
    plain = "".join(key + params[key] for key in sorted(params) if key != "sign" and params[key] != "")
    return hmac.new(secret.encode("utf-8"), plain.encode("utf-8"), hashlib.md5).hexdigest().upper()


def _tiktok_sign(path: str, query: dict, body: str, secret: str) -> str:
    plain = path + "".join(key + query[key] for key in sorted(query) if key not in {"sign", "access_token"})
    wrapped = f"{secret}{plain}{body}{secret}"
    return hmac.new(secret.encode("utf-8"), wrapped.encode("utf-8"), hashlib.sha256).hexdigest()


def _minor(value) -> int:
    try:
        amount = Decimal(str(value).replace(",", ""))
    except Exception as exc:
        raise AppError("invalid_amount", "A marketplace amount could not be read.", 502) from exc
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _require_app(app_key: str, app_secret: str) -> None:
    if len(app_key) < 4 or len(app_secret) < 8:
        raise AppError("invalid_token", "This shop needs an app key and app secret as well as the access token.", 400)


def _daraz_address(address: dict) -> str:
    parts = [address.get("address1"), address.get("city"), address.get("country")]
    return ", ".join(str(part) for part in parts if part)[:500] or "Daraz order"


def _get(url: str, **kwargs) -> httpx.Response:
    try:
        response = httpx.get(url, timeout=20, **kwargs)
    except httpx.HTTPError as exc:
        raise AppError("channel_send_failed", "The shop could not be reached.", 502) from exc
    if response.status_code >= 400:
        raise AppError("channel_send_failed", f"The shop returned HTTP {response.status_code}.", 502)
    return response


def _post(url: str, **kwargs) -> httpx.Response:
    try:
        response = httpx.post(url, timeout=20, **kwargs)
    except httpx.HTTPError as exc:
        raise AppError("channel_send_failed", "The shop could not be reached.", 502) from exc
    if response.status_code >= 400:
        raise AppError("channel_send_failed", f"The shop returned HTTP {response.status_code}.", 502)
    return response


def _json(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except json.JSONDecodeError as exc:
        raise AppError("channel_send_failed", "The shop returned an unreadable response.", 502) from exc
    if not isinstance(body, dict):
        raise AppError("channel_send_failed", "The shop returned an unreadable response.", 502)
    return body
