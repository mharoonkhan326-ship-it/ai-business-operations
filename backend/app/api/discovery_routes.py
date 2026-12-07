"""Product discovery API. Tenant id comes from the membership, not the body."""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import get_tenant, require_manager
from app.core.tenant import TenantContext
from app.db import get_db
from app.services import discovery as discovery_service

router = APIRouter(prefix="/discovery", tags=["discovery"])


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PostIn(StrictModel):
    post_id: str = ""
    text: str = Field(min_length=1, max_length=8000)
    url: str = ""
    posted_at: str | None = None


class ImportIn(StrictModel):
    platform: str = Field(min_length=2, max_length=40)
    posts: list[PostIn] = Field(min_length=1, max_length=200)


class CsvIn(StrictModel):
    csv_text: str = Field(min_length=1, max_length=500_000)


class WorkbookIn(StrictModel):
    content_base64: str = Field(min_length=16, max_length=2_000_000)


class SourceIn(StrictModel):
    platform: str = Field(min_length=2, max_length=40)


class FieldIn(StrictModel):
    field_name: str = Field(min_length=2, max_length=40)
    value: str = ""
    decision: str = Field(pattern="^(confirm|unknown|edit)$")


class DecisionIn(StrictModel):
    action: str
    stock_by_size: dict[str, int] | None = None


class BulkIn(StrictModel):
    draft_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)


class DuplicateIn(StrictModel):
    action: str = Field(pattern="^(confirm_existing|update_existing|separate|unrelated)$")


class StatusIn(StrictModel):
    status: str


class OfferIn(StrictModel):
    decision: str = Field(pattern="^(confirm|reject)$")


@router.get("/providers")
def providers(ctx: TenantContext = Depends(get_tenant)) -> dict:
    del ctx
    return {"providers": discovery_service.provider_catalog()}


@router.get("/sources")
def sources(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> list[dict]:
    del ctx
    return discovery_service.list_sources(db)


@router.post("/sources")
def add_source(
    body: SourceIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    return discovery_service.register_source(db, ctx.business.id, body.platform)


@router.post("/sources/{source_id}/sync")
def sync_source(
    source_id: uuid.UUID,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    del ctx
    return discovery_service.sync_source(db, source_id)


@router.post("/imports")
def import_posts(
    body: ImportIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    return discovery_service.import_posts(
        db,
        tenant_id=ctx.business.id,
        actor_id=ctx.user.id,
        platform=body.platform,
        posts=[item.model_dump() for item in body.posts],
    )


@router.post("/imports/csv")
def import_csv(
    body: CsvIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    return discovery_service.import_csv(
        db,
        tenant_id=ctx.business.id,
        actor_id=ctx.user.id,
        csv_text=body.csv_text,
    )


@router.post("/imports/xlsx")
def import_workbook(
    body: WorkbookIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    return discovery_service.import_workbook(
        db,
        tenant_id=ctx.business.id,
        actor_id=ctx.user.id,
        content_base64=body.content_base64,
    )


@router.get("/jobs")
def jobs(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> list[dict]:
    del ctx
    return discovery_service.list_jobs(db)


@router.get("/summary")
def summary(ctx: TenantContext = Depends(get_tenant), db: Session = Depends(get_db)) -> dict:
    del ctx
    return discovery_service.summary(db)


@router.get("/drafts")
def drafts(
    view: str = "discovered",
    q: str = "",
    ctx: TenantContext = Depends(get_tenant),
    db: Session = Depends(get_db),
) -> list[dict]:
    del ctx
    return discovery_service.list_drafts(db, view, q)


@router.get("/offers")
def offers(
    status: str = "",
    ctx: TenantContext = Depends(get_tenant),
    db: Session = Depends(get_db),
) -> list[dict]:
    del ctx
    return discovery_service.list_offers(db, status)


@router.post("/drafts/{draft_id}/fields")
def update_field(
    draft_id: uuid.UUID,
    body: FieldIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    del ctx
    return discovery_service.set_field(db, draft_id, body.field_name, body.value, body.decision)


@router.post("/drafts/{draft_id}/decision")
def decide(
    draft_id: uuid.UUID,
    body: DecisionIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    return discovery_service.decide_draft(
        db,
        tenant_id=ctx.business.id,
        actor_id=ctx.user.id,
        draft_id=draft_id,
        action=body.action,
        stock_by_size=body.stock_by_size,
    )


@router.post("/bulk-approve")
def bulk(
    body: BulkIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    return discovery_service.bulk_approve(
        db,
        tenant_id=ctx.business.id,
        actor_id=ctx.user.id,
        draft_ids=body.draft_ids,
    )


@router.post("/duplicates/{candidate_id}")
def resolve_duplicate(
    candidate_id: uuid.UUID,
    body: DuplicateIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    del ctx
    return discovery_service.resolve_duplicate(db, candidate_id=candidate_id, action=body.action)


@router.post("/products/{product_id}/status")
def product_status(
    product_id: uuid.UUID,
    body: StatusIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    del ctx
    return discovery_service.set_product_status(db, product_id, body.status)


@router.post("/offers/{offer_id}")
def offer_decision(
    offer_id: uuid.UUID,
    body: OfferIn,
    ctx: TenantContext = Depends(require_manager),
    db: Session = Depends(get_db),
) -> dict:
    del ctx
    return discovery_service.decide_offer(db, offer_id, body.decision)
