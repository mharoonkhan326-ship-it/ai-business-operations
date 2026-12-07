"""Discover product drafts from text the business is allowed to supply.

This module does not call Instagram, Facebook, Shopify, or marketplace APIs.
A source stays unauthorized until a real credential flow exists. Prices, stock,
SKUs, and offer dates are recorded only when the text states them.
"""

import base64
import csv
import io
import re
import uuid
import zipfile
from xml.etree import ElementTree
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import utcnow
from app.models.tables import (
    CatalogSource,
    DiscoveryJob,
    DraftField,
    DuplicateCandidate,
    Product,
    ProductDraft,
    ProductOffer,
    ProductVariant,
)
from app.services.common import audit, notify

MAX_ITEMS = 100
MATCH_THRESHOLD = 60
STALE_DAYS = 30

PROVIDERS = (
    {
        "id": "instagram",
        "name": "Instagram Business",
        "group": "social",
        "connected": False,
        "note": (
            "Official discovery needs an eligible Instagram professional account and the media permissions "
            "you grant. This build does not fetch posts. Import captions or a file you already have permission to use."
        ),
    },
    {
        "id": "facebook",
        "name": "Facebook Business Page",
        "group": "social",
        "connected": False,
        "note": "Official Page content needs Facebook authorization. This build does not fetch posts.",
    },
    {
        "id": "whatsapp",
        "name": "WhatsApp Business Platform",
        "group": "social",
        "connected": False,
        "note": "A WhatsApp catalog import needs the official catalog permission. This build does not read a catalog.",
    },
    {
        "id": "shopify",
        "name": "Shopify",
        "group": "store",
        "connected": False,
        "note": "Shopify catalog import needs your store domain and Admin API access. No store is connected.",
    },
    {
        "id": "woocommerce",
        "name": "WooCommerce",
        "group": "store",
        "connected": False,
        "note": "WooCommerce import needs your store URL and REST API keys. No store is connected.",
    },
    {
        "id": "daraz",
        "name": "Daraz",
        "group": "marketplace",
        "connected": False,
        "note": "No Daraz seller credential is configured. Use CSV or Excel export from the seller center.",
    },
    {
        "id": "amazon",
        "name": "Amazon",
        "group": "marketplace",
        "connected": False,
        "note": "Amazon Selling Partner API access is not configured. Use an authorized inventory report.",
    },
    {
        "id": "temu",
        "name": "Temu",
        "group": "marketplace",
        "connected": False,
        "note": "Connect Temu under Integrations to sync seller orders. This page does not call Temu.",
    },
    {
        "id": "aliexpress",
        "name": "AliExpress",
        "group": "marketplace",
        "connected": False,
        "note": "No AliExpress partner credential is configured. Use a seller export.",
    },
)

_PRICE = re.compile(r"(?:rs\.?|pkr|₨)\s*([0-9][0-9,]*(?:\.\d{1,2})?)", re.I)
_PERCENT = re.compile(r"(\d{1,2})\s*%\s*off", re.I)
_FLAT = re.compile(r"flat\s+(?:rs\.?|pkr|₨)\s*([0-9][0-9,]*)\s*off", re.I)
_SKU = re.compile(r"\bsku\s*[:#-]?\s*([A-Za-z0-9][A-Za-z0-9-]{1,40})", re.I)
_BRAND = re.compile(r"\bbrand\s*[:\-]\s*([A-Za-z0-9][A-Za-z0-9 &-]{1,40})", re.I)
_CATEGORY = re.compile(r"\bcategory\s*[:\-]\s*([A-Za-z0-9][A-Za-z0-9 &-]{1,40})", re.I)
_STOCK = re.compile(r"\b(?:stock|qty|quantity)\s*[:\-]?\s*(\d{1,6})\b", re.I)
_UNTIL = re.compile(r"\buntil\s+(\d{4}-\d{2}-\d{2})\b", re.I)
_SIZES = {
    "xs": "XS",
    "xxl": "XXL",
    "xl": "XL",
    "small": "Small",
    "medium": "Medium",
    "large": "Large",
    "s": "S",
    "m": "M",
    "l": "L",
}
_COLORS = ("black", "white", "red", "blue", "green", "brown", "pink", "grey", "gray", "navy", "beige")
_SIZE_ORDER = ("XS", "S", "Small", "M", "Medium", "L", "Large", "XL", "XXL")


def provider_catalog() -> list[dict]:
    return [dict(row) for row in PROVIDERS]


