"""Registration, sessions, and password reset."""

import re
import uuid
from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import (
    expiry,
    hash_password,
    hash_token,
    new_token,
    utcnow,
    verify_password,
    verify_password_dummy,
)
from app.core.tenant import bind_context
from app.models.tables import AuthToken, Business, LoginAttempt, Membership, User, UserSession
from app.services.common import audit
from app.services.mail import MailDeliveryError, account_link, send_email

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def validate_password(password: str, email: str) -> None:
    if len(password) < 10 or len(password) > 200:
        raise AppError("weak_password", "Use a password between 10 and 200 characters.", 400)
    if password.casefold() == email.casefold():
        raise AppError("weak_password", "The password must be different from the email address.", 400)


def register_user(db: Session, *, email: str, password: str, full_name: str) -> tuple[User, str, str]:
    email = email.strip().lower()
    validate_password(password, email)
    if db.scalar(select(User.id).where(User.email == email)):
        raise AppError("email_taken", "An account with that email already exists.", 409)
    user = User(email=email, password_hash=hash_password(password), full_name=full_name.strip())
    db.add(user)
    db.flush()
    raw, csrf = _start_session(db, user, ip_address=None, user_agent=None)
    if get_settings().mail_configured:
        link = _verification_link(db, user)
        _deliver(
            user.email,
            "Verify your AI Ops email",
            "Confirm this email address for your AI Ops account:\n\n"
            f"{link}\n\nThe link expires in 24 hours.",
        )
    audit(db, tenant_id=None, actor_user_id=user.id, action="user.registered", entity_type="user", entity_id=str(user.id))
    return user, raw, csrf


def authenticate(
    db: Session,
    *,
    email: str,
    password: str,
    ip_address: str,
    user_agent: str | None,
) -> tuple[User, str, str]:
    email = email.strip().lower()
    window = utcnow() - timedelta(minutes=15)
    email_failures = db.scalar(
        select(func.count())
        .select_from(LoginAttempt)
        .where(LoginAttempt.email == email, LoginAttempt.succeeded.is_(False), LoginAttempt.created_at >= window)
    )
    ip_failures = db.scalar(
        select(func.count())
        .select_from(LoginAttempt)
        .where(
            LoginAttempt.ip_address == ip_address,
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.created_at >= window,
        )
    )
    if (email_failures or 0) >= 8 or (ip_failures or 0) >= 30:
        raise AppError("rate_limited", "Too many sign-in attempts. Try again in 15 minutes.", 429)

    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        if user is None:
            verify_password_dummy()
        db.add(LoginAttempt(email=email, ip_address=ip_address, succeeded=False))
        raise AppError("invalid_login", "Invalid email or password.", 401)

    db.add(LoginAttempt(email=email, ip_address=ip_address, succeeded=True))
    raw, csrf = _start_session(db, user, ip_address=ip_address, user_agent=user_agent)
    audit(db, tenant_id=None, actor_user_id=user.id, action="user.login", entity_type="user", entity_id=str(user.id))
    return user, raw, csrf


def logout(db: Session, session: UserSession) -> None:
    session.revoked_at = utcnow()
    audit(
        db,
        tenant_id=None,
        actor_user_id=session.user_id,
        action="user.logout",
        entity_type="session",
        entity_id=str(session.id),
    )


def session_from_token(db: Session, raw_token: str | None) -> tuple[User, UserSession] | None:
    if not raw_token:
        return None
    row = db.scalar(select(UserSession).where(UserSession.token_hash == hash_token(raw_token)))
    if row is None or row.revoked_at is not None or row.expires_at <= utcnow():
        return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    bind_context(db, user.id, None)
    return user, row


def list_memberships(db: Session, user_id: uuid.UUID) -> list[tuple[Membership, Business]]:
    rows = db.execute(
        select(Membership, Business)
        .join(Business, Business.id == Membership.tenant_id)
        .where(Membership.user_id == user_id)
        .order_by(Business.name)
    ).all()
    return [(membership, business) for membership, business in rows]


def create_business(
    db: Session,
    user: User,
    *,
    name: str,
    category: str,
    plan_code: str,
) -> Business:
    from app.services.billing import start_trial

    slug = _slug(name)
    business = Business(name=name.strip(), slug=slug, category=category.strip() or "retail", contact_email=user.email)
    db.add(business)
    db.flush()
    db.add(Membership(user_id=user.id, tenant_id=business.id, role="owner"))
    db.flush()
    bind_context(db, user.id, business.id)
    start_trial(db, business, plan_code)
    audit(
        db,
        tenant_id=business.id,
        actor_user_id=user.id,
        action="business.created",
        entity_type="business",
        entity_id=str(business.id),
        details={"plan": plan_code},
    )
    return business


