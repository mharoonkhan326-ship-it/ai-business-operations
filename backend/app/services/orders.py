"""Order quotes and saved orders.

The model is not allowed to choose prices. Every total is calculated here
from catalog rows and the business delivery rules.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import utcnow
from app.models.tables import Business, Order, OrderDraft, OrderItem, Product, ProductVariant
from app.services.common import audit, money, notify

ORDER_STATUSES = {
    "pending",
    "awaiting_confirmation",
    "confirmed",
    "processing",
    "dispatched",
    "delivered",
    "cancelled",
}
PAYMENT_STATUSES = {"unpaid", "pending", "paid", "failed", "refunded"}


@dataclass
class PricedLine:
    product_id: uuid.UUID
    variant_id: uuid.UUID | None
    product_name: str
    variant_name: str | None
    quantity: int
    unit_price_minor: int
    line_total_minor: int


def quote_order(db: Session, business: Business, lines: list[dict], area: str) -> dict:
    if not lines:
        raise AppError("empty_order", "Add at least one product.", 400)
    if len(lines) > 30:
        raise AppError("too_many_lines", "An order can contain at most 30 lines.", 400)
    priced: list[PricedLine] = []
    for raw in lines:
        quantity = int(raw["quantity"])
        if quantity < 1 or quantity > 100:
            raise AppError("invalid_quantity", "Quantity must be between 1 and 100.", 400)
        product = db.get(Product, _uuid(raw["product_id"], "product_not_found"))
        if product is None:
            raise AppError("product_not_found", "That product is not in this business catalog.", 404)
        variants = list(db.scalars(select(ProductVariant).where(ProductVariant.product_id == product.id)))
        variant = None
        variant_raw = raw.get("variant_id")
        if variants and not variant_raw:
            raise AppError("variant_required", f"Choose a variant for {product.name}.", 400)
        if variant_raw:
            variant = db.get(ProductVariant, _uuid(variant_raw, "variant_not_found"))
            if variant is None or variant.product_id != product.id:
                raise AppError("variant_not_found", "That variant is not in this business catalog.", 404)
        if not product.is_available or (variant is not None and not variant.is_available):
            raise AppError("unavailable", f"{product.name} is not available.", 409)
        stock = variant.stock_quantity if variant is not None else product.stock_quantity
        label = product.name if variant is None else f"{product.name} ({variant.name})"
        if quantity > stock:
            raise AppError("insufficient_stock", f"Only {stock} in stock for {label}.", 409)
        unit = product.price_minor if variant is None or variant.price_minor is None else variant.price_minor
        priced.append(
            PricedLine(
                product_id=product.id,
                variant_id=variant.id if variant else None,
                product_name=product.name,
                variant_name=variant.name if variant else None,
                quantity=quantity,
                unit_price_minor=unit,
                line_total_minor=unit * quantity,
            )
        )
    delivery = delivery_charge(business, area)
    item_total = sum(line.line_total_minor for line in priced)
    return {
        "lines": priced,
        "delivery_minor": delivery,
        "total_minor": item_total + delivery,
        "currency": business.currency,
        "area": area.strip(),
    }


def delivery_charge(business: Business, area: str) -> int:
    wanted = area.strip().casefold()
    if not wanted:
        raise AppError("delivery_area_required", "A delivery area is required.", 400)
    for rule in business.delivery_rules or []:
        if str(rule.get("area", "")).strip().casefold() == wanted:
            charge = rule.get("charge_minor")
            if isinstance(charge, bool) or not isinstance(charge, int) or charge < 0:
                raise AppError("delivery_rule_invalid", "A delivery rule has an invalid charge.", 400)
            return charge
    known = ", ".join(str(rule.get("area", "")) for rule in (business.delivery_rules or [])) or "none configured"
    raise AppError(
        "delivery_area_not_configured",
        f"No delivery charge is configured for that area. Configured areas: {known}.",
        400,
    )


def save_draft(
    db: Session,
    *,
    business: Business,
    customer_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    channel: str,
    lines: list[dict],
    area: str,
    address: str,
    phone: str,
) -> OrderDraft:
    quote = quote_order(db, business, lines, area)
    if conversation_id is not None:
        open_drafts = db.scalars(
            select(OrderDraft).where(OrderDraft.conversation_id == conversation_id, OrderDraft.status == "open")
        )
        for previous in open_drafts:
            previous.status = "cancelled"
    draft = OrderDraft(
        tenant_id=business.id,
        customer_id=customer_id,
        conversation_id=conversation_id,
        channel=channel,
        lines=[line_payload(line) for line in quote["lines"]],
        delivery_area=quote["area"],
        delivery_address=address.strip(),
        customer_phone=phone.strip(),
        delivery_minor=quote["delivery_minor"],
        total_minor=quote["total_minor"],
        currency=quote["currency"],
        status="open",
    )
    db.add(draft)
    db.flush()
    return draft


def confirm_draft(db: Session, *, business: Business, draft_id: uuid.UUID, actor_user_id: uuid.UUID | None, source: str) -> Order:
    draft = db.scalar(select(OrderDraft).where(OrderDraft.id == draft_id).with_for_update())
    if draft is None:
        raise AppError("draft_not_found", "That order summary was not found.", 404)
    if draft.status == "confirmed" and draft.order_id is not None:
        existing = db.get(Order, draft.order_id)
        if existing is None:
            raise AppError("order_missing", "The confirmed order could not be loaded.", 500)
        return existing
    if draft.status != "open":
        raise AppError("draft_closed", "This order summary is no longer open.", 409)
    quote = quote_order(db, business, draft.lines, draft.delivery_area)
    if quote["total_minor"] != draft.total_minor or quote["delivery_minor"] != draft.delivery_minor:
        draft.lines = [line_payload(line) for line in quote["lines"]]
        draft.total_minor = quote["total_minor"]
        draft.delivery_minor = quote["delivery_minor"]
        draft.currency = quote["currency"]
        raise AppError(
            "price_changed",
            f"The total changed to {money(quote['total_minor'], quote['currency'])}. Please confirm the new total.",
            409,
        )
    order = insert_order(
        db,
        business=business,
        customer_id=draft.customer_id,
        conversation_id=draft.conversation_id,
        channel=draft.channel,
        idempotency_key=str(draft.id),
        quote=quote,
        address=draft.delivery_address,
        phone=draft.customer_phone,
        source=source,
        order_status="confirmed",
        actor_user_id=actor_user_id,
    )
    draft.status = "confirmed"
    draft.order_id = order.id
    return order


def insert_order(
    db: Session,
    *,
    business: Business,
    customer_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    channel: str,
    idempotency_key: str,
    quote: dict,
    address: str,
    phone: str,
    source: str,
    order_status: str,
    actor_user_id: uuid.UUID | None,
) -> Order:
    if order_status not in ORDER_STATUSES:
        raise AppError("invalid_status", "That order status is not valid.", 400)
    digest = request_hash(quote, address, phone)
    existing = db.scalar(select(Order).where(Order.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.request_hash != digest:
            raise AppError("idempotency_conflict", "This idempotency key was already used for a different order.", 409)
        return existing
    order = Order(
        tenant_id=business.id,
        customer_id=customer_id,
        conversation_id=conversation_id,
        channel=channel,
        idempotency_key=idempotency_key,
        request_hash=digest,
        delivery_address=address.strip(),
        customer_phone=phone.strip(),
        delivery_minor=quote["delivery_minor"],
        total_minor=quote["total_minor"],
        currency=quote["currency"],
        payment_status="unpaid",
        order_status=order_status,
        source=source,
    )
    try:
        with db.begin_nested():
            _decrement_stock(db, quote["lines"])
            db.add(order)
            db.flush()
    except IntegrityError as exc:
        raced = db.scalar(select(Order).where(Order.idempotency_key == idempotency_key))
        if raced is None:
            raise AppError("order_conflict", "The order could not be saved.", 409) from exc
        if raced.request_hash != digest:
            raise AppError("idempotency_conflict", "This idempotency key was already used for a different order.", 409)
        return raced
    for line in quote["lines"]:
        db.add(
            OrderItem(
                tenant_id=business.id,
                order_id=order.id,
                product_id=line.product_id,
                variant_id=line.variant_id,
                product_name=line.product_name,
                variant_name=line.variant_name,
                quantity=line.quantity,
                unit_price_minor=line.unit_price_minor,
                line_total_minor=line.line_total_minor,
            )
        )
    notify(
        db,
        business.id,
        "new_order",
        "New order confirmed",
        f"Order {order.id} for {money(order.total_minor, order.currency)} was saved. Payment status is unpaid.",
    )
    audit(
        db,
        tenant_id=business.id,
        actor_user_id=actor_user_id,
        action="order.created",
        entity_type="order",
        entity_id=str(order.id),
        details={"total_minor": order.total_minor, "payment_status": "unpaid", "source": source},
    )
    return order


def set_order_status(db: Session, order: Order, actor_id: uuid.UUID, new_status: str) -> Order:
    if new_status not in ORDER_STATUSES:
        raise AppError("invalid_status", "That order status is not valid.", 400)
    if order.order_status == "cancelled":
        raise AppError("invalid_transition", "A cancelled order cannot be reopened.", 409)
    if new_status == "cancelled" and order.order_status != "cancelled":
        _restock(db, order)
    previous = order.order_status
    order.order_status = new_status
    order.updated_at = utcnow()
    audit(
        db,
        tenant_id=order.tenant_id,
        actor_user_id=actor_id,
        action="order.status_changed",
        entity_type="order",
        entity_id=str(order.id),
        details={"from": previous, "to": new_status},
    )
    return order


def set_payment_status(db: Session, order: Order, actor_id: uuid.UUID, role: str, new_status: str, evidence_note: str) -> Order:
    if role not in {"owner", "admin"}:
        raise AppError("forbidden", "Only an owner or admin can change payment status.", 403)
    if new_status not in PAYMENT_STATUSES:
        raise AppError("invalid_status", "That payment status is not valid.", 400)
    note = evidence_note.strip()
    if new_status in {"paid", "refunded"} and len(note) < 10:
        raise AppError("evidence_required", "Record how the payment was verified. Do not store card numbers.", 400)
    if _looks_like_card_number(note):
        raise AppError("do_not_store_card", "Do not put card numbers in the note.", 400)
    previous = order.payment_status
    order.payment_status = new_status
    order.updated_at = utcnow()
    if new_status == "paid":
        notify(db, order.tenant_id, "payment_verified", "Payment verified", f"Order {order.id} was marked paid after a manual check.")
    audit(
        db,
        tenant_id=order.tenant_id,
        actor_user_id=actor_id,
        action="order.payment_changed",
        entity_type="order",
        entity_id=str(order.id),
        details={"from": previous, "to": new_status, "evidence_note": note[:500]},
    )
    return order


def line_payload(line: PricedLine) -> dict:
    return {
        "product_id": str(line.product_id),
        "variant_id": str(line.variant_id) if line.variant_id else None,
        "product_name": line.product_name,
        "variant_name": line.variant_name,
        "quantity": line.quantity,
        "unit_price_minor": line.unit_price_minor,
        "line_total_minor": line.line_total_minor,
    }


def request_hash(quote: dict, address: str, phone: str) -> str:
    lines = []
    for line in quote["lines"]:
        if isinstance(line, PricedLine):
            lines.append(line_payload(line))
        else:
            lines.append(line)
    payload = {
        "lines": lines,
        "area": quote["area"],
        "delivery_minor": quote["delivery_minor"],
        "total_minor": quote["total_minor"],
        "address": address.strip(),
        "phone": phone.strip(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def delivery_areas(business: Business) -> list[str]:
    return [str(rule.get("area")) for rule in (business.delivery_rules or []) if rule.get("area")]


def _decrement_stock(db: Session, lines: list[PricedLine]) -> None:
    locked = []
    ordered = sorted(lines, key=lambda line: (str(line.product_id), str(line.variant_id or "")))
    for line in ordered:
        if line.variant_id is not None:
            row = db.scalar(select(ProductVariant).where(ProductVariant.id == line.variant_id).with_for_update())
        else:
            row = db.scalar(select(Product).where(Product.id == line.product_id).with_for_update())
        if row is None or row.stock_quantity < line.quantity:
            stock = 0 if row is None else row.stock_quantity
            raise AppError("insufficient_stock", f"Only {stock} in stock for {line.product_name}.", 409)
        locked.append((row, line.quantity))
    for row, quantity in locked:
        row.stock_quantity -= quantity


def _restock(db: Session, order: Order) -> None:
    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id))
    for item in items:
        if item.variant_id is not None:
            row = db.scalar(select(ProductVariant).where(ProductVariant.id == item.variant_id).with_for_update())
        else:
            row = db.scalar(select(Product).where(Product.id == item.product_id).with_for_update())
        if row is not None:
            row.stock_quantity += item.quantity


def _uuid(value, code: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise AppError(code, "The id is not valid.", 400) from exc


def _looks_like_card_number(note: str) -> bool:
    digits = "".join(character for character in note if character.isdigit())
    return 13 <= len(digits) <= 19
