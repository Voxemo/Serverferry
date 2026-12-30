"""The admin account and its sign-in sessions. Sessions live in memory: the app runs as one process."""

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
from collections import deque
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from app.config import settings
from app.db import Db
from app.errors import AppError
from app.models import AdminAccount
from app.schemas import AdminPasswordRequest, AdminSession, ErrorCode

log = logging.getLogger(__name__)

COOKIE = "serverferry_admin"
COOKIE_PATH = "/api/admin"

# About 128 MB and a few hundred milliseconds for each check.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**17, 8, 1

# Matches no password. Checked for unknown user names.
NOBODY = f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${secrets.token_hex(16)}${secrets.token_hex(32)}"

FAILURE_LIMIT = 5
FAILURE_WINDOW = 15 * 60
SLOW_AFTER = 10  # failures from all addresses together within the window
MAX_DELAY = 3.0
MAX_WAITING = 8


# --- passwords ---


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=salt, n=n, r=r, p=p,
                          maxmem=256 * n * r, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, digest = stored.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p)), bytes.fromhex(digest))


def _same(one: str, other: str) -> bool:
    return hmac.compare_digest(one.encode("utf-8", "surrogatepass"), other.encode("utf-8", "surrogatepass"))


def _is_default(password: str) -> bool:
    from_environment = settings.admin_password.get_secret_value()
    return bool(from_environment) and _same(password, from_environment)


# --- account ---


async def _account() -> AdminAccount | None:
    async with Db() as db:
        return await db.scalar(select(AdminAccount).order_by(AdminAccount.username).limit(1))


async def ensure_admin() -> None:
    """Create the account from the environment if there is none. Also done at the first login."""
    password, username = settings.admin_password.get_secret_value(), settings.admin_username.strip()
    if not password or not username or await _account():
        return
    password_hash = await asyncio.to_thread(hash_password, password)
    async with Db() as db, db.begin():
        await db.execute(insert(AdminAccount).values(username=username, password_hash=password_hash)
                         .on_conflict_do_nothing())
    log.info("created the admin account from ADMIN_USERNAME and ADMIN_PASSWORD")


async def reset_admin() -> str:
    """Replace the account by the one in the environment. Sessions of the old one stop working."""
    password, username = settings.admin_password.get_secret_value(), settings.admin_username.strip()
    if not password or not username:
        raise ValueError("ADMIN_USERNAME and ADMIN_PASSWORD must both be set.")
    password_hash = await asyncio.to_thread(hash_password, password)
    async with Db() as db, db.begin():
        await db.execute(delete(AdminAccount))
        db.add(AdminAccount(username=username, password_hash=password_hash))
    return username


# --- limits ---


class LoginLimiter:
    """Counts an attempt before it is checked, so that parallel guesses cannot get past the limit."""

    def __init__(self, what: str = "admin sign-ins") -> None:
        self._what = what
        self._attempts: dict[str, deque[float]] = {}
        self._checking = asyncio.Lock()
        self._waiting = 0

    def _forget_old(self, now: float) -> None:
        for source, times in list(self._attempts.items()):
            while times and times[0] <= now - FAILURE_WINDOW:
                times.popleft()
            if not times:
                del self._attempts[source]

    def begin(self, source: str) -> float:
        now = time.monotonic()
        self._forget_old(now)
        times = self._attempts.get(source, ())
        if len(times) >= FAILURE_LIMIT:
            raise _paused(int(times[0] + FAILURE_WINDOW - now) + 1, self._what)
        if self._waiting >= MAX_WAITING:
            raise _paused(10, self._what)
        self._attempts.setdefault(source, deque()).append(now)
        return now

    def left(self, source: str) -> int:
        return max(0, FAILURE_LIMIT - len(self._attempts.get(source, ())))

    def forgive(self, source: str, attempt: float | None = None) -> None:
        """Drop one attempt that was not a wrong password, or all of them after a success."""
        times = self._attempts.get(source)
        if times is None:
            return
        if attempt is None:
            del self._attempts[source]
        elif attempt in times:
            times.remove(attempt)

    async def check(self, password: str, stored: str) -> bool:
        """One at a time, and slower the more failures there were from anywhere."""
        self._waiting += 1
        try:
            async with self._checking:
                failures = sum(map(len, self._attempts.values()))
                if failures > SLOW_AFTER:
                    await asyncio.sleep(min(MAX_DELAY, (failures - SLOW_AFTER) * 0.25))
                return await asyncio.to_thread(verify_password, password, stored)
        finally:
            self._waiting -= 1


