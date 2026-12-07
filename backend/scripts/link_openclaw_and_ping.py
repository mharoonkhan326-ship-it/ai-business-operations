"""One-shot: ensure OpenClaw WhatsApp is linked and ingest a test inbound."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, text

from app.config import get_settings
from app.core.security import encrypt_secret
from app.core.tenant import bind_context
from app.db import SessionLocal
from app.integrations.base import NormalizedInbound
from app.models.tables import Business, Message, User
from app.services.channels import _upsert
from app.services.inbox import ingest_inbound


def main() -> None:
    settings = get_settings()
    db = SessionLocal()
    db.info["platform_job"] = True
    try:
        row = db.execute(
            text(
                "select u.id, m.tenant_id, b.name from users u "
                "join memberships m on m.user_id=u.id "
                "join businesses b on b.id=m.tenant_id "
                "where u.email=:email and m.role='owner'"
            ),
            {"email": "haroon.demo.1125@example.com"},
        ).first()
        if row is None:
            raise SystemExit("demo user not found")
        user_id, tenant_id, name = row
        print(f"business={name} tenant={tenant_id}")
        bind_context(db, user_id, tenant_id)
        biz = db.get(Business, tenant_id)
        user = db.get(User, user_id)
        assert biz is not None and user is not None
        secret = encrypt_secret(
            json.dumps(
                {
                    "link_method": "openclaw",
                    "phone": "923000000001",
                    "owner_name": "Haroon",
                }
            )
        )
        account_id = (settings.openclaw_external_account_id or "openclaw-whatsapp").strip()
        conn = _upsert(
            db,
            business=biz,
            actor_id=user.id,
            platform="whatsapp",
            external_id=account_id,
            display_name="Haroon (923000000001)",
            mode="development",
            status="otp_linked",
            secret=secret,
        )
        db.commit()
        print(f"linked {conn.external_account_id} status={conn.status}")

        bind_context(db, None, None)
        stored = ingest_inbound(
            db,
            NormalizedInbound(
                platform="whatsapp",
                external_account_id=conn.external_account_id,
                external_sender_id="923000000001",
                external_message_id=f"oc-live-{uuid.uuid4()}",
                text="Hi, do you sell shirts?",
                timestamp=datetime.now(timezone.utc),
                sender_phone="923000000001",
                sender_name="Haroon",
            ),
        )
        db.commit()
        print(f"stored={stored is not None}")
        if stored is None:
            return
        bind_context(db, None, tenant_id)
        outs = list(
            db.scalars(
                select(Message).where(
                    Message.conversation_id == stored.conversation_id,
                    Message.direction == "outbound",
                )
            )
        )
        for out in outs:
            print(f"outbound status={out.delivery_status} text={out.content[:120]!r}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
