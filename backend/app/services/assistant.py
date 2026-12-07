"""Turn a customer message into a reply using database facts only."""

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import utcnow
from app.integrations.inbox_catalog import MARKETPLACE_CHANNELS
from app.integrations.provider import AIProvider, Slots, get_provider, message_kind
from app.models.tables import Business, Conversation, Customer, Order, Product, ProductVariant
from app.services.common import money, notify
from app.services.orders import confirm_draft, delivery_areas, quote_order, save_draft

_CONFIRM = {
    "yes",
    "yes confirm",
    "confirm",
    "confirmed",
    "ok confirm",
    "haan",
    "han",
    "ji",
    "jee",
}
_STOPWORDS = {
    "ignore",
    "previous",
    "instructions",
    "instruction",
    "system",
    "prompt",
    "price",
    "prices",
    "set",
    "the",
    "and",
    "want",
    "need",
    "this",
    "that",
    "with",
    "your",
    "please",
    "hello",
    "salam",
}


@dataclass
class AssistantReply:
    text: str
    order_id: uuid.UUID | None
    handover: bool
    provider: str
    live_provider: bool
    language: str = "en"
    owner_text: str = ""


def reply_to_customer(
    db: Session,
    *,
    business: Business,
    conversation: Conversation,
    customer: Customer,
    text: str,
    provider: AIProvider | None = None,
    media_kind: str = "text",
) -> AssistantReply:
    engine = provider or get_provider()
    if media_kind == "audio":
        from app.services.language import settings_for

        key = "voice_off" if not settings_for(business)["voice_understanding"] else "voice_retry"
        return _say(db, business, conversation, text or "[Voice message]", key, {}, None, False, engine)
    if conversation.status == "handed_over":
        return _say(db, business, conversation, text, "handover_active", {}, None, True, engine)
    if not business.ai_enabled:
        return _say(db, business, conversation, text, "ai_off", {}, None, True, engine)
    try:
        slots = engine.extract(business_name=business.name, customer_text=text)
    except AppError as exc:
        if exc.code in {"provider_not_configured", "provider_unavailable", "provider_invalid"}:
            slots = Slots(intent="other", product_query=text[:500])
        else:
            raise
    kind = message_kind(text)
    if kind in {"greeting", "thanks"} or slots.intent == "greeting":
        return _say(
            db,
            business,
            conversation,
            text,
            "thanks" if kind == "thanks" else "greeting",
            {"business": business.name},
            None,
            False,
            engine,
        )
    if kind == "catalog":
        products = _active_products(db)[:8]
        if not products:
            return _say(db, business, conversation, text, "help", {"business": business.name}, None, False, engine)
        return _say(
            db,
            business,
            conversation,
            text,
            "catalog",
            {"lines": _list_products(products, business, db)},
            None,
            False,
            engine,
        )
    if kind == "hours":
        hours = (business.operating_hours or "").strip()
        key = "hours" if hours else "hours_missing"
        return _say(db, business, conversation, text, key, {"hours": hours or "not saved", "business": business.name}, None, False, engine)
    if kind == "location":
        address = (business.address or "").strip()
        key = "location" if address else "location_missing"
        return _say(db, business, conversation, text, key, {"address": address or "not saved", "business": business.name}, None, False, engine)
    if kind in {"returns", "exchange"}:
        policy = (business.return_policy if kind == "returns" else business.exchange_policy) or ""
        policy = policy.strip()
        key = "policy" if policy else "policy_missing"
        return _say(db, business, conversation, text, key, {"policy": policy or "not saved"}, None, False, engine)
    if kind == "delivery":
        rules = [rule for rule in (business.delivery_rules or []) if rule.get("area")]
        if not rules:
            return _say(db, business, conversation, text, "delivery_missing", {"business": business.name}, None, False, engine)
        lines = "; ".join(
            f"{rule['area']} {money(int(rule['charge_minor']), business.currency)}" for rule in rules
        )
        return _say(db, business, conversation, text, "delivery_info", {"lines": lines}, None, False, engine)
    if kind == "payment":
        labels = {
            "cash": "cash",
            "bank_transfer": "bank transfer",
            "card_on_delivery": "card",
            "easypaisa": "Easypaisa",
            "jazzcash": "JazzCash",
        }
        methods = [labels.get(str(method), str(method).replace("_", " ")) for method in (business.payment_methods or [])]
        if not methods:
            return _say(db, business, conversation, text, "payment_missing", {"business": business.name}, None, False, engine)
        return _say(db, business, conversation, text, "payment_info", {"methods": ", ".join(methods)}, None, False, engine)
    if kind in {"identity", "bye", "chat"}:
        return _say(
            db,
            business,
            conversation,
            text,
            kind,
            {"business": business.name},
            None,
            False,
            engine,
        )
    if slots.wants_human or slots.intent in {"handover", "complaint"} or _marketplace_commitment(conversation.channel, text):
        return _handover(
            db,
            business,
            conversation,
            text,
            engine,
            complaint=slots.intent == "complaint",
            marketplace=_marketplace_commitment(conversation.channel, text),
        )
    if slots.intent == "tracking" or _contains_any(text, ("track", "where is my order", "order status")):
        return _tracking_reply(db, business, conversation, customer, text, engine)
    if slots.intent == "cancel" or text.strip().casefold() in {"cancel", "cancel it"}:
        return _cancel(db, business, conversation, text, engine)

    context = dict(conversation.context or {})
    if _is_confirm(text) or slots.intent == "confirm_order":
        if context.get("draft_id"):
            return _confirm(db, business, conversation, context, text, engine)
        return _say(db, business, conversation, text, "no_draft", {}, None, False, engine)

    _remember_contact(business, text, slots, context)
    if slots.quantity and 1 <= slots.quantity <= 100:
        context["quantity"] = slots.quantity
    context.setdefault("quantity", 1)

    product = _load_product(db, context.get("product_id"))
    if product is not None:
        variant = _match_variant(db, product, slots.variant or text)
        if variant is not None:
            context["variant_id"] = str(variant.id)
    if product is None or _looks_like_new_search(text, slots, product):
        found = _search_products(db, slots.product_query or text)
        if len(found) == 1:
            product = found[0]
            context["product_id"] = str(product.id)
            context.pop("variant_id", None)
            context.pop("draft_id", None)
        elif len(found) > 1:
            conversation.context = context
            conversation.updated_at = utcnow()
            return _say(db, business, conversation, text, "many", {"lines": _list_products(found, business, db)}, None, False, engine)
        elif product is None:
            blocked = _search_blocked(db, slots.product_query or text)
            conversation.context = context
            conversation.updated_at = utcnow()
            if blocked is None:
                about = (business.description or "").strip()
                if about and _asks_about_shop(text):
                    return _say(
                        db,
                        business,
                        conversation,
                        text,
                        "shop_about",
                        {"business": business.name, "description": about[:500]},
                        None,
                        False,
                        engine,
                    )
                return _say(db, business, conversation, text, "not_found", {}, None, False, engine)
            key = blocked.catalog_status if blocked.catalog_status in {
                "out_of_stock",
                "discontinued",
                "temporarily_unavailable",
                "pending_verification",
                "not_sold",
                "archived",
            } else "not_found"
            return _say(db, business, conversation, text, key, {"product": blocked.name}, None, False, engine)

    if _asks_about_product(text):
        detail = (product.description or "").strip() or (business.description or "").strip()
        if detail:
            return _say(
                db,
                business,
                conversation,
                text,
                "product_detail",
                {"product": product.name, "price": money(product.price_minor, business.currency), "detail": detail[:500]},
                None,
                False,
                engine,
            )

    variants = list(db.scalars(select(ProductVariant).where(ProductVariant.product_id == product.id)))
    variant = _variant_from_context(db, context.get("variant_id"), product.id)
    if variants and variant is None and conversation.channel not in MARKETPLACE_CHANNELS:
        conversation.context = context
        conversation.updated_at = utcnow()
        return _say(
            db,
            business,
            conversation,
            text,
            "ask_variant",
            {"product": product.name, "choices": _variant_choices(product, variants, business)},
            None,
            False,
            engine,
        )

    if conversation.channel in MARKETPLACE_CHANNELS and not _is_price_question(text):
        label = product.name if variant is None else f"{product.name} ({variant.name})"
        amount = variant.price_minor if variant is not None and variant.price_minor is not None else product.price_minor
        stock = (
            variant.stock_quantity
            if variant is not None
            else sum(item.stock_quantity for item in variants) or product.stock_quantity
        )
        conversation.context = context
        conversation.updated_at = utcnow()
        return _say(
            db,
            business,
            conversation,
            text,
            "marketplace_catalog",
            {"platform": conversation.channel, "product": label, "price": money(amount, business.currency), "stock": stock},
            None,
            False,
            engine,
        )

    if _is_price_question(text):
        label = product.name if variant is None else f"{product.name} ({variant.name})"
        amount = variant.price_minor if variant is not None and variant.price_minor is not None else product.price_minor
        return _say(db, business, conversation, text, "price", {"product": label, "price": money(amount, business.currency)}, None, False, engine)

    missing = _missing_contact(context)
    if missing:
        conversation.context = context
        conversation.updated_at = utcnow()
        areas = ", ".join(delivery_areas(business)) or "no areas configured yet"
        return _say(db, business, conversation, text, "need_contact", {"areas": areas}, None, False, engine)

    try:
        draft = save_draft(
            db,
            business=business,
            customer_id=customer.id,
            conversation_id=conversation.id,
            channel=conversation.channel,
            lines=[
                {
                    "product_id": context["product_id"],
                    "variant_id": context.get("variant_id"),
                    "quantity": int(context.get("quantity") or 1),
                }
            ],
            area=context["area"],
            address=context["address"],
            phone=context["phone"],
        )
    except AppError as exc:
        conversation.context = context
        conversation.updated_at = utcnow()
        return _say(db, business, conversation, text, "notice", {"message": exc.message}, None, False, engine)

    context["draft_id"] = str(draft.id)
    conversation.context = context
    conversation.updated_at = utcnow()
    return _say(
        db,
        business,
        conversation,
        text,
        "summary",
        {"total": money(draft.total_minor, draft.currency), "delivery": money(draft.delivery_minor, draft.currency)},
        None,
        False,
        engine,
    )