def extract_product_text(text: str, posted_at: datetime | None = None) -> dict:
    """Pull only facts that the text states. Missing facts stay unknown."""
    raw = (text or "").strip()
    price_minor = _money(_PRICE.search(raw))
    percent = int(_PERCENT.search(raw).group(1)) if _PERCENT.search(raw) else None
    flat_minor = _money(_FLAT.search(raw))
    sku = _SKU.search(raw)
    brand = _BRAND.search(raw)
    category = _CATEGORY.search(raw)
    stock = _STOCK.search(raw)
    sizes = _find_sizes(raw)
    colours = [color for color in _COLORS if re.search(rf"\b{color}\b", raw, re.I)]
    name = _guess_name(raw)
    sale_minor = None
    calculation = ""
    if price_minor is not None and percent is not None:
        sale_minor = price_minor * (100 - percent) // 100
        calculation = (
            f"{price_minor / 100:.2f} minus {percent}% = {sale_minor / 100:.2f}. "
            "Confirm this before it is used as a selling price."
        )
    elif flat_minor is not None and price_minor is not None and flat_minor < price_minor:
        sale_minor = price_minor - flat_minor
        calculation = (
            f"{price_minor / 100:.2f} minus {flat_minor / 100:.2f} = {sale_minor / 100:.2f}. "
            "Confirm this before it is used as a selling price."
        )
    end_date = None
    until = _UNTIL.search(raw)
    if until:
        end_date = datetime.fromisoformat(until.group(1)).replace(tzinfo=timezone.utc)
    offer = None
    bogo = re.search(r"buy\s*1\s*get\s*1", raw, re.I)
    free_delivery = "free delivery" in raw.casefold()
    if percent is not None or flat_minor is not None or bogo or free_delivery:
        if percent is not None:
            offer_type = "percent"
        elif flat_minor is not None:
            offer_type = "flat"
        elif bogo:
            offer_type = "bogo"
        else:
            offer_type = "free_delivery"
        note = calculation or "The post mentions an offer. The sale price was not calculated."
        status = "pending"
        if end_date is not None and end_date < utcnow():
            status = "expired"
            note = "The stated end date has passed. This offer is not active."
        elif posted_at is not None and posted_at < utcnow() - timedelta(days=STALE_DAYS) and end_date is None:
            note = "The post date does not prove this offer is still active. It stays pending until you confirm it."
        offer = {
            "offer_type": offer_type,
            "original_price_minor": price_minor,
            "discount_percent": percent,
            "sale_price_minor": sale_minor,
            "status": status,
            "note": note,
            "end_date": end_date,
        }
    confidence = "low"
    if name and price_minor is not None:
        confidence = "high"
    elif name:
        confidence = "medium"
    return {
        "name": name,
        "description": raw[:2000],
        "brand": brand.group(1).strip() if brand else "",
        "category": category.group(1).strip() if category else "",
        "sku": sku.group(1).strip() if sku else "",
        "price_minor": price_minor,
        "sale_price_minor": sale_minor,
        "discount_percent": percent,
        "colours": colours,
        "sizes": sizes,
        "stock_quantity": int(stock.group(1)) if stock else None,
        "confidence": confidence,
        "offer": offer,
        "sizes_pending": (not sizes) and bool(re.search(r"\b(shirt|dress|shoe|shoes|size|sizes)\b", raw, re.I)),
    }


def import_posts(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    platform: str,
    posts: list[dict],
) -> dict:
    if len(posts) > MAX_ITEMS:
        raise AppError("import_too_large", f"Import at most {MAX_ITEMS} items in one run.", 400)
    if not posts:
        raise AppError("import_empty", "Add at least one caption or row.", 400)
    _known_platform(platform)
    job = DiscoveryJob(
        tenant_id=tenant_id,
        source_platform=platform,
        status="running",
        total_count=len(posts),
    )
    db.add(job)
    db.flush()
    created = 0
    skipped = 0
    for index, post in enumerate(posts, start=1):
        try:
            with db.begin_nested():
                outcome = _store_post(db, tenant_id, job, platform, post, index)
            if outcome == "created":
                created += 1
            else:
                skipped += 1
            job.processed_count += 1
        except AppError as exc:
            job.failed_count += 1
            job.error = exc.message[:500]
        db.flush()
    job.status = "completed" if job.failed_count == 0 else "completed_with_errors"
    audit(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        action="discovery.imported",
        entity_type="discovery_job",
        entity_id=str(job.id),
        details={"created": created, "skipped": skipped, "failed": job.failed_count},
    )
    _notify_pending(db, tenant_id)
    return job_payload(job) | {"created": created, "skipped": skipped}


