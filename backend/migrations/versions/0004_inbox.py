"""Conversation unread counter. Additive only."""

from alembic import op

revision = "0004_inbox"
down_revision = "0003_discovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.db import admin_engine
    from app.schema_setup import ensure_inbox_schema

    engine = admin_engine()
    try:
        ensure_inbox_schema(engine)
    finally:
        engine.dispose()


def downgrade() -> None:
    raise RuntimeError("Refusing to drop the conversation unread counter.")