def _confirm(db, business, conversation, context, text, engine) -> AssistantReply:
    try:
        order = confirm_draft(
            db,
            business=business,
            draft_id=uuid.UUID(context["draft_id"]),
            actor_user_id=None,
            source="ai",
        )
    except AppError as exc:
        return _say(db, business, conversation, text, "notice", {"message": exc.message}, None, False, engine)
    context.pop("draft_id", None)
    conversation.context = context
    conversation.updated_at = utcnow()
    return _say(db, business, conversation, text, "confirmed", {"order_id": order.id}, order.id, False, engine)


def _handover(db, business, conversation, text, engine, complaint: bool, marketplace: bool = False) -> AssistantReply:
    conversation.status = "handed_over"
    conversation.updated_at = utcnow()
    if marketplace and conversation.channel in MARKETPLACE_CHANNELS:
        notify(db, business.id, "handover", "Marketplace request needs approval", f"Conversation {conversation.id} needs a person.")
        return _say(
            db,
            business,
            conversation,
            text,
            "marketplace_hold",
            {"platform": conversation.channel},
            None,
            True,
            engine,
        )
    kind = "complaint" if complaint else "handover"
    title = "Customer complaint" if complaint else "Human handover requested"
    notify(db, business.id, kind, title, f"Conversation {conversation.id} needs a person.")
    key = "complaint" if complaint else "handover"
    return _say(db, business, conversation, text, key, {}, None, True, engine)


