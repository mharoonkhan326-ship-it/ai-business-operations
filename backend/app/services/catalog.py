"""Business settings, catalog, customers, and dashboard counts."""

import uuid
from datetime import timedelta
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import utcnow
from app.models.tables import (
    Business,
    ChannelConnection,
    Conversation,
    Customer,
    CustomerIdentity,
    Message,
    Notification,
    Order,
    OrderItem,
    Product,
    ProductImage,
    ProductVariant,
)
from app.services.common import audit, month_end_exclusive, month_label, month_start

ALLOWED_PAYMENT_METHODS = {"cash", "bank_transfer", "card_on_delivery", "easypaisa", "jazzcash"}


def clean_delivery_rules(rules: list[dict]) -> list[dict]:
    if len(rules) > 50:
        raise AppError("invalid_delivery_rule", "You can store at most 50 delivery areas.", 400)
    cleaned = []
    seen: set[str] = set()
    for rule in rules:
        area = str(rule.get("area", "")).strip()
        charge = rule.get("charge_minor")
        if not area or len(area) > 80:
            raise AppError("invalid_delivery_rule", "Each delivery area needs a name under 80 characters.", 400)
        if isinstance(charge, bool) or not isinstance(charge, int) or charge < 0 or charge > 10_000_000_00:
            raise AppError(
                "invalid_delivery_rule",
                "Delivery charge must be a whole number of minor currency units, such as paisa.",
                400,
            )
        key = area.casefold()
        if key in seen:
            raise AppError("invalid_delivery_rule", "Delivery areas must be unique.", 400)
        seen.add(key)
        cleaned.append({"area": area, "charge_minor": charge})
    return cleaned


def clean_payment_methods(methods: list[str]) -> list[str]:
    cleaned = []
    for method in methods:
        if method not in ALLOWED_PAYMENT_METHODS:
            raise AppError("invalid_payment_method", "Use a supported payment method name.", 400)
        if method not in cleaned:
            cleaned.append(method)
    return cleaned


def update_business(db: Session, business: Business, actor_id: uuid.UUID, changes: dict) -> Business:
    text_fields = {
        "name": 160,
        "description": 4000,
        "category": 80,
        "contact_email": 255,
        "contact_phone": 40,
        "address": 1000,
        "operating_hours": 1000,
        "return_policy": 4000,
        "exchange_policy": 4000,
        "cancellation_policy": 4000,
        "ai_instructions": 4000,
    }
    for field, limit in text_fields.items():
        if field in changes and changes[field] is not None:
            value = str(changes[field]).strip()
            if len(value) > limit:
                raise AppError("value_too_long", f"{field} is too long.", 400)
            if field == "name" and len(value) < 2:
                raise AppError("invalid_name", "Business name must be at least 2 characters.", 400)
            setattr(business, field, value)
    if "delivery_rules" in changes and changes["delivery_rules"] is not None:
        business.delivery_rules = clean_delivery_rules(changes["delivery_rules"])
    if "payment_methods" in changes and changes["payment_methods"] is not None:
        business.payment_methods = clean_payment_methods(changes["payment_methods"])
    if "ai_enabled" in changes and changes["ai_enabled"] is not None:
        business.ai_enabled = bool(changes["ai_enabled"])
    if "human_handover_enabled" in changes and changes["human_handover_enabled"] is not None:
        business.human_handover_enabled = bool(changes["human_handover_enabled"])
    if "language_settings" in changes and changes["language_settings"] is not None:
        from app.services.language import clean_language_settings

        business.language_settings = clean_language_settings(changes["language_settings"], business.language_settings)
    if "currency" in changes and changes["currency"] is not None:
        currency = str(changes["currency"]).strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise AppError("invalid_currency", "Currency must be a 3-letter code such as PKR.", 400)
        business.currency = currency
    business.updated_at = utcnow()
    audit(
        db,
        tenant_id=business.id,
        actor_user_id=actor_id,
        action="business.updated",
        entity_type="business",
        entity_id=str(business.id),
    )
    return business


def _clean_image(url: str, alt_text: str) -> tuple[str, str]:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.netloc or len(url) > 500:
        raise AppError("invalid_image", "Product images must be https links.", 400)
    return url.strip(), alt_text.strip()[:200]


