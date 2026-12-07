"""Database session and tenant safeguards."""

from collections.abc import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker, with_loader_criteria

from app.config import get_settings
from app.core.errors import AppError
from app.models.tables import ChannelRoute, TenantMixin

settings = get_settings()

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=5,
    connect_args={"options": "-c statement_timeout=15000"},
)

SessionLocal = sessionmaker(bind=engine, autoflush=True, autocommit=False, expire_on_commit=False)


def _clear_session_vars(dbapi_connection, _connection_record, _connection_proxy=None) -> None:
    # checkout passes a third argument. A failed checkout can check the connection back in as None.
    if dbapi_connection is None:
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("SELECT set_config('app.tenant_id', '', false)")
        cursor.execute("SELECT set_config('app.user_id', '', false)")
        cursor.execute("SELECT set_config('app.lookup_platform', '', false)")
        cursor.execute("SELECT set_config('app.lookup_account', '', false)")
        cursor.execute("SELECT set_config('app.lookup_subscription', '', false)")
        # set_config opens a transaction. Commit it so pool ping can reset autocommit.
        dbapi_connection.commit()
    finally:
        cursor.close()


event.listens_for(engine, "checkout")(_clear_session_vars)
event.listens_for(engine, "checkin")(_clear_session_vars)


@event.listens_for(Session, "do_orm_execute")
def _apply_tenant_filter(execute_state) -> None:
    tenant_id = execute_state.session.info.get("tenant_id")
    if not tenant_id or not execute_state.is_select:
        return
    if execute_state.execution_options.get("skip_tenant_filter"):
        return
    execute_state.statement = execute_state.statement.options(
        with_loader_criteria(
            TenantMixin,
            lambda cls: cls.tenant_id == tenant_id,
            include_aliases=True,
        )
    )


@event.listens_for(Session, "before_flush")
def _block_cross_tenant_writes(session, _flush_context, _instances) -> None:
    # Platform jobs use the admin role and name the tenant on each row.
    # Request handlers never set this flag. Row-level security still applies
    # to the application role.
    if session.info.get("platform_job"):
        return
    tenant_id = session.info.get("tenant_id")
    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        if isinstance(obj, TenantMixin):
            if tenant_id is None or obj.tenant_id != tenant_id:
                raise AppError("cross_tenant_write", "Cross-tenant write blocked.", 403)
        if isinstance(obj, ChannelRoute) and session.info.get("tenant_id") != obj.tenant_id:
            raise AppError("cross_tenant_write", "Cross-tenant channel route blocked.", 403)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def admin_engine():
    """Migration and platform jobs only. The request handlers do not use this."""

    if not settings.database_admin_url:
        raise AppError("admin_database_not_configured", "DATABASE_ADMIN_URL is not configured.", 500)
    return create_engine(settings.database_admin_url, pool_pre_ping=True)


def lookup_subscription(db: Session, subscription_id: str) -> None:
    db.execute(
        text("SELECT set_config('app.lookup_subscription', :value, false)"),
        {"value": subscription_id},
    )


def lookup_channel_route(db: Session, platform: str, external_account_id: str) -> None:
    db.execute(
        text(
            "SELECT set_config('app.lookup_platform', :platform, false), "
            "set_config('app.lookup_account', :account, false)"
        ),
        {"platform": platform, "account": external_account_id},
    )
