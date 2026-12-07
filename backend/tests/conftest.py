"""Test setup. Uses the test database from .env and never prints secrets."""

import base64
import os
import secrets
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"


def _env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        raise RuntimeError("Missing .env. Create it from .env.example before running tests.")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.strip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


_VALUES = _env_file(ENV_PATH)
os.environ["APP_ENV"] = "development"
os.environ["SECRET_KEY"] = _VALUES["SECRET_KEY"]
os.environ["DATABASE_URL"] = _VALUES["TEST_DATABASE_URL"]
os.environ["DATABASE_ADMIN_URL"] = _VALUES["TEST_DATABASE_ADMIN_URL"]
os.environ["REDIS_URL"] = _VALUES.get("REDIS_URL", "redis://localhost:6379/0")
os.environ["AI_PROVIDER"] = "mock"
os.environ["ALLOW_UNPAID_PLAN_CHANGES"] = "true"
os.environ["EXPOSE_DEV_TOKENS"] = "false"
os.environ["COOKIE_SECURE"] = "false"
os.environ["CORS_ORIGINS"] = "http://localhost:3000"
os.environ["META_APP_SECRET"] = "test-meta-app-secret-value"
os.environ["META_VERIFY_TOKEN"] = "test-verify-token"
os.environ["META_GRAPH_API_VERSION"] = "v27.0"
os.environ["BILLING_WEBHOOK_SECRET"] = "test-billing-webhook-secret"
os.environ["CREDENTIALS_KEY"] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()

from app.db import SessionLocal, admin_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.schema_setup import init_database  # noqa: E402

TRUNCATE_SQL = """
TRUNCATE TABLE
  billing_events,
  usage_records,
  subscriptions,
  notifications,
  messages,
  conversations,
  customer_identities,
  customers,
  order_items,
  orders,
  order_drafts,
  duplicate_candidates,
  product_offers,
  draft_fields,
  product_drafts,
  discovery_jobs,
  catalog_sources,
  product_images,
  product_variants,
  products,
  channel_routes,
  channel_connections,
  webhook_events,
  audit_logs,
  memberships,
  businesses,
  auth_tokens,
  user_sessions,
  login_attempts,
  users
RESTART IDENTITY CASCADE
"""


@pytest.fixture(scope="session", autouse=True)
def _schema() -> None:
    engine = admin_engine()
    init_database(engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_database() -> None:
    engine = admin_engine()
    with engine.begin() as connection:
        connection.execute(text(TRUNCATE_SQL))
    engine.dispose()


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
