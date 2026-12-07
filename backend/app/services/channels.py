"""Connection records. Development mode is never described as a live channel."""

import json
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import decrypt_secret, encrypt_secret, utcnow
from app.integrations.base import require_external_id
from app.integrations.inbox_catalog import INBOX_PLATFORMS
from app.integrations.meta_client import check_instagram, check_messenger, check_whatsapp
from app.integrations.telegram_client import check_telegram
from app.models.tables import Business, ChannelConnection, ChannelRoute
from app.services.billing import assert_channel_capacity
from app.services.common import audit, notify

PLATFORMS = INBOX_PLATFORMS


def list_connections(db: Session) -> list[ChannelConnection]:
    return list(db.scalars(select(ChannelConnection).order_by(ChannelConnection.platform)))


def connection_payload(row: ChannelConnection) -> dict:
    return {
        "id": row.id,
        "platform": row.platform,
        "mode": row.mode,
        "status": row.status,
        "external_account_id": row.external_account_id,
        "display_name": row.display_name,
        "live": row.mode == "live" and row.status == "live_verified",
        "development": row.mode == "development",
        "otp_linked": row.platform == "whatsapp" and row.status == "otp_linked",
        "updated_at": row.updated_at,
    }


def connect_development(db: Session, business: Business, actor_id: uuid.UUID, platform: str) -> ChannelConnection:
    _require_available(platform)
    external_id = f"dev-{platform}-{business.id.hex[:12]}"
    return _upsert(
        db,
        business=business,
        actor_id=actor_id,
        platform=platform,
        external_id=external_id,
        display_name=f"{platform} development simulator",
        mode="development",
        status="development_simulator",
        secret=None,
    )


def connect_live(
    db: Session,
    business: Business,
    actor_id: uuid.UUID,
    *,
    platform: str,
    external_account_id: str,
    access_token: str,
    display_name: str,
    login_method: str | None,
    app_key: str | None = None,
    app_secret: str | None = None,
) -> ChannelConnection:
    _require_available(platform)
    external_id = require_external_id(external_account_id.strip())
    if platform == "instagram" and login_method not in {"instagram", "facebook"}:
        raise AppError("invalid_login_method", "Choose instagram or facebook login.", 400)
    if len(access_token.strip()) < 20:
        raise AppError("invalid_token", "The access token looks incomplete.", 400)
    secret = encrypt_secret(
        json.dumps(
            {
                "access_token": access_token.strip(),
                "login_method": login_method or "whatsapp",
                "app_key": (app_key or "").strip(),
                "app_secret": (app_secret or "").strip(),
            }
        )
    )
    return _upsert(
        db,
        business=business,
        actor_id=actor_id,
        platform=platform,
        external_id=external_id,
        display_name=display_name.strip()[:160] or platform,
        mode="live",
        status="live_unverified",
        secret=secret,
    )


def check_connection(db: Session, connection: ChannelConnection) -> ChannelConnection:
    if connection.mode != "live":
        if connection.status != "otp_linked":
            connection.status = "development_simulator"
        connection.updated_at = utcnow()
        return connection
    secret = json.loads(decrypt_secret(connection.credentials_encrypted or ""))
    token = secret["access_token"]
    if connection.platform == "whatsapp":
        status_code = check_whatsapp(connection.external_account_id, token)
    elif connection.platform == "instagram":
        status_code = check_instagram(connection.external_account_id, token, secret.get("login_method") or "instagram")
    elif connection.platform == "messenger":
        status_code = check_messenger(connection.external_account_id, token)
    elif connection.platform == "telegram":
        status_code = check_telegram(connection.external_account_id, token)
    elif connection.platform in {"shopify", "daraz", "aliexpress", "tiktok", "temu"}:
        from app.services.sales_sync import check_sales

        status_code = check_sales(connection.platform, connection.external_account_id, secret)
    else:
        raise AppError("channel_unavailable", "That channel cannot be checked.", 400)
    connection.status = "live_verified" if status_code < 400 else "error"
    connection.updated_at = utcnow()
    if connection.status == "error":
        notify(
            db,
            connection.tenant_id,
            "platform_disconnected",
            f"{connection.platform} check failed",
            f"Meta returned HTTP {status_code}. The token was not shown.",
        )
    return connection


def disconnect(db: Session, connection: ChannelConnection, actor_id: uuid.UUID) -> ChannelConnection:
    routes = db.scalars(select(ChannelRoute).where(ChannelRoute.connection_id == connection.id))
    for route in routes:
        db.delete(route)
    connection.status = "disconnected"
    connection.credentials_encrypted = None
    connection.updated_at = utcnow()
    notify(db, connection.tenant_id, "platform_disconnected", f"{connection.platform} disconnected", "The channel was disconnected.")
    audit(
        db,
        tenant_id=connection.tenant_id,
        actor_user_id=actor_id,
        action="channel.disconnected",
        entity_type="channel",
        entity_id=str(connection.id),
    )
    return connection


def load_secret(connection: ChannelConnection) -> dict:
    if connection.mode != "live" or not connection.credentials_encrypted:
        raise AppError("not_live", "This connection is not a live channel.", 400)
    return json.loads(decrypt_secret(connection.credentials_encrypted))


def _upsert(db, *, business, actor_id, platform, external_id, display_name, mode, status, secret) -> ChannelConnection:
    existing = db.scalar(
        select(ChannelConnection).where(
            ChannelConnection.platform == platform,
            ChannelConnection.external_account_id == external_id,
        )
    )
    if existing is None:
        assert_channel_capacity(db, business.id)
        existing = ChannelConnection(
            tenant_id=business.id,
            platform=platform,
            mode=mode,
            status=status,
            external_account_id=external_id,
            display_name=display_name,
            credentials_encrypted=secret,
        )
        db.add(existing)
        db.flush()
        db.add(
            ChannelRoute(
                platform=platform,
                external_account_id=external_id,
                tenant_id=business.id,
                connection_id=existing.id,
            )
        )
    else:
        if existing.status == "disconnected":
            assert_channel_capacity(db, business.id)
        existing.mode = mode
        existing.status = status
        existing.display_name = display_name
        existing.credentials_encrypted = secret
        existing.updated_at = utcnow()
        route = db.scalar(select(ChannelRoute).where(ChannelRoute.connection_id == existing.id))
        if route is None:
            db.add(
                ChannelRoute(
                    platform=platform,
                    external_account_id=external_id,
                    tenant_id=business.id,
                    connection_id=existing.id,
                )
            )
    audit(
        db,
        tenant_id=business.id,
        actor_user_id=actor_id,
        action="channel.connected",
        entity_type="channel",
        entity_id=str(existing.id),
        details={"platform": platform, "mode": mode},
    )
    return existing


def _require_available(platform: str) -> None:
    match = next((item for item in PLATFORMS if item["id"] == platform), None)
    if match is None or not match["available"]:
        raise AppError("channel_unavailable", "That channel is not available.", 400)