def import_workbook(db: Session, *, tenant_id: uuid.UUID, actor_id: uuid.UUID, content_base64: str) -> dict:
    try:
        raw = base64.b64decode(content_base64, validate=True)
    except Exception as exc:
        raise AppError("invalid_workbook", "The spreadsheet could not be read.", 400) from exc
    if raw.startswith(b"%PDF"):
        from app.integrations.documents import pdf_text

        text = pdf_text(raw)
        if not text.strip():
            raise AppError(
                "pdf_not_extracted",
                "This PDF has no readable text. Export it as CSV or paste the text.",
                400,
            )
        return import_posts(
            db,
            tenant_id=tenant_id,
            actor_id=actor_id,
            platform="caption",
            posts=[{"post_id": "pdf-upload", "text": text}],
        )
    if raw.startswith(b"\xff\xd8") or raw.startswith(b"\x89PNG"):
        from app.integrations.documents import image_text

        return import_posts(
            db,
            tenant_id=tenant_id,
            actor_id=actor_id,
            platform="image_note",
            posts=[{"post_id": "image-upload", "text": image_text(raw)}],
        )
    return import_csv(db, tenant_id=tenant_id, actor_id=actor_id, csv_text=_xlsx_to_csv(raw))


def import_csv(db: Session, *, tenant_id: uuid.UUID, actor_id: uuid.UUID, csv_text: str) -> dict:
    try:
        rows = list(csv.DictReader(io.StringIO(csv_text)))
    except csv.Error as exc:
        raise AppError("invalid_csv", "The CSV file could not be read.", 400) from exc
    posts = []
    for index, row in enumerate(rows, start=1):
        lowered = {str(key).strip().casefold(): (value or "").strip() for key, value in row.items() if key}
        name = lowered.get("name") or lowered.get("product_name") or ""
        if not name:
            continue
        price = lowered.get("price") or lowered.get("original_price") or ""
        stock = lowered.get("stock") or lowered.get("stock_quantity") or ""
        sku = lowered.get("sku") or ""
        parts = [name]
        if price:
            parts.append(f"Rs. {price}")
        if stock:
            parts.append(f"Stock: {stock}")
        if sku:
            parts.append(f"SKU: {sku}")
        if lowered.get("category"):
            parts.append(f"Category: {lowered['category']}")
        if lowered.get("description"):
            parts.append(lowered["description"])
        posts.append(
            {
                "post_id": f"csv-{sku or index}",
                "text": "\n".join(parts),
                "url": "",
            }
        )
    if not posts:
        raise AppError("invalid_csv", "The CSV needs a name column and at least one product row.", 400)
    return import_posts(db, tenant_id=tenant_id, actor_id=actor_id, platform="csv", posts=posts)


def list_sources(db: Session) -> list[dict]:
    rows = list(db.scalars(select(CatalogSource).order_by(CatalogSource.platform)))
    return [
        {
            "id": str(row.id),
            "platform": row.platform,
            "status": row.status,
            "display_name": row.display_name,
            "note": row.note,
        }
        for row in rows
    ]


def register_source(db: Session, tenant_id: uuid.UUID, platform: str) -> dict:
    meta = _known_platform(platform)
    existing = db.scalar(select(CatalogSource).where(CatalogSource.platform == platform))
    if existing:
        return {
            "id": str(existing.id),
            "platform": existing.platform,
            "status": existing.status,
            "display_name": existing.display_name,
            "note": existing.note,
        }
    row = CatalogSource(
        tenant_id=tenant_id,
        platform=platform,
        status="authorization_required",
        display_name=meta["name"],
        note=meta["note"],
    )
    db.add(row)
    db.flush()
    return {
        "id": str(row.id),
        "platform": row.platform,
        "status": row.status,
        "display_name": row.display_name,
        "note": row.note,
    }


def sync_source(db: Session, source_id: uuid.UUID) -> dict:
    source = db.get(CatalogSource, source_id)
    if source is None:
        raise AppError("not_found", "That discovery source was not found.", 404)
    raise AppError(
        "authorization_required",
        source.note or "This source is not authorized, so no posts were fetched.",
        409,
    )


def list_jobs(db: Session) -> list[dict]:
    rows = list(db.scalars(select(DiscoveryJob).order_by(DiscoveryJob.created_at.desc()).limit(50)))
    return [job_payload(row) for row in rows]


def list_drafts(db: Session, view: str, query: str) -> list[dict]:
    statement = select(ProductDraft).order_by(ProductDraft.created_at.desc())
    if view == "pending":
        statement = statement.where(ProductDraft.catalog_status.in_(("draft", "pending_verification")))
    elif view == "already":
        statement = statement.where(ProductDraft.catalog_status == "already_in_store")
    elif view == "unavailable":
        statement = statement.where(
            ProductDraft.catalog_status.in_(("out_of_stock", "discontinued", "temporarily_unavailable", "not_sold", "archived"))
        )
    elif view == "rejected":
        statement = statement.where(ProductDraft.catalog_status == "rejected")
    rows = list(db.scalars(statement.limit(200)))
    if query:
        needle = query.casefold()
        rows = [row for row in rows if needle in f"{row.name} {row.sku} {row.category}".casefold()]
    if view == "duplicates":
        open_ids = set(db.scalars(select(DuplicateCandidate.draft_id).where(DuplicateCandidate.status == "open")))
        rows = [row for row in rows if row.id in open_ids]
    if view == "pending":
        rows = [row for row in rows if _missing_count(db, row) > 0 or row.catalog_status == "pending_verification"]
    return [draft_payload(db, row) for row in rows]