def add_member(db: Session, tenant_id: uuid.UUID, actor: User, *, email: str, role: str) -> Membership:
    from app.services.billing import assert_member_capacity

    if role not in {"admin", "staff"}:
        raise AppError("invalid_role", "Choose admin or staff.", 400)
    email = email.strip().lower()
    person = db.scalar(select(User).where(User.email == email))
    if person is None:
        raise AppError("user_not_found", "That person needs to register before they can be added.", 404)
    existing = db.scalar(select(Membership).where(Membership.user_id == person.id, Membership.tenant_id == tenant_id))
    if existing:
        raise AppError("already_member", "That person is already on this business.", 409)
    assert_member_capacity(db, tenant_id)
    membership = Membership(user_id=person.id, tenant_id=tenant_id, role=role)
    db.add(membership)
    audit(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor.id,
        action="member.added",
        entity_type="membership",
        entity_id=str(person.id),
        details={"role": role},
    )
    return membership


def request_password_reset(db: Session, email: str) -> tuple[str, str | None]:
    """Email a reset link. Without a mail server, a local development setting can show the link instead."""
    settings = get_settings()
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        if settings.mail_configured:
            return "sent", None
        return "not_configured", None
    link = _reset_link(db, user)
    if settings.mail_configured:
        _deliver(
            user.email,
            "Reset your AI Ops password",
            "Use this link within 30 minutes to choose a new password:\n\n"
            f"{link}\n\nIf you did not ask for this, you can ignore the message.",
        )
        return "sent", None
    if settings.expose_dev_tokens:
        return "shown", _same_site_link(link)
    return "not_configured", None


def resend_verification(db: Session, user: User) -> tuple[str, str | None]:
    if user.email_verified_at is not None:
        return "already_verified", None
    settings = get_settings()
    if not settings.mail_configured and not settings.expose_dev_tokens:
        return "not_configured", None
    link = _verification_link(db, user)
    if settings.mail_configured:
        _deliver(
            user.email,
            "Verify your AI Ops email",
            "Confirm this email address for your AI Ops account:\n\n"
            f"{link}\n\nThe link expires in 24 hours.",
        )
        return "sent", None
    return "shown", link


def reset_password(db: Session, token: str, new_password: str) -> None:
    row = _consume_token(db, token, "reset_password")
    user = db.get(User, row.user_id)
    if user is None:
        raise AppError("invalid_token", "This reset link is not valid.", 400)
    validate_password(new_password, user.email)
    user.password_hash = hash_password(new_password)
    sessions = db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)))
    for session in sessions:
        session.revoked_at = utcnow()
    audit(db, tenant_id=None, actor_user_id=user.id, action="user.password_reset", entity_type="user", entity_id=str(user.id))


def verify_email(db: Session, token: str) -> None:
    row = _consume_token(db, token, "verify_email")
    user = db.get(User, row.user_id)
    if user is None:
        raise AppError("invalid_token", "This verification link is not valid.", 400)
    user.email_verified_at = utcnow()


def _start_session(db: Session, user: User, ip_address: str | None, user_agent: str | None) -> tuple[str, str]:
    settings = get_settings()
    raw = new_token()
    csrf = new_token()
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=hash_token(raw),
            csrf_token=csrf,
            expires_at=expiry(hours=settings.session_hours),
            ip_address=ip_address,
            user_agent=(user_agent or "")[:300] or None,
        )
    )
    return raw, csrf


def _reset_link(db: Session, user: User) -> str:
    return account_link("/reset-password", _issue_token(db, user, "reset_password", minutes=30))


def _same_site_link(link: str) -> str:
    """Keep the on-screen reset link on the site the person already has open."""
    parts = urlsplit(link)
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.path}{query}"


def _verification_link(db: Session, user: User) -> str:
    return account_link("/verify-email", _issue_token(db, user, "verify_email", minutes=60 * 24))


def _deliver(to: str, subject: str, body: str) -> None:
    try:
        send_email(to, subject, body)
    except MailDeliveryError:
        return


def _issue_token(db: Session, user: User, purpose: str, minutes: int) -> str:
    raw = new_token()
    db.add(
        AuthToken(
            user_id=user.id,
            purpose=purpose,
            token_hash=hash_token(raw),
            expires_at=expiry(minutes=minutes),
        )
    )
    return raw


def _consume_token(db: Session, token: str, purpose: str) -> AuthToken:
    row = db.scalar(select(AuthToken).where(AuthToken.token_hash == hash_token(token), AuthToken.purpose == purpose))
    if row is None or row.used_at is not None or row.expires_at <= utcnow():
        raise AppError("invalid_token", "This link is not valid or it has expired.", 400)
    row.used_at = utcnow()
    return row


def _slug(name: str) -> str:
    base = _SLUG_RE.sub("-", name.casefold()).strip("-") or "business"
    return f"{base[:40]}-{uuid.uuid4().hex[:6]}"