def create_product(db: Session, tenant_id: uuid.UUID, actor_id: uuid.UUID, data: dict) -> Product:
    product = Product(
        tenant_id=tenant_id,
        name=data["name"].strip(),
        description=data.get("description", ""),
        sku=data["sku"].strip(),
        category=data.get("category", ""),
        price_minor=data["price_minor"],
        stock_quantity=data.get("stock_quantity", 0),
        is_available=data.get("is_available", True),
    )
    db.add(product)
    try:
        db.flush()
    except IntegrityError as exc:
        raise AppError("duplicate_sku", "That SKU is already used in this business.", 409) from exc
    _replace_children(db, product, data.get("variants") or [], data.get("images") or [])
    audit(db, tenant_id=tenant_id, actor_user_id=actor_id, action="product.created", entity_type="product", entity_id=str(product.id))
    return product


def update_product(db: Session, product: Product, actor_id: uuid.UUID, data: dict) -> Product:
    for field in ("name", "description", "sku", "category"):
        if field in data and data[field] is not None:
            setattr(product, field, str(data[field]).strip())
    for field in ("price_minor", "stock_quantity", "is_available"):
        if field in data and data[field] is not None:
            setattr(product, field, data[field])
    if product.price_minor < 0 or product.stock_quantity < 0:
        raise AppError("invalid_product", "Price and stock cannot be negative.", 400)
    product.updated_at = utcnow()
    try:
        db.flush()
    except IntegrityError as exc:
        raise AppError("duplicate_sku", "That SKU is already used in this business.", 409) from exc
    if "variants" in data and data["variants"] is not None:
        db.query(ProductVariant).filter(ProductVariant.product_id == product.id).delete()
        _add_variants(db, product, data["variants"])
    if "images" in data and data["images"] is not None:
        db.query(ProductImage).filter(ProductImage.product_id == product.id).delete()
        _add_images(db, product, data["images"])
    audit(
        db,
        tenant_id=product.tenant_id,
        actor_user_id=actor_id,
        action="product.updated",
        entity_type="product",
        entity_id=str(product.id),
    )
    return product


def delete_product(db: Session, product: Product, actor_id: uuid.UUID) -> None:
    audit(
        db,
        tenant_id=product.tenant_id,
        actor_user_id=actor_id,
        action="product.deleted",
        entity_type="product",
        entity_id=str(product.id),
        details={"name": product.name},
    )
    db.delete(product)


def list_products(db: Session) -> list[Product]:
    return list(db.scalars(select(Product).order_by(Product.name)))


def product_tree(db: Session, product: Product) -> dict:
    variants = list(db.scalars(select(ProductVariant).where(ProductVariant.product_id == product.id).order_by(ProductVariant.name)))
    images = list(db.scalars(select(ProductImage).where(ProductImage.product_id == product.id).order_by(ProductImage.sort_order)))
    return {
        "id": product.id,
        "name": product.name,
        "description": product.description,
        "sku": product.sku,
        "category": product.category,
        "price_minor": product.price_minor,
        "stock_quantity": product.stock_quantity,
        "is_available": product.is_available,
        "catalog_status": product.catalog_status,
        "created_at": product.created_at,
        "updated_at": product.updated_at,
        "variants": [
            {
                "id": variant.id,
                "name": variant.name,
                "sku": variant.sku,
                "price_minor": variant.price_minor,
                "stock_quantity": variant.stock_quantity,
                "is_available": variant.is_available,
            }
            for variant in variants
        ],
        "images": [{"id": image.id, "url": image.url, "alt_text": image.alt_text} for image in images],
    }


def create_customer(db: Session, tenant_id: uuid.UUID, name: str, phone: str | None) -> Customer:
    customer = Customer(tenant_id=tenant_id, display_name=name.strip() or "Customer", phone=(phone or "").strip() or None)
    db.add(customer)
    try:
        db.flush()
    except IntegrityError as exc:
        raise AppError("duplicate_phone", "A customer with that phone number already exists.", 409) from exc
    return customer