def summary(db: Session) -> dict:
    drafts = list(db.scalars(select(ProductDraft)))
    needs_sizes = 0
    unknown_stock = 0
    for draft in drafts:
        if draft.catalog_status in {"rejected", "not_sold", "already_in_store"}:
            continue
        fields = {field.field_name: field for field in _fields(db, draft)}
        if fields.get("sizes") and fields["sizes"].state == "pending":
            needs_sizes += 1
        if fields.get("stock") and fields["stock"].state == "pending":
            unknown_stock += 1
    duplicates = db.scalar(select(func.count()).select_from(DuplicateCandidate).where(DuplicateCandidate.status == "open")) or 0
    offers = db.scalar(select(func.count()).select_from(ProductOffer).where(ProductOffer.status == "pending")) or 0
    conflicts = 0
    for candidate in db.scalars(select(DuplicateCandidate).where(DuplicateCandidate.status == "open")):
        draft = db.get(ProductDraft, candidate.draft_id)
        product = db.get(Product, candidate.product_id)
        if draft and product and draft.price_minor is not None and draft.price_minor != product.price_minor:
            conflicts += 1
    active_offers = db.scalar(select(func.count()).select_from(ProductOffer).where(ProductOffer.status == "active")) or 0
    return {
        "discovered": len(drafts),
        "needs_sizes": needs_sizes,
        "possible_duplicates": int(duplicates),
        "offers_pending": int(offers),
        "unknown_stock": unknown_stock,
        "price_conflicts": conflicts,
        "active_offers": int(active_offers),
        "notices": _notices(needs_sizes, int(duplicates), int(offers), unknown_stock, conflicts),
    }


def set_field(db: Session, draft_id: uuid.UUID, field_name: str, value: str, decision: str) -> dict:
    draft = _draft(db, draft_id)
    field = db.scalar(select(DraftField).where(DraftField.draft_id == draft.id, DraftField.field_name == field_name))
    if field is None:
        raise AppError("not_found", "That field is not on this draft.", 404)
    if decision not in {"confirm", "unknown", "edit"}:
        raise AppError("invalid_decision", "Choose confirm, unknown, or edit.", 400)
    if decision == "unknown":
        field.state = "unknown"
        field.origin = "owner"
        field.value_text = ""
        if field_name == "stock":
            draft.stock_quantity = None
        db.flush()
        return draft_payload(db, draft)
    cleaned = value.strip()
    if field_name == "price":
        parsed = _money_text(cleaned)
        if parsed is None:
            raise AppError("invalid_price", "Enter a price such as 2500 or Rs. 2,500.", 400)
        draft.price_minor = parsed
        field.value_text = str(parsed)
    elif field_name == "stock":
        if not cleaned.isdigit():
            raise AppError("invalid_stock", "Enter a whole number for stock.", 400)
        draft.stock_quantity = int(cleaned)
        field.value_text = cleaned
    elif field_name == "sizes":
        draft.sizes = [part.strip() for part in cleaned.split(",") if part.strip()]
        field.value_text = ", ".join(draft.sizes)
    elif field_name == "name":
        if len(cleaned) < 2:
            raise AppError("invalid_name", "Enter a product name.", 400)
        draft.name = cleaned[:160]
        field.value_text = draft.name
    elif field_name == "sku":
        draft.sku = cleaned[:64]
        field.value_text = draft.sku
    else:
        field.value_text = cleaned[:500]
        if field_name == "brand":
            draft.brand = cleaned[:120]
        elif field_name == "category":
            draft.category = cleaned[:80]
    field.state = "confirmed"
    field.origin = "owner"
    field.confidence = "high"
    draft.updated_at = utcnow()
    db.flush()
    return draft_payload(db, draft)


