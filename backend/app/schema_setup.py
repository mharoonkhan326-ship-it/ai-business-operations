"""Create tables, row-level security, and the plan catalog.

Alembic calls this for the first revision. Tests call it against the test database.
"""

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.models.tables import Base

TENANT_TABLES = (
    "products",
    "product_variants",
    "product_images",
    "customers",
    "customer_identities",
    "conversations",
    "messages",
    "order_drafts",
    "orders",
    "order_items",
    "channel_connections",
    "notifications",
    "usage_records",
    "subscriptions",
    "billing_events",
    "catalog_sources",
    "discovery_jobs",
    "product_drafts",
    "draft_fields",
    "product_offers",
    "duplicate_candidates",
)

PLANS = (
    {
        "code": "starter",
        "name": "Starter",
        "description": (
            "Limited inbound messages, one connected account, basic AI replies, "
            "and basic order management. The commercial price is not set."
        ),
        "limits": {"inbound_messages_per_month": 100, "connected_accounts": 1, "members": 1},
    },
    {
        "code": "growth",
        "name": "Growth",
        "description": (
            "Higher message limits, multiple channels, order processing, and follow-ups. "
            "The commercial price is not set."
        ),
        "limits": {"inbound_messages_per_month": 1000, "connected_accounts": 3, "members": 5},
    },
    {
        "code": "pro",
        "name": "Pro",
        "description": (
            "Higher usage limits, more team members, and more automation. "
            "The commercial price is not set."
        ),
        "limits": {"inbound_messages_per_month": 10000, "connected_accounts": 10, "members": 25},
    },
    {
        "code": "enterprise",
        "name": "Enterprise",
        "description": (
            "Higher limits for a larger catalog and team. The commercial price is not set, "
            "and no payment provider is connected."
        ),
        "limits": {"inbound_messages_per_month": 100000, "connected_accounts": 50, "members": 100},
    },
)


def _policy_sql() -> list[str]:
    statements = []
    for table in TENANT_TABLES:
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        statements.append(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        statements.append(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        statements.append(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (tenant_id::text = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id::text = current_setting('app.tenant_id', true))
            """
        )
    statements.extend(
        [
            "ALTER TABLE businesses ENABLE ROW LEVEL SECURITY",
            "ALTER TABLE businesses FORCE ROW LEVEL SECURITY",
            "DROP POLICY IF EXISTS business_select ON businesses",
            "DROP POLICY IF EXISTS business_insert ON businesses",
            "DROP POLICY IF EXISTS business_update ON businesses",
            """
            CREATE POLICY business_select ON businesses FOR SELECT
            USING (
              id::text = current_setting('app.tenant_id', true)
              OR EXISTS (
                SELECT 1 FROM memberships m
                WHERE m.tenant_id = businesses.id
                  AND m.user_id::text = current_setting('app.user_id', true)
              )
            )
            """,
            "CREATE POLICY business_insert ON businesses FOR INSERT WITH CHECK (true)",
            """
            CREATE POLICY business_update ON businesses FOR UPDATE
            USING (
              EXISTS (
                SELECT 1 FROM memberships m
                WHERE m.tenant_id = businesses.id
                  AND m.user_id::text = current_setting('app.user_id', true)
                  AND m.role IN ('owner', 'admin')
              )
            )
            WITH CHECK (
              EXISTS (
                SELECT 1 FROM memberships m
                WHERE m.tenant_id = businesses.id
                  AND m.user_id::text = current_setting('app.user_id', true)
                  AND m.role IN ('owner', 'admin')
              )
            )
            """,
            "ALTER TABLE channel_routes ENABLE ROW LEVEL SECURITY",
            "ALTER TABLE channel_routes FORCE ROW LEVEL SECURITY",
            "DROP POLICY IF EXISTS channel_route_select ON channel_routes",
            "DROP POLICY IF EXISTS channel_route_write ON channel_routes",
            """
            CREATE POLICY channel_route_select ON channel_routes FOR SELECT
            USING (
              tenant_id::text = current_setting('app.tenant_id', true)
              OR (
                platform = current_setting('app.lookup_platform', true)
                AND external_account_id = current_setting('app.lookup_account', true)
                AND current_setting('app.lookup_account', true) <> ''
              )
            )
            """,
            """
            CREATE POLICY channel_route_write ON channel_routes FOR ALL
            USING (tenant_id::text = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id::text = current_setting('app.tenant_id', true))
            """,
            """
            DROP POLICY IF EXISTS subscription_lookup ON subscriptions
            """,
            """
            CREATE POLICY subscription_lookup ON subscriptions FOR SELECT
            USING (id::text = current_setting('app.lookup_subscription', true))
            """,
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO aiops_app",
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO aiops_app",
        ]
    )
    return statements


def ensure_language_schema(admin: Engine) -> None:
    statements = (
        "ALTER TABLE businesses ADD COLUMN IF NOT EXISTS language_settings jsonb NOT NULL DEFAULT '{}'::jsonb",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS aliases jsonb NOT NULL DEFAULT '[]'::jsonb",
        "ALTER TABLE messages ADD COLUMN IF NOT EXISTS detected_language varchar(16) NOT NULL DEFAULT ''",
        "ALTER TABLE messages ADD COLUMN IF NOT EXISTS owner_translation text NOT NULL DEFAULT ''",
        "ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_kind varchar(16) NOT NULL DEFAULT 'text'",
    )
    with admin.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))


def ensure_discovery_schema(admin: Engine) -> None:
    """Add catalog discovery tables and the product status column. Nothing is dropped."""
    Base.metadata.create_all(bind=admin)
    statements = [
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS catalog_status varchar(32) NOT NULL DEFAULT 'active'",
        *_policy_sql(),
    ]
    with admin.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))
    _seed_plans(admin)


def _seed_plans(admin: Engine) -> None:
    import json
    import uuid

    with admin.begin() as connection:
        for plan in PLANS:
            connection.execute(
                text(
                    """
                    INSERT INTO plans (id, code, name, description, limits, price_minor, currency)
                    VALUES (:id, :code, :name, :description, CAST(:limits AS jsonb), NULL, NULL)
                    ON CONFLICT (code) DO NOTHING
                    """
                ),
                {
                    "id": str(uuid.uuid4()),
                    "code": plan["code"],
                    "name": plan["name"],
                    "description": plan["description"],
                    "limits": json.dumps(plan["limits"]),
                },
            )


def ensure_inbox_schema(admin: Engine) -> None:
    """Add inbox counters. Nothing is dropped."""
    with admin.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE conversations ADD COLUMN IF NOT EXISTS unread_count integer NOT NULL DEFAULT 0"
            )
        )


def init_database(admin: Engine) -> None:
    Base.metadata.create_all(bind=admin)
    ensure_language_schema(admin)
    ensure_discovery_schema(admin)
    ensure_inbox_schema(admin)
    with admin.begin() as connection:
        for statement in _policy_sql():
            connection.execute(text(statement))
    _seed_plans(admin)
