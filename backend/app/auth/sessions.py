"""Refresh tokens.

A login gives a refresh token that works once: refreshing spends it and issues its
successor, and a token that was already spent is refused. The successor inherits the
expiry of the token it replaces, so a login ends refresh_token_expire_days after it
began however often it was refreshed, and logging out refuses the token presented."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.security import generate_refresh_token, hash_refresh_token
from app.config import settings
from app.models import RefreshToken, User


class RefreshRejected(Exception):
    """A refresh token cannot be exchanged. `reason` is for the log only: the client is
    always told the same thing, so it learns nothing about the token."""

    def __init__(self, reason: str, user_id: uuid.UUID | None = None):
        super().__init__(reason)
        self.reason = reason
        self.user_id = user_id


def _issue(db: Session, user_id: uuid.UUID, expires_at: datetime) -> str:
    raw = generate_refresh_token()
    db.add(RefreshToken(user_id=user_id, token_hash=hash_refresh_token(raw), expires_at=expires_at))
    return raw


def lock_session_user(db: Session, user_id: uuid.UUID) -> User | None:
    # Session changes lock the user before any refresh token, including on other API workers.
    return db.scalar(select(User).where(User.id == user_id).with_for_update()
                     .execution_options(populate_existing=True))


def start_session(db: Session, user_id: uuid.UUID, now: datetime | None = None, *,
                  verified_password_hash: str | None = None) -> str:
    """The refresh token of a new login, after rechecking the account under the lock."""
    user = lock_session_user(db, user_id)
    if user is None or not user.is_active:
        raise RefreshRejected("disabled", user_id)
    if verified_password_hash is not None and user.hashed_password != verified_password_hash:
        raise RefreshRejected("credentials", user_id)
    now = now or datetime.now(UTC)
    return _issue(db, user_id, now + timedelta(days=settings.refresh_token_expire_days))


def rotate_refresh_token(db: Session, raw_token: str, now: datetime | None = None) -> tuple[uuid.UUID, str]:
    """Spends `raw_token` and returns (user_id, successor token). Raises RefreshRejected."""
    token_hash = hash_refresh_token(raw_token)
    user_id = db.scalar(select(RefreshToken.user_id).where(RefreshToken.token_hash == token_hash))
    if user_id is None:
        raise RefreshRejected("unknown")
    user = lock_session_user(db, user_id)
    if user is None or not user.is_active:
        raise RefreshRejected("disabled", user_id)
    stored = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
                       .execution_options(populate_existing=True))
    if stored is None or stored.revoked_at is not None:
        raise RefreshRejected("revoked", user_id)
    now = now or datetime.now(UTC)
    if stored.expires_at <= now:
        raise RefreshRejected("expired", user_id)

    stored.revoked_at = now
    return user_id, _issue(db, user_id, stored.expires_at)


def end_session(db: Session, raw_token: str, now: datetime | None = None) -> uuid.UUID | None:
    """Logout: refuses the token presented from now on. Returns the user, or None when the
    token is unknown."""
    now = now or datetime.now(UTC)
    stored = db.execute(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw_token))
    ).scalar_one_or_none()
    if stored is None:
        return None
    if stored.revoked_at is None:
        stored.revoked_at = now
        db.commit()
    return stored.user_id


def revoke_all(db: Session, user_id: uuid.UUID, now: datetime | None = None) -> None:
    """Ends every login of the user. The caller locks the user before changing their account."""
    now = now or datetime.now(UTC)
    for stored in db.execute(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    ).scalars():
        stored.revoked_at = now
