"""Authentication dependencies. Tenant id always comes from a membership row."""

import hmac
import uuid

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.tenant import TenantContext, bind_context
from app.db import get_db
from app.models.tables import Business, User, UserSession
from app.services.auth import list_memberships, session_from_token


def client_ip(request: Request) -> str:
    from app.config import get_settings

    if get_settings().trust_proxy:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64]
    if request.client and request.client.host:
        return request.client.host[:64]
    return "unknown"


def _csrf_ok(header: str | None, expected: str) -> bool:
    if not header or len(header) != len(expected):
        return False
    return hmac.compare_digest(header, expected)


def get_auth(
    request: Request,
    db: Session = Depends(get_db),
) -> tuple[User, UserSession]:
    found = session_from_token(db, request.cookies.get("aiops_session"))
    if found is None:
        raise AppError("unauthenticated", "Sign in required.", 401)
    user, session = found
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if not _csrf_ok(request.headers.get("x-csrf-token"), session.csrf_token):
            raise AppError("csrf_failed", "Missing or invalid CSRF token.", 403)
    return user, session


def get_tenant(
    request: Request,
    auth: tuple[User, UserSession] = Depends(get_auth),
    db: Session = Depends(get_db),
) -> TenantContext:
    user, _session = auth
    rows = list_memberships(db, user.id)
    if not rows:
        raise AppError("business_required", "Create a business before using the dashboard.", 409)
    header = request.headers.get("x-business-id")
    chosen = None
    if header:
        try:
            wanted = uuid.UUID(header)
        except ValueError as exc:
            raise AppError("invalid_business", "The business header is not valid.", 400) from exc
        for membership, business in rows:
            if business.id == wanted:
                chosen = (membership, business)
                break
        if chosen is None:
            raise AppError("forbidden", "You do not belong to that business.", 403)
    elif len(rows) == 1:
        chosen = rows[0]
    else:
        raise AppError("business_selection_required", "Choose a business with the X-Business-Id header.", 400)
    membership, business = chosen
    bind_context(db, user.id, business.id)
    # Re-load through RLS now that the tenant is set.
    secured = db.get(Business, business.id)
    if secured is None:
        raise AppError("forbidden", "You do not belong to that business.", 403)
    return TenantContext(user=user, membership=membership, business=secured)


def require_manager(ctx: TenantContext = Depends(get_tenant)) -> TenantContext:
    if ctx.role not in {"owner", "admin"}:
        raise AppError("forbidden", "Only an owner or admin can do that.", 403)
    return ctx