def decide_draft(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    draft_id: uuid.UUID,
    action: str,
    stock_by_size: dict | None = None,
) -> dict:
    draft = _draft(db, draft_id)
    if action in {"reject", "not_sold", "discontinued", "temporarily_unavailable", "out_of_stock", "archived"}:
        draft.catalog_status = action if action != "reject" else "rejected"
        draft.updated_at = utcnow()
        db.flush()
        return draft_payload(db, draft)
    if action != "approve":
        raise AppError("invalid_decision", "That draft action is not supported.", 400)
    open_match = db.scalar(
        select(DuplicateCandidate).where(DuplicateCandidate.draft_id == draft.id, DuplicateCandidate.status == "open")
    )
    if open_match is not None:
        raise AppError("duplicate_open", "Resolve the possible duplicate before creating a product.", 409)
    if not draft.name or draft.price_minor is None:
        raise AppError("verification_required", "A product name and price are required before approval.", 400)
    sizes = list(draft.sizes or [])
    variants = []
    if sizes:
        supplied = stock_by_size or {}
        missing = [size for size in sizes if str(supplied.get(size, "")).strip() == ""]
        if missing:
            raise AppError(
                "verification_required",
                "Enter stock for each size before approval: " + ", ".join(missing),
                400,
            )
        total = 0
        for size in sizes:
            raw = supplied[size]
            if isinstance(raw, bool) or not str(raw).isdigit():
                raise AppError("invalid_stock", f"Stock for {size} must be a whole number.", 400)
            quantity = int(raw)
            total += quantity
            variants.append({"name": size, "sku": None, "price_minor": None, "stock_quantity": quantity, "is_available": quantity > 0})
        draft.stock_quantity = total
    elif draft.stock_quantity is None:
        raise AppError("verification_required", "Stock is still unknown. Enter it or mark it unknown before approval.", 400)
    status = "active" if draft.stock_quantity > 0 else "out_of_stock"
    sku = draft.sku or f"gen-{str(draft.id).split('-')[0]}"
    product = Product(
        tenant_id=tenant_id,
        name=draft.name,
        description=draft.description,
        sku=sku,
        category=draft.category,
        price_minor=draft.price_minor,
        stock_quantity=draft.stock_quantity,
        is_available=status == "active",
        catalog_status=status,
        aliases=[draft.name],
    )
    db.add(product)
    try:
        db.flush()
    except IntegrityError as exc:
        raise AppError("duplicate_sku", "That SKU is already used in this business.", 409) from exc
    for variant in variants:
        db.add(ProductVariant(tenant_id=tenant_id, product_id=product.id, **variant))
    draft.created_product_id = product.id
    draft.catalog_status = status
    draft.sku = sku
    for field in _fields(db, draft):
        if field.field_name in {"name", "price", "stock"}:
            field.state = "confirmed"
            field.origin = "owner" if field.origin == "unknown" else field.origin
    draft.updated_at = utcnow()
    audit(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        action="discovery.approved",
        entity_type="product",
        entity_id=str(product.id),
        details={"sku_origin": "caption" if draft.sku else "calculated"},
    )
    db.flush()
    return draft_payload(db, draft)


def bulk_approve(db: Session, *, tenant_id: uuid.UUID, actor_id: uuid.UUID, draft_ids: list[uuid.UUID]) -> dict:
    approved = []
    skipped = []
    for draft_id in draft_ids:
        try:
            with db.begin_nested():
                payload = decide_draft(
                    db,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    draft_id=draft_id,
                    action="approve",
                )
            approved.append(payload["id"])
        except AppError as exc:
            skipped.append({"id": str(draft_id), "reason": exc.message})
    return {"approved": approved, "skipped": skipped}


def resolve_duplicate(
    db: Session,
    *,
    candidate_id: uuid.UUID,
    action: str,
) -> dict:
    candidate = db.get(DuplicateCandidate, candidate_id)
    if candidate is None:
        raise AppError("not_found", "That duplicate suggestion was not found.", 404)
    draft = _draft(db, candidate.draft_id)
    product = db.get(Product, candidate.product_id)
    if product is None:
        raise AppError("not_found", "The existing product was not found.", 404)
    if action == "confirm_existing":
        candidate.status = "confirmed_existing"
        draft.catalog_status = "already_in_store"
        draft.matched_product_id = product.id
    elif action == "unrelated":
        candidate.status = "unrelated"
    elif action == "separate":
        candidate.status = "separate"
    elif action == "update_existing":
        if not product.description and draft.description:
            product.description = draft.description
        candidate.status = "confirmed_existing"
        draft.catalog_status = "already_in_store"
        draft.matched_product_id = product.id
    else:
        raise AppError("invalid_decision", "Choose confirm existing, update existing, separate, or unrelated.", 400)
    if draft.price_minor is not None and action == "update_existing":
        # A social caption must not replace a price already stored on the product.
        pass
    db.flush()
    return draft_payload(db, draft)