def customer_detail(db: Session, customer: Customer) -> dict:
    orders = list(db.scalars(select(Order).where(Order.customer_id == customer.id).order_by(Order.created_at.desc()).limit(20)))
    conversations = list(
        db.scalars(select(Conversation).where(Conversation.customer_id == customer.id).order_by(Conversation.updated_at.desc()).limit(20))
    )
    return {
        "id": customer.id,
        "display_name": customer.display_name,
        "phone": customer.phone,
        "notes": customer.notes,
        "created_at": customer.created_at,
        "orders": [
            {
                "id": order.id,
                "order_status": order.order_status,
                "payment_status": order.payment_status,
                "total_minor": order.total_minor,
                "currency": order.currency,
                "channel": order.channel,
                "created_at": order.created_at,
            }
            for order in orders
        ],
        "conversations": [
            {"id": item.id, "channel": item.channel, "status": item.status, "updated_at": item.updated_at}
            for item in conversations
        ],
    }


def dashboard(db: Session, tenant_id: uuid.UUID) -> dict:
    day_ago = utcnow() - timedelta(hours=24)
    period_start = month_start()
    period_end = month_end_exclusive(period_start)
    in_month = (Order.created_at >= period_start) & (Order.created_at < period_end)
    total_orders = db.scalar(select(func.count()).select_from(Order).where(in_month)) or 0
    new_orders = db.scalar(select(func.count()).select_from(Order).where(Order.created_at >= day_ago)) or 0
    pending_orders = db.scalar(
        select(func.count())
        .select_from(Order)
        .where(in_month, Order.order_status.in_(("pending", "awaiting_confirmation")))
    ) or 0
    completed_orders = db.scalar(
        select(func.count()).select_from(Order).where(in_month, Order.order_status == "delivered")
    ) or 0
    verified_revenue = db.scalar(
        select(func.coalesce(func.sum(Order.total_minor), 0)).where(in_month, Order.payment_status == "paid")
    ) or 0
    enquiries = _count(db, Conversation)
    connected = db.scalar(
        select(func.count()).select_from(ChannelConnection).where(ChannelConnection.status != "disconnected")
    ) or 0
    ai_replies = db.scalar(
        select(func.count()).select_from(Message).where(Message.direction == "outbound", Message.created_at >= day_ago)
    ) or 0
    unread = db.scalar(select(func.count()).select_from(Notification).where(Notification.read_at.is_(None))) or 0
    currency = db.scalar(select(Business.currency).where(Business.id == tenant_id)) or "PKR"
    return {
        "total_orders": int(total_orders),
        "new_orders": int(new_orders),
        "pending_orders": int(pending_orders),
        "completed_orders": int(completed_orders),
        "verified_revenue_minor": int(verified_revenue),
        "currency": currency,
        "customer_enquiries": int(enquiries),
        "connected_platforms": int(connected),
        "ai_replies_24h": int(ai_replies),
        "unread_notifications": int(unread),
        "period_start": period_start,
        "period_end": period_end,
        "period_label": month_label(period_start),
    }


def _count(db: Session, model) -> int:
    return int(db.scalar(select(func.count()).select_from(model)) or 0)


def _replace_children(db: Session, product: Product, variants: list[dict], images: list[dict]) -> None:
    _add_variants(db, product, variants)
    _add_images(db, product, images)


def _add_variants(db: Session, product: Product, variants: list[dict]) -> None:
    for variant in variants:
        db.add(
            ProductVariant(
                tenant_id=product.tenant_id,
                product_id=product.id,
                name=variant["name"].strip(),
                sku=(variant.get("sku") or None),
                price_minor=variant.get("price_minor"),
                stock_quantity=variant.get("stock_quantity", 0),
                is_available=variant.get("is_available", True),
            )
        )


def _add_images(db: Session, product: Product, images: list[dict]) -> None:
    for index, image in enumerate(images):
        url, alt = _clean_image(image["url"], image.get("alt_text", ""))
        db.add(ProductImage(tenant_id=product.tenant_id, product_id=product.id, url=url, alt_text=alt, sort_order=index))


def latest_order_for_customer(db: Session, customer_id: uuid.UUID) -> Order | None:
    return db.scalar(select(Order).where(Order.customer_id == customer_id).order_by(Order.created_at.desc()))


def order_items_for(db: Session, order_id: uuid.UUID) -> list[OrderItem]:
    return list(db.scalars(select(OrderItem).where(OrderItem.order_id == order_id)))


def find_customer_by_identity(db: Session, platform: str, external_id: str) -> Customer | None:
    identity = db.scalar(
        select(CustomerIdentity).where(CustomerIdentity.platform == platform, CustomerIdentity.external_id == external_id)
    )
    if identity is None:
        return None
    return db.get(Customer, identity.customer_id)