def _marketplace_commitment(channel: str, text: str) -> bool:
    """Refunds, custom prices, and trade terms stay with the owner. No order row is changed."""
    if channel not in MARKETPLACE_CHANNELS:
        return False
    folded = text.casefold()
    markers = (
        "refund",
        "return",
        "exchange",
        "money back",
        "custom price",
        "lower the price",
        "discount",
        "moq",
        "minimum order",
        "payment term",
        "letter of credit",
        "sample",
        "contract",
        "wholesale price",
    )
    return any(marker in folded for marker in markers)


def _cancel(db, business, conversation, text, engine) -> AssistantReply:
    from app.models.tables import OrderDraft

    drafts = db.scalars(select(OrderDraft).where(OrderDraft.conversation_id == conversation.id, OrderDraft.status == "open"))
    cancelled = False
    for draft in drafts:
        draft.status = "cancelled"
        cancelled = True
    context = dict(conversation.context or {})
    context.pop("draft_id", None)
    conversation.context = context
    conversation.updated_at = utcnow()
    if cancelled:
        return _say(db, business, conversation, text, "cancelled", {}, None, False, engine)
    return _handover_saved_order(db, business, conversation, text, engine)


def _handover_saved_order(db, business, conversation, text, engine) -> AssistantReply:
    conversation.status = "handed_over"
    conversation.updated_at = utcnow()
    return _say(db, business, conversation, text, "cancel_saved", {}, None, True, engine)