def _paused(seconds: int, what: str = "admin sign-ins") -> AppError:
    minutes = -(-seconds // 60)
    wait = f"{seconds} seconds" if seconds < 60 else f"{minutes} minute{'s' if minutes > 1 else ''}"
    return AppError(ErrorCode.login_paused, f"Too many failed {what}.", hint=f"Try again in {wait}.",
                    retry_after=seconds)


# --- sessions ---


@dataclass(frozen=True)
class Admin:
    username: str
    expires_at: datetime
    default_password: bool
    password_hash: str  # a session ends as soon as the account no longer has this hash
    source_ip: str | None = None  # of the current request

    def to_schema(self) -> AdminSession:
        return AdminSession(username=self.username, expires_at=self.expires_at,
                            default_password=self.default_password)


class AdminSessions:
    def __init__(self) -> None:
        self.limiter = LoginLimiter()
        self._by_token: dict[str, Admin] = {}  # SHA-256 of the cookie value

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()

    async def login(self, username: str, password: str, source_ip: str | None) -> tuple[str, Admin]:
        """Token and session. Raises login_paused or admin_login_failed."""
        source = source_ip or "unknown"
        attempt = self.limiter.begin(source)
        try:
            account = await _account()
            if not account:
                await ensure_admin()
                account = await _account()
            if not account:
                raise AppError(ErrorCode.admin_login_failed, "There is no admin account yet.",
                               hint="Set ADMIN_USERNAME and ADMIN_PASSWORD in the app's .env file and restart it.")
            # An unknown name costs the same time as a wrong password.
            known = _same(username.strip(), account.username)
            right = await self.limiter.check(password, account.password_hash if known else NOBODY)
        except BaseException:
            self.limiter.forgive(source, attempt)
            raise
        if not (known and right):
            left = self.limiter.left(source)
            raise AppError(ErrorCode.admin_login_failed, "The user name or password is not right.",
                           hint=f"{left} more attempt{'s' if left != 1 else ''} before sign-in is paused."
                           if left else "Sign-in from your address is now paused for 15 minutes.")
        self.limiter.forgive(source)
        now = datetime.now(UTC)
        self._by_token = {key: admin for key, admin in self._by_token.items() if admin.expires_at > now}
        token = secrets.token_urlsafe(32)
        admin = Admin(account.username, now + timedelta(seconds=settings.admin_session_seconds),
                      _is_default(password), account.password_hash, source_ip)
        self._by_token[self._key(token)] = admin
        return token, admin

    async def get(self, token: str | None, source_ip: str | None) -> Admin:
        """The session of this cookie. Raises admin_login_required."""
        key = self._key(token or "")
        if admin := self._by_token.get(key):
            if admin.expires_at > datetime.now(UTC):
                account = await _account()
                if account and (account.username, account.password_hash) == (admin.username, admin.password_hash):
                    return replace(admin, source_ip=source_ip)
            self._by_token.pop(key, None)
        raise AppError(ErrorCode.admin_login_required, "Sign in as an admin to continue.")

    def logout(self, token: str) -> None:
        self._by_token.pop(self._key(token), None)

    async def change_password(self, token: str, admin: Admin, request: AdminPasswordRequest) -> None:
        """Other sessions still carry the old hash and therefore end."""
        current, new = request.current_password.get_secret_value(), request.new_password.get_secret_value()
        source = admin.source_ip or "unknown"
        attempt = self.limiter.begin(source)
        try:
            right = await self.limiter.check(current, admin.password_hash)
        except BaseException:
            self.limiter.forgive(source, attempt)
            raise
        if not right:
            raise AppError(ErrorCode.admin_login_failed, "The current password is not right.")
        self.limiter.forgive(source)
        if _same(current, new):
            raise AppError(ErrorCode.invalid_request, "The new password is the same as the current one.",
                           hint="Choose a different one.")
        password_hash = await asyncio.to_thread(hash_password, new)
        async with Db() as db, db.begin():
            changed = await db.scalar(
                update(AdminAccount).values(password_hash=password_hash).returning(AdminAccount.username)
                .where(AdminAccount.username == admin.username, AdminAccount.password_hash == admin.password_hash))
        if not changed:  # someone else changed it at the same moment
            raise AppError(ErrorCode.admin_login_required, "The password was changed from another session.",
                           hint="Sign in again.")
        changed_session = replace(admin, password_hash=password_hash, default_password=_is_default(new))
        self._by_token = {self._key(token): changed_session}


admins = AdminSessions()
