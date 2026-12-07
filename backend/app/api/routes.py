"""HTTP routes. Request bodies cannot set tenant_id."""

import json
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_auth, get_tenant, require_manager
from app.config import get_settings
from app.core.errors import AppError
from app.core.security import meta_signature, utcnow, verify_billing_signature, verify_meta_signature, verify_telegram_secret
from app.integrations.base import require_external_id
from app.core.tenant import TenantContext, bind_context
from app.db import engine, get_db, lookup_subscription
from app.models.tables import (
    AuditLog,
    BillingEvent,
    Conversation,
    Customer,
    Membership,
    Message,
    Notification,
    Order,
    OrderItem,
    Product,
    Subscription,
    User,
)
from app.services import auth as auth_service
from app.services import billing as billing_service
from app.services import catalog as catalog_service
from app.services import channels as channel_service
from app.services import reports as reports_service
from app.services.channels import PLATFORMS
from app.services.inbox import accept_webhook, ingest_inbound, list_inbox, process_stored_event, simulate_dashboard_message
from app.services.language import settings_for
from app.services.orders import ORDER_STATUSES, insert_order, quote_order, set_order_status, set_payment_status
from app.integrations.base import NormalizedInbound

router = APIRouter()


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterIn(StrictModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    full_name: str = Field(min_length=2, max_length=120)


class LoginIn(StrictModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class TokenIn(StrictModel):
    token: str = Field(min_length=10, max_length=300)


class ResetIn(StrictModel):
    token: str = Field(min_length=10, max_length=300)
    password: str = Field(min_length=10, max_length=200)


class ForgotIn(StrictModel):
    email: EmailStr


class BusinessIn(StrictModel):
    name: str = Field(min_length=2, max_length=160)
    category: str = Field(default="retail", max_length=80)
    plan_code: str = Field(default="starter", max_length=32)


class BusinessPatch(StrictModel):
    name: str | None = None
    description: str | None = None
    category: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    address: str | None = None
    operating_hours: str | None = None
    return_policy: str | None = None
    exchange_policy: str | None = None
    cancellation_policy: str | None = None
    ai_instructions: str | None = None
    ai_enabled: bool | None = None
    human_handover_enabled: bool | None = None
    currency: str | None = None
    delivery_rules: list[dict] | None = None
    payment_methods: list[str] | None = None
    language_settings: dict | None = None


class MemberIn(StrictModel):
    email: EmailStr
    role: str


class ImageIn(StrictModel):
    url: str = Field(max_length=500)
    alt_text: str = ""


class VariantIn(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    sku: str | None = None
    price_minor: int | None = Field(default=None, ge=0, le=10_000_000_00)
    stock_quantity: int = Field(default=0, ge=0, le=1_000_000)
    is_available: bool = True


class ProductIn(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    sku: str = Field(min_length=1, max_length=80)
    category: str = ""
    price_minor: int = Field(ge=0, le=10_000_000_00)
    stock_quantity: int = Field(default=0, ge=0, le=1_000_000)
    is_available: bool = True
    variants: list[VariantIn] = []
    images: list[ImageIn] = []


class ProductPatch(StrictModel):
    name: str | None = None
    description: str | None = None
    sku: str | None = None
    category: str | None = None
    price_minor: int | None = Field(default=None, ge=0, le=10_000_000_00)
    stock_quantity: int | None = Field(default=None, ge=0, le=1_000_000)
    is_available: bool | None = None
    variants: list[VariantIn] | None = None
    images: list[ImageIn] | None = None


class CustomerIn(StrictModel):
    display_name: str = Field(min_length=1, max_length=160)
    phone: str | None = None


class LineIn(StrictModel):
    product_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    quantity: int = Field(ge=1, le=100)


class QuoteIn(StrictModel):
    lines: list[LineIn]
    delivery_area: str = Field(min_length=1, max_length=80)


class OrderIn(QuoteIn):
    customer_id: uuid.UUID
    delivery_address: str = Field(min_length=3, max_length=500)
    customer_phone: str = Field(min_length=8, max_length=40)
    idempotency_key: str = Field(min_length=8, max_length=80)
    order_status: str = "confirmed"


class StatusIn(StrictModel):
    order_status: str


class PaymentIn(StrictModel):
    payment_status: str
    evidence_note: str = ""


class PlanIn(StrictModel):
    plan_code: str


class LiveConnectIn(StrictModel):
    platform: str
    external_account_id: str
    access_token: str
    display_name: str = ""
    login_method: str | None = None
    app_key: str = ""
    app_secret: str = ""


class DevConnectIn(StrictModel):
    platform: str


class WhatsAppOtpStartIn(StrictModel):
    display_name: str = Field(min_length=2, max_length=120)
    phone: str = Field(min_length=8, max_length=32)


class WhatsAppOtpVerifyIn(StrictModel):
    phone: str = Field(min_length=8, max_length=32)
    otp_code: str = Field(min_length=6, max_length=6)


class SimulateIn(StrictModel):
    message: str = Field(default="", max_length=4000)
    conversation_id: uuid.UUID | None = None
    media_kind: str = "text"


class DevInboundIn(StrictModel):
    platform: str
    external_sender_id: str = Field(min_length=3, max_length=80)
    text: str = Field(min_length=1, max_length=4000)


def _cookies(response: JSONResponse, raw_token: str, csrf: str) -> None:
    settings = get_settings()
    max_age = settings.session_hours * 3600
    response.set_cookie("aiops_session", raw_token, httponly=True, secure=settings.cookie_secure, samesite="lax", max_age=max_age, path="/")
    response.set_cookie("aiops_csrf", csrf, httponly=False, secure=settings.cookie_secure, samesite="lax", max_age=max_age, path="/")


def _user_payload(user: User, db: Session) -> dict:
    memberships = auth_service.list_memberships(db, user.id)
    return {
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "email_verified": user.email_verified_at is not None,
        },
        "businesses": [
            {"id": business.id, "name": business.name, "role": membership.role}
            for membership, business in memberships
        ],
    }


def _business_payload(business) -> dict:
    return {
        "id": business.id,
        "name": business.name,
        "slug": business.slug,
        "description": business.description,
        "category": business.category,
        "contact_email": business.contact_email,
        "contact_phone": business.contact_phone,
        "address": business.address,
        "operating_hours": business.operating_hours,
        "delivery_rules": business.delivery_rules,
        "return_policy": business.return_policy,
        "exchange_policy": business.exchange_policy,
        "cancellation_policy": business.cancellation_policy,
        "payment_methods": business.payment_methods,
        "ai_instructions": business.ai_instructions,
        "ai_enabled": business.ai_enabled,
        "human_handover_enabled": business.human_handover_enabled,
        "currency": business.currency,
        "language_settings": settings_for(business),
    }


def _order_payload(db: Session, order: Order) -> dict:
    customer = db.get(Customer, order.customer_id)
    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all()
    return {
        "id": order.id,
        "customer_id": order.customer_id,
        "customer_name": customer.display_name if customer else "Customer",
        "conversation_id": order.conversation_id,
        "channel": order.channel,
        "items": [
            {
                "product_name": item.product_name,
                "variant_name": item.variant_name,
                "quantity": item.quantity,
                "unit_price_minor": item.unit_price_minor,
                "line_total_minor": item.line_total_minor,
            }
            for item in items
        ],
        "delivery_minor": order.delivery_minor,
        "total_minor": order.total_minor,
        "currency": order.currency,
        "payment_status": order.payment_status,
        "order_status": order.order_status,
        "delivery_address": order.delivery_address,
        "customer_phone": order.customer_phone,
        "created_at": order.created_at,
    }


@router.get("/health/live")
def live() -> dict:
    return {"status": "ok"}


@router.get("/health")
def health() -> JSONResponse:
    database = "ok"
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        database = "error"
    redis_status = "error"
    try:
        import redis

        client = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1, socket_timeout=1)
        redis_status = "ok" if client.ping() else "error"
        client.close()
    except Exception:
        redis_status = "error"
    ok = database == "ok" and redis_status == "ok"
    return JSONResponse(
        status_code=200 if ok else 503,
        content={"status": "ok" if ok else "error", "database": database, "redis": redis_status},
    )


@router.post("/auth/register")
def register(body: RegisterIn, db: Session = Depends(get_db)) -> JSONResponse:
    user, raw, csrf = auth_service.register_user(db, email=body.email, password=body.password, full_name=body.full_name)
    response = JSONResponse(jsonable_encoder(_user_payload(user, db)))
    _cookies(response, raw, csrf)
    return response


@router.post("/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    user, raw, csrf = auth_service.authenticate(
        db,
        email=body.email,
        password=body.password,
        ip_address=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    response = JSONResponse(jsonable_encoder(_user_payload(user, db)))
    _cookies(response, raw, csrf)
    return response


@router.post("/auth/logout")
def logout(auth: tuple = Depends(get_auth), db: Session = Depends(get_db)) -> JSONResponse:
    _user, session = auth
    auth_service.logout(db, session)
    response = JSONResponse({"status": "signed_out"})
    response.delete_cookie("aiops_session", path="/")
    response.delete_cookie("aiops_csrf", path="/")
    return response


@router.get("/auth/me")
def me(auth: tuple = Depends(get_auth), db: Session = Depends(get_db)) -> dict:
    user, _session = auth
    return _user_payload(user, db)


@router.post("/auth/forgot-password")
def forgot(body: ForgotIn, db: Session = Depends(get_db)) -> dict:
    status, link = auth_service.request_password_reset(db, body.email)
    if status == "shown" and link:
        return {
            "detail": "Mail is not configured on this computer. Use the reset link below. It expires in 30 minutes.",
            "delivery": status,
            "reset_url": link,
        }
    if status == "not_configured":
        return {"detail": "Email delivery is not configured, so a reset link was not sent.", "delivery": status}
    return {"detail": "If that account exists, a reset link was sent.", "delivery": "sent"}


@router.post("/auth/reset-password")
def reset_password(body: ResetIn, db: Session = Depends(get_db)) -> dict:
    auth_service.reset_password(db, body.token, body.password)
    return {"detail": "Password updated. Sign in again."}


@router.post("/auth/verify-email")
def verify_email(body: TokenIn, db: Session = Depends(get_db)) -> dict:
    auth_service.verify_email(db, body.token)
    return {"detail": "Email verified."}


@router.post("/auth/resend-verification")
def resend_verification(auth: tuple = Depends(get_auth), db: Session = Depends(get_db)) -> dict:
    user, _session = auth
    status, link = auth_service.resend_verification(db, user)
    if status == "already_verified":
        return {"detail": "This email is already verified.", "delivery": status}
    if status == "shown" and link:
        return {
            "detail": "Mail is not configured on this computer. Use the verification link below.",
            "delivery": status,
            "verify_url": link,
        }
    if status == "not_configured":
        return {"detail": "Email delivery is not configured, so a verification link was not sent.", "delivery": status}
    return {"detail": "A verification link was sent.", "delivery": "sent"}


@router.post("/businesses")
def create_business(body: BusinessIn, auth: tuple = Depends(get_auth), db: Session = Depends(get_db)) -> dict:
    user, _session = auth
    business = auth_service.create_business(db, user, name=body.name, category=body.category, plan_code=body.plan_code)
    return _business_payload(business)


@router.get("/business")
def get_business(ctx: TenantContext = Depends(get_tenant)) -> dict:
    return _business_payload(ctx.business)


@router.patch("/business")
def patch_business(body: BusinessPatch, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    updated = catalog_service.update_business(db, ctx.business, ctx.user.id, body.model_dump(exclude_unset=True))
    return _business_payload(updated)


@router.get("/members")
def members(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(
        select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.tenant_id == ctx.tenant_id)
    ).all()
    return [{"user_id": user.id, "email": user.email, "full_name": user.full_name, "role": membership.role} for membership, user in rows]


@router.post("/members")
def add_member(body: MemberIn, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    membership = auth_service.add_member(db, ctx.tenant_id, ctx.user, email=body.email, role=body.role)
    return {"user_id": membership.user_id, "role": membership.role}


@router.get("/products")
def products(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> list[dict]:
    return [catalog_service.product_tree(db, product) for product in catalog_service.list_products(db)]


@router.post("/products")
def create_product(body: ProductIn, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    product = catalog_service.create_product(db, ctx.tenant_id, ctx.user.id, body.model_dump())
    return catalog_service.product_tree(db, product)


@router.get("/products/{product_id}")
def get_product(product_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    product = db.get(Product, product_id)
    if product is None:
        raise AppError("product_not_found", "That product was not found.", 404)
    return catalog_service.product_tree(db, product)


@router.patch("/products/{product_id}")
def patch_product(
    product_id: uuid.UUID,
    body: ProductPatch,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    product = db.get(Product, product_id)
    if product is None:
        raise AppError("product_not_found", "That product was not found.", 404)
    catalog_service.update_product(db, product, ctx.user.id, body.model_dump(exclude_unset=True))
    return catalog_service.product_tree(db, product)


@router.delete("/products/{product_id}")
def delete_product(
    product_id: uuid.UUID,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
    confirm: bool = Query(default=False),
) -> dict:
    if not confirm:
        raise AppError("confirmation_required", "Pass confirm=true to delete this product.", 400)
    product = db.get(Product, product_id)
    if product is None:
        raise AppError("product_not_found", "That product was not found.", 404)
    catalog_service.delete_product(db, product, ctx.user.id)
    return {"deleted": True}


@router.get("/customers")
def customers(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(Customer).order_by(Customer.created_at.desc()).limit(100)).all()
    return [{"id": row.id, "display_name": row.display_name, "phone": row.phone, "created_at": row.created_at} for row in rows]


@router.post("/customers")
def create_customer(body: CustomerIn, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    customer = catalog_service.create_customer(db, ctx.tenant_id, body.display_name, body.phone)
    return {"id": customer.id, "display_name": customer.display_name, "phone": customer.phone}


@router.get("/customers/{customer_id}")
def customer_detail(customer_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise AppError("customer_not_found", "That customer was not found.", 404)
    return catalog_service.customer_detail(db, customer)


@router.get("/inbox")
def inbox(channel: str | None = None, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    return {"platforms": PLATFORMS, "conversations": list_inbox(db, channel)}


@router.get("/conversations/{conversation_id}")
def conversation_detail(conversation_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise AppError("conversation_not_found", "That conversation was not found.", 404)
    conversation.unread_count = 0
    messages = db.scalars(select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at)).all()
    customer = db.get(Customer, conversation.customer_id)
    orders = db.scalars(
        select(Order).where(Order.customer_id == conversation.customer_id, Order.channel == conversation.channel)
        .order_by(Order.created_at.desc())
        .limit(5)
    ).all()
    return {
        "id": conversation.id,
        "channel": conversation.channel,
        "status": conversation.status,
        "customer_name": customer.display_name if customer else "Customer",
        "assignment": "not_available",
        "customer_language": (conversation.context or {}).get("customer_language", ""),
        "summary": _conversation_summary(messages),
        "related_orders": [
            {"id": order.id, "order_status": order.order_status, "payment_status": order.payment_status}
            for order in orders
        ],
        "messages": [
            {
                "id": item.id,
                "direction": item.direction,
                "content": item.content,
                "platform": item.platform,
                "delivery_status": item.delivery_status,
                "detected_language": item.detected_language,
                "owner_translation": item.owner_translation,
                "media_kind": item.media_kind,
                "created_at": item.created_at,
            }
            for item in messages
        ],
    }


@router.post("/conversations/{conversation_id}/resume")
def resume(conversation_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise AppError("conversation_not_found", "That conversation was not found.", 404)
    conversation.status = "open"
    conversation.updated_at = utcnow()
    return {"id": conversation.id, "status": conversation.status}


@router.post("/orders/quotes")
def quote(body: QuoteIn, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    result = quote_order(db, ctx.business, [line.model_dump() for line in body.lines], body.delivery_area)
    return {
        "currency": result["currency"],
        "delivery_minor": result["delivery_minor"],
        "total_minor": result["total_minor"],
        "lines": [
            {
                "product_name": line.product_name,
                "variant_name": line.variant_name,
                "quantity": line.quantity,
                "unit_price_minor": line.unit_price_minor,
                "line_total_minor": line.line_total_minor,
            }
            for line in result["lines"]
        ],
    }


@router.post("/orders")
def create_order(body: OrderIn, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    if body.order_status not in ORDER_STATUSES:
        raise AppError("invalid_status", "That order status is not valid.", 400)
    customer = db.get(Customer, body.customer_id)
    if customer is None:
        raise AppError("customer_not_found", "That customer was not found.", 404)
    priced = quote_order(db, ctx.business, [line.model_dump() for line in body.lines], body.delivery_area)
    order = insert_order(
        db,
        business=ctx.business,
        customer_id=customer.id,
        conversation_id=None,
        channel="manual",
        idempotency_key=body.idempotency_key,
        quote=priced,
        address=body.delivery_address,
        phone=body.customer_phone,
        source="manual",
        order_status=body.order_status,
        actor_user_id=ctx.user.id,
    )
    return _order_payload(db, order)


@router.get("/orders")
def list_orders(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(Order).order_by(Order.created_at.desc()).limit(100)).all()
    return [_order_payload(db, order) for order in rows]


@router.get("/orders/{order_id}")
def get_order(order_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    order = db.get(Order, order_id)
    if order is None:
        raise AppError("order_not_found", "That order was not found.", 404)
    return _order_payload(db, order)


@router.patch("/orders/{order_id}/status")
def patch_status(order_id: uuid.UUID, body: StatusIn, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    order = db.get(Order, order_id)
    if order is None:
        raise AppError("order_not_found", "That order was not found.", 404)
    set_order_status(db, order, ctx.user.id, body.order_status)
    return _order_payload(db, order)


@router.patch("/orders/{order_id}/payment")
def patch_payment(order_id: uuid.UUID, body: PaymentIn, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    order = db.get(Order, order_id)
    if order is None:
        raise AppError("order_not_found", "That order was not found.", 404)
    set_payment_status(db, order, ctx.user.id, ctx.role, body.payment_status, body.evidence_note)
    return _order_payload(db, order)


@router.get("/dashboard")
def dashboard(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    return catalog_service.dashboard(db, ctx.tenant_id)


@router.get("/reports/months")
def report_months(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    return {"months": reports_service.list_report_months(db)}


@router.get("/reports")
def report(month: str = Query(..., min_length=7, max_length=7), ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    return reports_service.month_report(db, ctx.tenant_id, month)


@router.get("/notifications")
def notifications(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(Notification).order_by(Notification.created_at.desc()).limit(100)).all()
    return [
        {"id": row.id, "type": row.type, "title": row.title, "body": row.body, "read_at": row.read_at, "created_at": row.created_at}
        for row in rows
    ]


@router.post("/notifications/{notification_id}/read")
def read_notification(notification_id: uuid.UUID, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    row = db.get(Notification, notification_id)
    if row is None:
        raise AppError("notification_not_found", "That notification was not found.", 404)
    row.read_at = utcnow()
    return {"id": row.id, "read_at": row.read_at}


@router.get("/integrations")
def integrations(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    return {"platforms": PLATFORMS, "connections": [channel_service.connection_payload(row) for row in channel_service.list_connections(db)]}


@router.post("/integrations/development")
def connect_dev(body: DevConnectIn, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    row = channel_service.connect_development(db, ctx.business, ctx.user.id, body.platform)
    return channel_service.connection_payload(row)


@router.post("/integrations/live")
def connect_live(body: LiveConnectIn, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    row = channel_service.connect_live(
        db,
        ctx.business,
        ctx.user.id,
        platform=body.platform,
        external_account_id=body.external_account_id,
        access_token=body.access_token,
        display_name=body.display_name,
        login_method=body.login_method,
        app_key=body.app_key,
        app_secret=body.app_secret,
    )
    return channel_service.connection_payload(row)


@router.post("/integrations/whatsapp/otp/start")
def whatsapp_otp_start(body: WhatsAppOtpStartIn, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    from app.services import whatsapp_otp as whatsapp_otp_service

    return whatsapp_otp_service.start_whatsapp_otp(
        db,
        business=ctx.business,
        actor_id=ctx.user.id,
        display_name=body.display_name,
        phone=body.phone,
    )


@router.post("/integrations/whatsapp/otp/verify")
def whatsapp_otp_verify(body: WhatsAppOtpVerifyIn, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    from app.services import whatsapp_otp as whatsapp_otp_service

    row = whatsapp_otp_service.verify_whatsapp_otp(
        db,
        business=ctx.business,
        actor_id=ctx.user.id,
        phone=body.phone,
        otp_code=body.otp_code,
    )
    return channel_service.connection_payload(row)


@router.post("/integrations/{connection_id}/whatsapp-logout")
def whatsapp_otp_logout(connection_id: uuid.UUID, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    from app.models.tables import ChannelConnection
    from app.services import whatsapp_otp as whatsapp_otp_service

    row = db.get(ChannelConnection, connection_id)
    if row is None:
        raise AppError("connection_not_found", "That connection was not found.", 404)
    return channel_service.connection_payload(whatsapp_otp_service.logout_whatsapp_otp(db, row, ctx.user.id))


@router.post("/integrations/{connection_id}/check")
def check_integration(connection_id: uuid.UUID, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    from app.models.tables import ChannelConnection

    row = db.get(ChannelConnection, connection_id)
    if row is None:
        raise AppError("connection_not_found", "That connection was not found.", 404)
    return channel_service.connection_payload(channel_service.check_connection(db, row))


@router.post("/integrations/{connection_id}/sync-sales")
def sync_sales_route(connection_id: uuid.UUID, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    from app.models.tables import ChannelConnection
    from app.services.sales_sync import sync_sales

    row = db.get(ChannelConnection, connection_id)
    if row is None:
        raise AppError("connection_not_found", "That connection was not found.", 404)
    return sync_sales(db, ctx.business, row, ctx.user.id)


@router.post("/integrations/{connection_id}/disconnect")
def disconnect_integration(connection_id: uuid.UUID, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    from app.models.tables import ChannelConnection

    row = db.get(ChannelConnection, connection_id)
    if row is None:
        raise AppError("connection_not_found", "That connection was not found.", 404)
    return channel_service.connection_payload(channel_service.disconnect(db, row, ctx.user.id))


@router.post("/ai/simulate")
def simulate(body: SimulateIn, ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    return simulate_dashboard_message(db, ctx.business, body.message, body.conversation_id, body.media_kind)


@router.post("/dev/inbound")
def dev_inbound(body: DevInboundIn, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    if get_settings().app_env == "production":
        raise AppError("not_found", "Not found.", 404)
    from app.models.tables import ChannelConnection

    connection = db.scalar(
        select(ChannelConnection).where(
            ChannelConnection.platform == body.platform,
            ChannelConnection.mode == "development",
            ChannelConnection.status != "disconnected",
        )
    )
    if connection is None:
        raise AppError("development_connection_required", "Connect the development simulator for that channel first.", 400)
    stored = ingest_inbound(
        db,
        NormalizedInbound(
            platform=body.platform,
            external_account_id=connection.external_account_id,
            external_sender_id=body.external_sender_id,
            external_message_id=f"dev-{uuid.uuid4()}",
            text=body.text,
            timestamp=utcnow(),
            sender_phone=body.external_sender_id if body.platform == "whatsapp" else None,
        ),
    )
    return {"stored": stored is not None, "development": True, "live_provider": False}


@router.get("/billing/plans")
def plans(db: Session = Depends(get_db)) -> list[dict]:
    return [billing_service.plan_payload(plan) for plan in billing_service.list_plans(db)]


@router.get("/billing")
def billing(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    history = db.scalars(select(BillingEvent).order_by(BillingEvent.created_at.desc()).limit(50)).all()
    return {
        "usage": billing_service.usage_snapshot(db, ctx.tenant_id),
        "history": [
            {
                "id": item.id,
                "provider": item.provider,
                "event_type": item.event_type,
                "status": item.status,
                "amount_minor": item.amount_minor,
                "currency": item.currency,
                "summary": item.summary,
                "created_at": item.created_at,
            }
            for item in history
        ],
        "payment_provider": "not_connected",
        "price_note": "Plan prices are not set. No card payment is collected in this prototype.",
    }


@router.post("/billing/change-plan")
def change_plan(body: PlanIn, ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    billing_service.change_plan(db, ctx.tenant_id, ctx.user.id, body.plan_code)
    return billing_service.usage_snapshot(db, ctx.tenant_id)


@router.post("/billing/confirm-payment")
def reject_payment_redirect(ctx: TenantContext = Depends(get_tenant)) -> None:
    raise AppError(
        "untrusted_payment_redirect",
        "Payment redirects are not accepted. A subscription changes only after a verified webhook.",
        400,
    )


@router.get("/audit")
def audit(ctx: TenantContext = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(
        select(AuditLog).where(AuditLog.tenant_id == ctx.tenant_id).order_by(AuditLog.created_at.desc()).limit(100)
    ).all()
    return [
        {
            "id": row.id,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def _webhook_get(platform: str, request: Request) -> PlainTextResponse:
    settings = get_settings()
    if not settings.meta_verify_token:
        raise AppError("webhook_not_configured", "META_VERIFY_TOKEN is not configured.", 503)
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")
    if mode == "subscribe" and token == settings.meta_verify_token and challenge is not None:
        return PlainTextResponse(challenge)
    raise AppError("invalid_signature", "Webhook verification failed.", 403)


async def _webhook_post(platform: str, request: Request, db: Session) -> dict:
    raw = await request.body()
    verify_meta_signature(raw, request.headers.get("x-hub-signature-256"))
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise AppError("invalid_event", "Webhook body is not JSON.", 400) from exc
    event, created = accept_webhook(db, platform, raw, payload)
    if created:
        try:
            from app.workers.tasks import process_webhook_event

            process_webhook_event.delay(str(event.id))
        except Exception:
            process_stored_event(db, event.id)
    return {"status": "accepted", "duplicate": not created}


@router.get("/webhooks/whatsapp")
def whatsapp_verify(request: Request) -> PlainTextResponse:
    return _webhook_get("whatsapp", request)


@router.post("/webhooks/whatsapp")
async def whatsapp_event(request: Request, db: Session = Depends(get_db)) -> dict:
    return await _webhook_post("whatsapp", request, db)


@router.post("/webhooks/openclaw")
async def openclaw_event(request: Request, db: Session = Depends(get_db)) -> dict:
    """Inbound WhatsApp events forwarded from a local OpenClaw gateway hook."""

    settings = get_settings()
    secret = (settings.openclaw_webhook_secret or "").strip()
    if not settings.openclaw_enabled or not secret:
        raise AppError("openclaw_disabled", "OpenClaw inbound webhook is not enabled.", 503)
    auth = (request.headers.get("authorization") or "").strip()
    header_token = (request.headers.get("x-aiops-token") or "").strip()
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    token = bearer or header_token
    if not token or token != secret:
        raise AppError("invalid_signature", "OpenClaw webhook token did not match.", 403)
    raw = await request.body()
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise AppError("invalid_event", "Webhook body is not JSON.", 400) from exc
    if not isinstance(payload, dict):
        raise AppError("invalid_event", "Webhook body must be a JSON object.", 400)
    payload = {
        **payload,
        "external_account_id": (settings.openclaw_external_account_id or "openclaw-whatsapp").strip(),
    }
    event, created = accept_webhook(db, "openclaw", raw, payload)
    if created:
        # Process inline so the OpenClaw hook gets a reply without racing Celery
        # against the uncommitted webhook row.
        process_stored_event(db, event.id)
    return {"status": "accepted", "duplicate": not created}


@router.get("/webhooks/instagram")
def instagram_verify(request: Request) -> PlainTextResponse:
    return _webhook_get("instagram", request)


@router.post("/webhooks/instagram")
async def instagram_event(request: Request, db: Session = Depends(get_db)) -> dict:
    return await _webhook_post("instagram", request, db)


@router.get("/webhooks/messenger")
def messenger_verify(request: Request) -> PlainTextResponse:
    return _webhook_get("messenger", request)


@router.post("/webhooks/messenger")
async def messenger_event(request: Request, db: Session = Depends(get_db)) -> dict:
    return await _webhook_post("messenger", request, db)


@router.post("/webhooks/telegram/{bot_id}")
async def telegram_event(bot_id: str, request: Request, db: Session = Depends(get_db)) -> dict:
    require_external_id(bot_id)
    verify_telegram_secret(request.headers.get("x-telegram-bot-api-secret-token"))
    raw = await request.body()
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise AppError("invalid_event", "Webhook body is not JSON.", 400) from exc
    if not isinstance(payload, dict):
        raise AppError("invalid_event", "Webhook body is not a JSON object.", 400)
    payload["_bot_id"] = bot_id
    event, created = accept_webhook(db, "telegram", raw, payload)
    if created:
        try:
            from app.workers.tasks import process_webhook_event

            process_webhook_event.delay(str(event.id))
        except Exception:
            process_stored_event(db, event.id)
    return {"status": "accepted", "duplicate": not created}


@router.post("/webhooks/billing")
async def billing_webhook(request: Request, db: Session = Depends(get_db)) -> dict:
    raw = await request.body()
    verify_billing_signature(raw, request.headers.get("x-billing-signature"))
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise AppError("invalid_billing_event", "Billing body is not JSON.", 400) from exc
    reference = str(payload.get("client_reference") or "")
    try:
        subscription_id = uuid.UUID(reference)
    except ValueError as exc:
        raise AppError("invalid_billing_event", "client_reference is not a subscription id.", 400) from exc
    lookup_subscription(db, str(subscription_id))
    subscription = db.scalar(select(Subscription).where(Subscription.id == subscription_id))
    if subscription is None:
        raise AppError("invalid_billing_event", "Subscription reference was not found.", 404)
    claimed = payload.get("tenant_id")
    if claimed and str(claimed) != str(subscription.tenant_id):
        raise AppError("invalid_billing_event", "Billing event tenant does not match the subscription.", 400)
    bind_context(db, None, subscription.tenant_id)
    event = billing_service.apply_verified_billing_event(db, payload)
    return {"status": event.status, "event_type": event.event_type}


def _conversation_summary(messages: list[Message]) -> str:
    """A reading of stored customer messages. It does not add facts."""
    said = [item.content.strip() for item in messages if item.direction == "inbound" and item.content.strip()]
    if not said:
        return "No customer messages yet."
    recent = said[-4:]
    clipped = [text[:160] for text in recent]
    return "Recent customer messages: " + " | ".join(clipped)