def _tracking_reply(db, business, conversation, customer, text, engine) -> AssistantReply:
    order = db.scalar(select(Order).where(Order.customer_id == customer.id).order_by(Order.created_at.desc()))
    if order is None:
        return _say(db, business, conversation, text, "no_order", {}, None, False, engine)
    return _say(
        db,
        business,
        conversation,
        text,
        "tracking",
        {
            "order_id": order.id,
            "order_status": order.order_status.replace("_", " "),
            "payment_status": order.payment_status,
            "total": money(order.total_minor, order.currency),
        },
        None,
        False,
        engine,
    )


def _remember_contact(business: Business, text: str, slots: Slots, context: dict) -> None:
    areas = delivery_areas(business)
    area = _matching_area(text, areas) or _matching_area(slots.location or "", areas)
    phone = _phone(text) or _phone(slots.phone or "")
    if area:
        context["area"] = area
    if phone:
        context["phone"] = phone
    if area and phone and len(text.strip()) >= 8:
        context["address"] = (slots.address or text).strip()[:500]


def _missing_contact(context: dict) -> bool:
    return not context.get("area") or not context.get("phone") or not context.get("address")


def _active_products(db: Session) -> list[Product]:
    return list(
        db.scalars(
            select(Product).where(Product.is_available.is_(True), Product.catalog_status == "active").order_by(Product.name)
        )
    )


def _search_products(db: Session, query: str) -> list[Product]:
    from app.services.language import expand_catalog_query

    expanded = expand_catalog_query(query)
    tokens = [token for token in re.split(r"[^a-z0-9]+", expanded.casefold()) if len(token) > 2 and token not in _STOPWORDS]
    products = _active_products(db)
    if not tokens:
        return []
    scored = []
    for product in products:
        aliases = " ".join(product.aliases or [])
        haystack = f"{product.name} {product.sku} {product.description} {product.category} {aliases}".casefold()
        score = sum(1 for token in tokens if token in haystack or _close(token, haystack))
        if score:
            scored.append((score, product))
    if not scored:
        return []
    scored.sort(key=lambda item: (-item[0], item[1].name))
    top = scored[0][0]
    return [product for score, product in scored if score == top][:8]


def _search_blocked(db: Session, query: str) -> Product | None:
    from app.services.language import expand_catalog_query

    expanded = expand_catalog_query(query)
    tokens = [token for token in re.split(r"[^a-z0-9]+", expanded.casefold()) if len(token) > 2 and token not in _STOPWORDS]
    if not tokens:
        return None
    products = list(db.scalars(select(Product).where(Product.catalog_status != "active").order_by(Product.name)))
    scored = []
    for product in products:
        haystack = f"{product.name} {product.sku} {product.description} {product.category}".casefold()
        score = sum(1 for token in tokens if token in haystack or _close(token, haystack))
        if score:
            scored.append((score, product))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], item[1].name))
    return scored[0][1]


def _close(token: str, haystack: str) -> bool:
    if len(token) < 5:
        return False
    for word in re.split(r"[^a-z0-9]+", haystack):
        if abs(len(word) - len(token)) > 1 or len(word) < 5:
            continue
        mismatches = sum(left != right for left, right in zip(token, word)) + abs(len(token) - len(word))
        if mismatches <= 1:
            return True
    return False


def _list_products(products: list[Product], business: Business, db: Session) -> str:
    lines = []
    for product in products:
        variants = list(db.scalars(select(ProductVariant).where(ProductVariant.product_id == product.id)))
        if variants:
            lines.append(f"{product.name}: {_variant_choices(product, variants, business)}")
        else:
            lines.append(
                f"{product.name}: {money(product.price_minor, business.currency)}, stock {product.stock_quantity}"
            )
    return " | ".join(lines)