def set_product_status(db: Session, product_id: uuid.UUID, status: str) -> dict:
    allowed = {
        "active",
        "pending_verification",
        "out_of_stock",
        "temporarily_unavailable",
        "discontinued",
        "not_sold",
        "archived",
    }
    if status not in allowed:
        raise AppError("invalid_status", "That product status is not supported.", 400)
    product = db.get(Product, product_id)
    if product is None:
        raise AppError("not_found", "That product was not found.", 404)
    if status == "active" and product.stock_quantity <= 0:
        raise AppError("invalid_status", "Add stock before marking the product active.", 400)
    product.catalog_status = status
    product.is_available = status == "active"
    product.updated_at = utcnow()
    db.flush()
    return {"id": str(product.id), "catalog_status": product.catalog_status, "is_available": product.is_available}


def decide_offer(db: Session, offer_id: uuid.UUID, decision: str) -> dict:
    offer = db.get(ProductOffer, offer_id)
    if offer is None:
        raise AppError("not_found", "That offer was not found.", 404)
    if decision == "reject":
        offer.status = "rejected"
    elif decision == "confirm":
        if offer.status == "expired":
            raise AppError("offer_expired", "This offer end date has passed, so it cannot be activated.", 400)
        offer.status = "active"
        offer.note = (offer.note + " Confirmed by the business.").strip()
    else:
        raise AppError("invalid_decision", "Confirm or reject the offer.", 400)
    product = db.get(Product, offer.product_id) if offer.product_id else None
    if product is not None and offer.sale_price_minor is not None:
        offer.note += " The stored product price was left unchanged."
    db.flush()
    return _offer_payload(offer)


def list_offers(db: Session, status: str) -> list[dict]:
    statement = select(ProductOffer).order_by(ProductOffer.created_at.desc())
    if status:
        statement = statement.where(ProductOffer.status == status)
    return [_offer_payload(row) for row in db.scalars(statement.limit(100))]


def job_payload(job: DiscoveryJob) -> dict:
    return {
        "id": str(job.id),
        "source_platform": job.source_platform,
        "status": job.status,
        "total_count": job.total_count,
        "processed_count": job.processed_count,
        "failed_count": job.failed_count,
        "error": job.error,
        "created_at": job.created_at,
    }


def draft_payload(db: Session, draft: ProductDraft) -> dict:
    fields = [
        {
            "field_name": field.field_name,
            "value_text": field.value_text,
            "origin": field.origin,
            "confidence": field.confidence,
            "state": field.state,
        }
        for field in _fields(db, draft)
    ]
    offer = db.scalar(select(ProductOffer).where(ProductOffer.draft_id == draft.id))
    candidate = db.scalar(
        select(DuplicateCandidate)
        .where(DuplicateCandidate.draft_id == draft.id)
        .order_by(DuplicateCandidate.score.desc())
    )
    product = db.get(Product, candidate.product_id) if candidate else None
    return {
        "id": str(draft.id),
        "name": draft.name,
        "description": draft.description,
        "brand": draft.brand,
        "category": draft.category,
        "sku": draft.sku,
        "price_minor": draft.price_minor,
        "sale_price_minor": draft.sale_price_minor,
        "discount_percent": draft.discount_percent,
        "colours": draft.colours,
        "sizes": draft.sizes,
        "stock_quantity": draft.stock_quantity,
        "catalog_status": draft.catalog_status,
        "confidence": draft.confidence,
        "source_platform": draft.source_platform,
        "source_post_id": draft.source_post_id,
        "source_post_url": draft.source_post_url,
        "source_posted_at": draft.source_posted_at,
        "missing_count": sum(1 for field in fields if field["state"] == "pending"),
        "fields": fields,
        "offer": _offer_payload(offer) if offer else None,
        "duplicate": None
        if candidate is None or product is None
        else {
            "id": str(candidate.id),
            "status": candidate.status,
            "score": candidate.score,
            "reason": candidate.reason,
            "product_id": str(product.id),
            "product_name": product.name,
            "product_sku": product.sku,
            "product_price_minor": product.price_minor,
        },
    }


def _store_post(db: Session, tenant_id: uuid.UUID, job: DiscoveryJob, platform: str, post: dict, index: int) -> str:
    text = str(post.get("text") or "").strip()
    post_id = str(post.get("post_id") or "").strip() or f"{platform}-{index}-{uuid.uuid4().hex[:8]}"
    if not text:
        raise AppError("empty_post", f"Item {index} has no caption or row text.", 400)
    existing = db.scalar(
        select(ProductDraft).where(ProductDraft.source_platform == platform, ProductDraft.source_post_id == post_id)
    )
    if existing is not None:
        return "skipped"
    posted_at = _parse_time(post.get("posted_at"))
    extracted = extract_product_text(text, posted_at)
    draft = ProductDraft(
        tenant_id=tenant_id,
        job_id=job.id,
        name=extracted["name"],
        description=extracted["description"],
        brand=extracted["brand"],
        category=extracted["category"],
        sku=extracted["sku"],
        price_minor=extracted["price_minor"],
        sale_price_minor=extracted["sale_price_minor"],
        discount_percent=extracted["discount_percent"],
        colours=extracted["colours"],
        sizes=extracted["sizes"],
        stock_quantity=extracted["stock_quantity"],
        catalog_status="pending_verification" if extracted["name"] else "draft",
        confidence=extracted["confidence"],
        source_platform=platform,
        source_post_id=post_id,
        source_post_url=str(post.get("url") or "")[:500],
        source_posted_at=posted_at,
    )
    db.add(draft)
    db.flush()
    _add_fields(db, draft, extracted)
    if extracted["offer"]:
        offer = extracted["offer"]
        db.add(
            ProductOffer(
                tenant_id=tenant_id,
                draft_id=draft.id,
                offer_type=offer["offer_type"],
                original_price_minor=offer["original_price_minor"],
                discount_percent=offer["discount_percent"],
                sale_price_minor=offer["sale_price_minor"],
                status=offer["status"],
                note=offer["note"],
                post_date=posted_at,
                conditions="",
            )
        )
    _match_existing(db, tenant_id, draft)
    return "created"


