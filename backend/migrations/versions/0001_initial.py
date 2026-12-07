"""Initial schema, row-level security, and plan catalog."""

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.db import admin_engine
    from app.schema_setup import init_database

    engine = admin_engine()
    try:
        init_database(engine)
    finally:
        engine.dispose()


def downgrade() -> None:
    # Dropping the schema deletes every tenant. Do not run this without approval.
    raise RuntimeError("Refusing to drop the database. This downgrade is destructive.")