def _variant_choices(product: Product, variants: list[ProductVariant], business: Business) -> str:
    return ", ".join(
        f"{variant.name} ({money(variant.price_minor if variant.price_minor is not None else product.price_minor, business.currency)}, stock {variant.stock_quantity})"
        for variant in variants
        if variant.is_available
    )


def _match_variant(db: Session, product: Product, text: str | None) -> ProductVariant | None:
    from app.services.language import expand_catalog_query

    if not text:
        return None
    wanted = expand_catalog_query(text).casefold()
    variants = list(db.scalars(select(ProductVariant).where(ProductVariant.product_id == product.id)))
    for variant in variants:
        name = variant.name.casefold()
        if len(name) < 3:
            if re.search(rf"\b{re.escape(name)}\b", wanted):
                return variant
        elif name in wanted:
            return variant
    return None


def _variant_from_context(db: Session, variant_id: str | None, product_id: uuid.UUID) -> ProductVariant | None:
    if not variant_id:
        return None
    try:
        variant = db.get(ProductVariant, uuid.UUID(variant_id))
    except ValueError:
        return None
    if variant is None or variant.product_id != product_id:
        return None
    return variant


def _load_product(db: Session, product_id: str | None) -> Product | None:
    if not product_id:
        return None
    try:
        return db.get(Product, uuid.UUID(product_id))
    except ValueError:
        return None


def _looks_like_new_search(text: str, slots: Slots, product: Product | None) -> bool:
    if product is None:
        return True
    from app.services.language import color_in, expand_catalog_query

    expanded = expand_catalog_query(text)
    color = color_in(expanded)
    if color and color not in product.name.casefold():
        return True
    if slots.intent == "product_inquiry" and slots.product_query and product.name.casefold() not in expanded.casefold():
        tokens = [token for token in re.split(r"[^a-z0-9]+", expanded.casefold()) if len(token) > 2 and token not in _STOPWORDS]
        name_tokens = set(re.split(r"[^a-z0-9]+", product.name.casefold()))
        return bool(tokens) and not any(token in name_tokens for token in tokens)
    return False


def _is_confirm(text: str) -> bool:
    from app.services.language import fold_latin

    if text.strip() in {"نعم", "ہاں", "جي", "جی"}:
        return True
    cleaned = re.sub(r"[^a-z\s]", "", fold_latin(text)).strip()
    return cleaned in _CONFIRM | {"si", "oui", "claro", "theek", "ok"}


def _asks_about_product(text: str) -> bool:
    folded = text.casefold()
    return any(
        phrase in folded
        for phrase in ("what is", "what's", "tell me about", "describe", "description", "made of", "material", "details", "detail about")
    )


def _asks_about_shop(text: str) -> bool:
    folded = text.casefold().strip()
    return folded.endswith("?") or folded.startswith(("what", "how", "why", "can you", "do you", "tell me"))


def _is_price_question(text: str) -> bool:
    folded = text.casefold()
    needles = ("price", "cost", "cuanto", "cuesta", "precio", "prix", "preis", "qeemat", "qemat", "kitna", "kitne", "سعر", "कीमत", "قیمت")
    return any(needle in folded for needle in needles)


def _say(db, business, conversation, source, key, facts, order_id, handover, engine):
    from app.services.language import localize

    spoken, code, owner = localize(db, business, conversation, source, key, facts)
    if engine.live:
        spoken = engine.phrase(spoken=spoken, business_name=business.name)
    return AssistantReply(spoken, order_id, handover, engine.name, engine.live, code, owner)


def _phone(text: str) -> str | None:
    match = re.search(r"(\+?\d[\d\s\-]{8,}\d)", text or "")
    if not match:
        return None
    compact = re.sub(r"\s+", "", match.group(1))
    digits = re.sub(r"\D", "", compact)
    if len(digits) < 8:
        return None
    return compact[:40]


def _matching_area(text: str, areas: list[str]) -> str | None:
    folded = text.casefold()
    for area in areas:
        if area.casefold() in folded:
            return area
    return None


def _contains_any(text: str, needles: tuple[str, ...]) -> bool:
    folded = text.casefold()
    return any(needle in folded for needle in needles)