def _add_fields(db: Session, draft: ProductDraft, extracted: dict) -> None:
    specs = [
        ("name", extracted["name"], "caption" if extracted["name"] else "unknown", "confirmed" if False else ("extracted" if extracted["name"] else "pending")),
        ("price", "" if extracted["price_minor"] is None else str(extracted["price_minor"]), "caption" if extracted["price_minor"] is not None else "unknown", "extracted" if extracted["price_minor"] is not None else "pending"),
        ("discount", "" if extracted["discount_percent"] is None else str(extracted["discount_percent"]), "caption" if extracted["discount_percent"] is not None else "unknown", "extracted" if extracted["discount_percent"] is not None else "unknown"),
        (
            "sizes",
            ", ".join(extracted["sizes"]),
            "caption" if extracted["sizes"] else "unknown",
            "extracted" if extracted["sizes"] else ("pending" if extracted["sizes_pending"] else "unknown"),
        ),
        ("stock", "" if extracted["stock_quantity"] is None else str(extracted["stock_quantity"]), "caption" if extracted["stock_quantity"] is not None else "unknown", "extracted" if extracted["stock_quantity"] is not None else "pending"),
        ("sku", extracted["sku"], "caption" if extracted["sku"] else "unknown", "extracted" if extracted["sku"] else "unknown"),
        ("brand", extracted["brand"], "caption" if extracted["brand"] else "unknown", "extracted" if extracted["brand"] else "unknown"),
        ("category", extracted["category"], "caption" if extracted["category"] else "unknown", "extracted" if extracted["category"] else "unknown"),
    ]
    for name, value, origin, state in specs:
        db.add(
            DraftField(
                tenant_id=draft.tenant_id,
                draft_id=draft.id,
                field_name=name,
                value_text=value,
                origin=origin,
                confidence=draft.confidence if state == "extracted" else "unknown",
                state=state,
            )
        )


def _match_existing(db: Session, tenant_id: uuid.UUID, draft: ProductDraft) -> None:
    products = list(db.scalars(select(Product).where(Product.tenant_id == tenant_id)))
    best = None
    best_score = 0
    reason = ""
    for product in products:
        score, why = _score(draft, product)
        if score > best_score:
            best = product
            best_score = score
            reason = why
    if best is None or best_score < MATCH_THRESHOLD:
        return
    db.add(
        DuplicateCandidate(
            tenant_id=tenant_id,
            draft_id=draft.id,
            product_id=best.id,
            score=best_score,
            reason=reason + " Image similarity was not compared. No products were merged.",
            status="open",
        )
    )


def _score(draft: ProductDraft, product: Product) -> tuple[int, str]:
    if draft.sku and draft.sku.casefold() == product.sku.casefold():
        return 100, "SKU matches an existing product."
    left = set(re.findall(r"[a-z0-9]+", draft.name.casefold()))
    aliases = " ".join(product.aliases or [])
    right = set(re.findall(r"[a-z0-9]+", f"{product.name} {aliases}".casefold()))
    if not left or not right:
        return 0, ""
    score = int(100 * len(left & right) / len(left | right))
    if left <= right or right <= left:
        score = max(score, 70)
    colours = set(draft.colours or [])
    if colours and not any(color in product.name.casefold() for color in colours):
        score = max(0, score - 25)
    return score, f"Name overlap score {score}. Suggested action: review, do not merge automatically."


def _fields(db: Session, draft: ProductDraft) -> list[DraftField]:
    return list(db.scalars(select(DraftField).where(DraftField.draft_id == draft.id).order_by(DraftField.field_name)))


def _missing_count(db: Session, draft: ProductDraft) -> int:
    return sum(1 for field in _fields(db, draft) if field.state == "pending")


