"""User accounts created by an admin, and their in-memory sign-in sessions."""

import asyncio
import hashlib
import secrets
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.config import settings
from app.db import Db
from app.errors import AppError
from app.models import UserAccount
from app.schemas import CloseReason, ErrorCode, UserPasswordRequest, UserSession
from app.services.admin_auth import NOBODY, LoginLimiter, _same, hash_password


def normalize_user_id(user_id: str) -> str:
    return user_id.strip().lower()


async def has_users() -> bool:
    async with Db() as db:
        count = await db.scalar(select(func.count()).select_from(UserAccount))
        return bool(count)


async def _user(user_id: str) -> UserAccount | None:
    async with Db() as db:
        return await db.get(UserAccount, user_id)


@dataclass(frozen=True)
class SignedInUser:
    session_id: str  # SHA-256 of the cookie value; never the raw cookie
    user_id: str
    display_name: str | None
    expires_at: datetime
    must_change_password: bool
    password_hash: str  # invalidates the session immediately on password change or reset
    source_ip: str | None = None

    @property
    def label(self) -> str:
        """Identity recorded on SSH connections and audit events."""
        return ((self.display_name or "").strip() or self.user_id)[:40]

    def to_schema(self) -> UserSession:
        return UserSession(
            user_id=self.user_id,
            display_name=self.display_name,
            expires_at=self.expires_at,
            must_change_password=self.must_change_password,
        )


def _close_browser_session(session_id: str, reason: CloseReason) -> None:
    from app.ssh.session_manager import sessions

    sessions.close_session(session_id, reason)


class UserSessions:
    def __init__(self) -> None:
        self.limiter = LoginLimiter("sign-ins")
        self._by_key: dict[str, SignedInUser] = {}

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()

    def _prune(self, now: datetime) -> None:
        self._by_key = {key: user for key, user in self._by_key.items() if user.expires_at > now}

    async def login(self, raw_user_id: str, password: str, source_ip: str | None) -> tuple[str, SignedInUser]:
        """Returns (cookie token, signed-in user). Raises login_paused, login_failed or user_disabled."""
        source = source_ip or "unknown"
        attempt = self.limiter.begin(source)
        user_id = normalize_user_id(raw_user_id)
        try:
            account = await _user(user_id) if user_id else None
            stored = account.password_hash if account else NOBODY
            right = await self.limiter.check(password, stored)
        except BaseException:
            self.limiter.forgive(source, attempt)
            raise
        if not account or not right:
            left = self.limiter.left(source)
            raise AppError(
                ErrorCode.login_failed,
                "The user ID or password is not right.",
                hint=f"{left} more attempt{'s' if left != 1 else ''} before sign-in is paused."
                if left else "Sign-in from your address is now paused for 15 minutes.",
            )
        if not account.enabled:
            self.limiter.forgive(source)
            raise AppError(
                ErrorCode.user_disabled,
                "This account has been disabled.",
                hint="Ask an administrator to turn it back on.",
            )
        self.limiter.forgive(source)
        now = datetime.now(UTC)
        async with Db() as db, db.begin():
            await db.execute(update(UserAccount).where(UserAccount.user_id == account.user_id).values(last_login_at=now))
        self._prune(now)
        token = secrets.token_urlsafe(32)
        session_id = self._key(token)
        signed_in = SignedInUser(
            session_id=session_id,
            user_id=account.user_id,
            display_name=account.display_name,
            expires_at=now + timedelta(seconds=settings.user_session_seconds),
            must_change_password=account.must_change_password,
            password_hash=account.password_hash,
            source_ip=source_ip,
        )
        self._by_key[session_id] = signed_in
        return token, signed_in

    async def get(self, token: str | None, source_ip: str | None = None, *,
                  allow_must_change: bool = False) -> SignedInUser:
        if not token:
            raise AppError(ErrorCode.login_required, "Log in to continue.")
        key = self._key(token)
        current = self._by_key.get(key)
        if current and current.expires_at > datetime.now(UTC):
            account = await _user(current.user_id)
            if account and account.enabled and account.password_hash == current.password_hash:
                refreshed = replace(
                    current,
                    display_name=account.display_name,
                    must_change_password=account.must_change_password,
                    source_ip=source_ip,
                )
                self._by_key[key] = refreshed
                if refreshed.must_change_password and not allow_must_change:
                    raise AppError(
                        ErrorCode.password_change_required,
                        "Change your password before continuing.",
                        hint="Choose a new password in your profile screen.",
                    )
                return refreshed
        if current:
            self._by_key.pop(key, None)
            _close_browser_session(key, CloseReason.admin)
        raise AppError(ErrorCode.login_required, "Log in to continue.")

    def peek(self, token: str | None) -> SignedInUser | None:
        if not token:
            return None
        current = self._by_key.get(self._key(token))
        if current and current.expires_at > datetime.now(UTC):
            return current
        return None

    def logout(self, token: str | None) -> SignedInUser | None:
        if not token:
            return None
        key = self._key(token)
        removed = self._by_key.pop(key, None)
        _close_browser_session(key, CloseReason.user)
        return removed

    async def change_password(self, token: str, current: SignedInUser,
                              request: UserPasswordRequest) -> SignedInUser:
        old, new = request.current_password.get_secret_value(), request.new_password.get_secret_value()
        source = current.source_ip or "unknown"
        attempt = self.limiter.begin(source)
        try:
            right = await self.limiter.check(old, current.password_hash)
        except BaseException:
            self.limiter.forgive(source, attempt)
            raise
        if not right:
            raise AppError(ErrorCode.login_failed, "The current password is not right.")
        self.limiter.forgive(source)
        if _same(old, new):
            raise AppError(ErrorCode.invalid_request, "The new password is the same as the current one.",
                           hint="Choose a different one.")
        password_hash = await asyncio.to_thread(hash_password, new)
        async with Db() as db, db.begin():
            changed = await db.scalar(
                update(UserAccount)
                .values(password_hash=password_hash, must_change_password=False)
                .where(
                    UserAccount.user_id == current.user_id,
                    UserAccount.password_hash == current.password_hash,
                    UserAccount.enabled.is_(True),
                )
                .returning(UserAccount.user_id)
            )
        if not changed:
            raise AppError(ErrorCode.login_required, "Your account changed while saving.", hint="Log in again.")
        key = self._key(token)
        updated = replace(current, password_hash=password_hash, must_change_password=False)
        for other_key, other in list(self._by_key.items()):
            if other.user_id == current.user_id and other_key != key:
                self._by_key.pop(other_key, None)
                _close_browser_session(other_key, CloseReason.admin)
        self._by_key[key] = updated
        return updated

    def revoke_user(self, user_id: str, *, close_connections: bool = True) -> int:
        """Sign out every session of `user_id`."""
        removed = 0
        for key, session in list(self._by_key.items()):
            if session.user_id == user_id:
                self._by_key.pop(key, None)
                removed += 1
                if close_connections:
                    _close_browser_session(key, CloseReason.admin)
        return removed

    def active_count(self, user_id: str) -> int:
        now = datetime.now(UTC)
        self._prune(now)
        return sum(1 for session in self._by_key.values() if session.user_id == user_id)

    def clear(self) -> None:
        self._by_key.clear()


users = UserSessions()
