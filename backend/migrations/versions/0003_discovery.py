"""Product discovery tables and catalog status. Additive only."""

from alembic import op

revision = "0003_discovery"
down_revision = "0002_language"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.db import admin_engine
    from app.schema_setup import ensure_discovery_schema

    engine = admin_engine()
    try:
        ensure_discovery_schema(engine)
    finally:
        engine.dispose()


def downgrade() -> None:
    raise RuntimeError("Refusing to drop product discovery tables.")
