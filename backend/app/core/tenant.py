"""Tenant context. The frontend is never the source of tenant_id."""

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.tables import Business, Membership, User


@dataclass
class TenantContext:
    user: User
    membership: Membership
    business: Business

    @property
    def tenant_id(self) -> uuid.UUID:
        return self.business.id

    @property
    def role(self) -> str:
        return self.membership.role


def bind_context(db: Session, user_id: uuid.UUID | None, tenant_id: uuid.UUID | None) -> None:
    """Sets the Postgres session variables used by row-level security.

    is_local is false so the value survives a commit inside the request.
    The connection pool clears both values when the connection is returned.
    """

    db.info["user_id"] = user_id
    db.info["tenant_id"] = tenant_id
    db.execute(
        text(
            "SELECT set_config('app.user_id', :user_id, false), "
            "set_config('app.tenant_id', :tenant_id, false)"
        ),
        {
            "user_id": str(user_id) if user_id else "",
            "tenant_id": str(tenant_id) if tenant_id else "",
        },
    )