def _draft(db: Session, draft_id: uuid.UUID) -> ProductDraft:
    draft = db.get(ProductDraft, draft_id)
    if draft is None:
        raise AppError("not_found", "That discovered product was not found.", 404)
    return draft


def _offer_payload(offer: ProductOffer) -> dict:
    return {
        "id": str(offer.id),
        "offer_type": offer.offer_type,
        "original_price_minor": offer.original_price_minor,
        "discount_percent": offer.discount_percent,
        "sale_price_minor": offer.sale_price_minor,
        "status": offer.status,
        "note": offer.note,
        "post_date": offer.post_date,
    }


def _notify_pending(db: Session, tenant_id: uuid.UUID) -> None:
    current = summary(db)
    if not current["notices"]:
        return
    notify(
        db,
        tenant_id,
        "discovery",
        "Catalog drafts need review",
        " ".join(item["text"] for item in current["notices"]),
    )


def _xlsx_to_csv(raw: bytes) -> str:
    namespace = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    try:
        book = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise AppError("invalid_workbook", "Upload an .xlsx file exported from Excel.", 400) from exc
    with book:
        names = set(book.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ElementTree.fromstring(book.read("xl/sharedStrings.xml"))
            for item in root.findall("m:si", namespace):
                shared.append("".join(node.text or "" for node in item.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
        sheet_name = next((name for name in ("xl/worksheets/sheet1.xml",) if name in names), "")
        if not sheet_name:
            raise AppError("invalid_workbook", "The workbook has no first worksheet.", 400)
        root = ElementTree.fromstring(book.read(sheet_name))
        table: list[list[str]] = []
        for row in root.findall("m:sheetData/m:row", namespace):
            values: list[str] = []
            for cell in row.findall("m:c", namespace):
                ref = cell.attrib.get("r", "A1")
                match = re.match(r"[A-Z]+", ref)
                if match is None:
                    continue
                index = 0
                for character in match.group(0):
                    index = index * 26 + ord(character) - 64
                while len(values) < index:
                    values.append("")
                node = cell.find("m:v", namespace)
                text = node.text if node is not None and node.text else ""
                if cell.attrib.get("t") == "s" and text.isdigit():
                    pointer = int(text)
                    text = shared[pointer] if pointer < len(shared) else ""
                values[index - 1] = text
            if any(values):
                table.append(values)
    if not table:
        raise AppError("invalid_workbook", "The first worksheet is empty.", 400)
    buffer = io.StringIO()
    csv.writer(buffer).writerows(table)
    return buffer.getvalue()


def _notices(sizes: int, duplicates: int, offers: int, stock: int, conflicts: int) -> list[dict]:
    rows = []
    if sizes:
        rows.append({"view": "pending", "text": f"{sizes} products need size information."})
    if duplicates:
        rows.append({"view": "duplicates", "text": f"{duplicates} products may already exist in your catalog."})
    if offers:
        rows.append({"view": "offers", "text": f"{offers} promotional offers need confirmation."})
    if stock:
        rows.append({"view": "pending", "text": f"{stock} products have unknown stock quantities."})
    if conflicts:
        rows.append({"view": "duplicates", "text": f"{conflicts} product prices conflict with existing records."})
    return rows


def _known_platform(platform: str) -> dict:
    if platform in {"csv", "caption", "manual", "image_note", "voice_transcript", "xlsx"}:
        return {"id": platform, "name": platform, "note": "Supplied by the business. No external account was contacted."}
    for row in PROVIDERS:
        if row["id"] == platform:
            return row
    raise AppError("unknown_source", "That discovery source is not supported.", 400)


def _money(match: re.Match | None) -> int | None:
    if match is None:
        return None
    return _money_text(match.group(1))


def _money_text(value: str) -> int | None:
    cleaned = value.replace(",", "").replace("Rs.", "").replace("Rs", "").replace("PKR", "").strip()
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", cleaned):
        return None
    if "." in cleaned:
        whole, fraction = cleaned.split(".")
        fraction = (fraction + "00")[:2]
        return int(whole) * 100 + int(fraction)
    return int(cleaned) * 100


def _find_sizes(text: str) -> list[str]:
    found = []
    for token in re.findall(r"[A-Za-z]+", text):
        label = _SIZES.get(token.casefold())
        if label and label not in found:
            found.append(label)
    return sorted(found, key=lambda item: _SIZE_ORDER.index(item) if item in _SIZE_ORDER else 99)


def _guess_name(text: str) -> str:
    for line in text.splitlines():
        cleaned = line.strip()
        if not cleaned or _PRICE.search(cleaned) or cleaned.casefold().startswith(("sku", "stock", "brand", "category", "sizes")):
            continue
        if len(cleaned) <= 80:
            return cleaned[:160]
    return ""


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
