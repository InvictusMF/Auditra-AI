"""Session authentication, Argon2id hashing, CSRF, Origin checks, activation, and rate limiting."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from urllib.parse import urlparse
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from auditra.api.errors import ApiError
from auditra.config import Settings
from auditra.models import Account, ActivationToken, AuthSession, LoginRateLimit, Outlet
from auditra.schemas.auth import AuthAccountDto

SESSION_COOKIE_NAME = "auditra_session"
CSRF_COOKIE_NAME = "auditra_csrf"
PASSWORD_POLICY_DESCRIPTION = (
    "Use at least 12 characters including at least one letter and one digit, "
    "with no leading or trailing spaces."
)
_MIN_PASSWORD_LENGTH = 12
_MAX_PASSWORD_LENGTH = 128

_PASSWORD_HASHER = PasswordHasher()
# Precomputed dummy hash for constant-time failure when an email does not exist.
_DUMMY_ARGON2_HASH = _PASSWORD_HASHER.hash("AuditraDummyTimingSecret123")


def utc_now() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_email(raw_email: str) -> str:
    """Normalize and validate basic email structure."""
    normalized = raw_email.strip().lower()
    if not normalized or "@" not in normalized or " " in normalized:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Enter a valid email address.",
        )
    local_part, _, domain = normalized.partition("@")
    if not local_part or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Enter a valid email address.",
        )
    return normalized


def validate_password_policy(password: str) -> str:
    """Validate password complexity requirements."""
    if len(password) < _MIN_PASSWORD_LENGTH or len(password) > _MAX_PASSWORD_LENGTH:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            f"Password must be between {_MIN_PASSWORD_LENGTH} and {_MAX_PASSWORD_LENGTH} characters. {PASSWORD_POLICY_DESCRIPTION}",
        )
    if password.strip() != password:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Password must not start or end with spaces.",
        )
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            f"Password is too weak. {PASSWORD_POLICY_DESCRIPTION}",
        )
    return password


def hash_password(password: str) -> str:
    """Hash a password with Argon2id."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Verify a candidate password against an Argon2id hash."""
    if not password_hash:
        try:
            _PASSWORD_HASHER.verify(_DUMMY_ARGON2_HASH, password)
        except VerifyMismatchError:
            pass
        return False
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def generate_random_token() -> str:
    """Generate a URL-safe token from 32 cryptographically random bytes."""
    raw_bytes = secrets.token_bytes(32)
    return base64.urlsafe_b64encode(raw_bytes).rstrip(b"=").decode("ascii")


def sha256_hex(value: str) -> str:
    """Return lowercase SHA-256 hex digest of a UTF-8 string."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def build_csrf_token(session_id: str, session_secret: str) -> str:
    """Build a session-bound HMAC-SHA256 CSRF token (`nonce.hmac`)."""
    nonce = secrets.token_hex(16)
    mac = hmac.new(
        session_secret.encode("utf-8"),
        f"{session_id}:{nonce}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{nonce}.{mac}"


def verify_csrf_token(
    *,
    presented_token: str | None,
    session: AuthSession,
    session_secret: str,
) -> bool:
    """Verify `X-CSRF-Token` against both session HMAC and persisted digest."""
    if not presented_token or "." not in presented_token:
        return False
    nonce, _, mac = presented_token.partition(".")
    if not nonce or not mac:
        return False
    expected_mac = hmac.new(
        session_secret.encode("utf-8"),
        f"{session.session_id}:{nonce}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(mac, expected_mac):
        return False
    return hmac.compare_digest(sha256_hex(presented_token), session.csrf_token_hash)


def resolve_cookie_secure(request: Request, settings: Settings) -> bool:
    """Determine whether session/CSRF cookies must carry the Secure attribute."""
    if settings.cookie_secure is not None:
        return settings.cookie_secure
    if settings.environment in {"production", "staging"}:
        return True
    if request.url.scheme.lower() == "https":
        return True
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    first_proto = forwarded_proto.split(",", 1)[0].strip().lower()
    return first_proto == "https"


def set_auth_cookies(
    response: Response,
    *,
    request: Request,
    settings: Settings,
    raw_session_token: str,
    raw_csrf_token: str,
) -> None:
    """Attach `auditra_session` and `auditra_csrf` cookies with secure attributes."""
    secure = resolve_cookie_secure(request, settings)
    max_age = settings.session_absolute_ttl_seconds
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_session_token,
        max_age=max_age,
        path="/",
        httponly=True,
        samesite="lax",
        secure=secure,
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=raw_csrf_token,
        max_age=max_age,
        path="/",
        httponly=False,
        samesite="lax",
        secure=secure,
    )


def clear_auth_cookies(
    response: Response,
    *,
    request: Request,
    settings: Settings,
) -> None:
    """Clear `auditra_session` and `auditra_csrf` cookies on logout/expiry."""
    secure = resolve_cookie_secure(request, settings)
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=secure,
    )
    response.delete_cookie(
        key=CSRF_COOKIE_NAME,
        path="/",
        httponly=False,
        samesite="lax",
        secure=secure,
    )


def _extract_origin_from_url(raw_url: str) -> str | None:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def validate_trusted_origin(request: Request, settings: Settings) -> None:
    """Verify request Origin (or Referer origin) against `AUDITRA_TRUSTED_ORIGINS`."""
    raw_origin = request.headers.get("origin")
    candidate_origin: str | None = None
    if raw_origin is not None:
        candidate_origin = _extract_origin_from_url(raw_origin)
    else:
        raw_referer = request.headers.get("referer")
        if raw_referer is not None:
            candidate_origin = _extract_origin_from_url(raw_referer)

    if candidate_origin is None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "ORIGIN_UNTRUSTED",
            "Missing or invalid request Origin.",
        )

    allowed = {
        origin.strip().rstrip("/").lower()
        for origin in settings.trusted_origins
        if origin.strip() and origin.strip() != "*"
    }
    if candidate_origin not in allowed:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "ORIGIN_UNTRUSTED",
            "Request Origin is not trusted.",
        )


def build_account_dto(session: Session, account: Account) -> AuthAccountDto:
    """Serialize an Account ORM row including assigned outlet summary for DEALER accounts."""
    outlet_id: str | None = None
    outlet_name: str | None = None
    if account.role == "DEALER":
        outlet = session.execute(
            select(Outlet)
            .where(Outlet.assigned_dealer_user_id == account.user_id)
            .order_by(Outlet.created_at.asc())
        ).scalars().first()
        if outlet is not None:
            outlet_id = outlet.outlet_id
            outlet_name = outlet.name

    return AuthAccountDto(
        user_id=account.user_id,
        email=account.email,
        full_name=account.full_name,
        role=account.role,  # type: ignore[arg-type]
        status=account.status,  # type: ignore[arg-type]
        outlet_id=outlet_id,
        outlet_name=outlet_name,
        created_at=account.created_at,
        updated_at=account.updated_at,
        disabled_at=account.disabled_at,
    )


def _extract_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        host = request.client.host
        if host.startswith("::ffff:"):
            return host[len("::ffff:") :]
        return host
    return "unknown"


def _check_rate_limit_locked(
    session: Session,
    *,
    rate_keys: list[str],
    now: datetime,
    settings: Settings,
) -> None:
    rows = (
        session.execute(
            select(LoginRateLimit)
            .where(LoginRateLimit.rate_key.in_(rate_keys))
            .with_for_update()
        )
        .scalars()
        .all()
    )
    for row in rows:
        if row.locked_until is not None and _as_utc(row.locked_until) > now:
            retry_after = max(1, int((_as_utc(row.locked_until) - now).total_seconds()))
            raise ApiError(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "RATE_LIMITED",
                "Too many failed login attempts. Please wait before trying again.",
                headers={"Retry-After": str(retry_after)},
            )


def _record_failed_login_attempt(
    session: Session,
    *,
    rate_keys: list[str],
    now: datetime,
    settings: Settings,
) -> None:
    window = timedelta(seconds=settings.login_rate_limit_window_seconds)
    max_attempts = settings.login_rate_limit_max_attempts
    should_raise_429 = False
    retry_after_seconds = settings.login_rate_limit_window_seconds

    for key in rate_keys:
        row = session.execute(
            select(LoginRateLimit)
            .where(LoginRateLimit.rate_key == key)
            .with_for_update()
        ).scalar_one_or_none()
        if row is None:
            row = LoginRateLimit(
                rate_key=key,
                attempt_count=1,
                window_started_at=now,
                locked_until=None,
            )
            session.add(row)
        else:
            if _as_utc(row.window_started_at) + window <= now:
                row.attempt_count = 1
                row.window_started_at = now
                row.locked_until = None
            else:
                row.attempt_count += 1
        if row.attempt_count >= max_attempts:
            row.locked_until = now + window
            should_raise_429 = True
    session.commit()
    if should_raise_429:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "RATE_LIMITED",
            "Too many failed login attempts. Please wait before trying again.",
            headers={"Retry-After": str(retry_after_seconds)},
        )


def _clear_rate_limit(session: Session, *, rate_keys: list[str]) -> None:
    rows = (
        session.execute(
            select(LoginRateLimit)
            .where(LoginRateLimit.rate_key.in_(rate_keys))
            .with_for_update()
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.attempt_count = 0
        row.locked_until = None


def create_auth_session(
    session: Session,
    *,
    account: Account,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[AuthSession, str, str]:
    """Create and persist a new server-side AuthSession returning `(row, raw_token, raw_csrf)`."""
    ts = now or utc_now()
    session_id = f"ses_{uuid4().hex[:20]}"
    raw_token = generate_random_token()
    raw_csrf = build_csrf_token(session_id, settings.session_secret)
    idle_exp = ts + timedelta(seconds=settings.session_idle_ttl_seconds)
    abs_exp = ts + timedelta(seconds=settings.session_absolute_ttl_seconds)
    if idle_exp > abs_exp:
        idle_exp = abs_exp

    auth_session = AuthSession(
        session_id=session_id,
        user_id=account.user_id,
        token_hash=sha256_hex(raw_token),
        csrf_token_hash=sha256_hex(raw_csrf),
        created_at=ts,
        last_active_at=ts,
        idle_expires_at=idle_exp,
        absolute_expires_at=abs_exp,
        revoked_at=None,
    )
    session.add(auth_session)
    session.flush()
    return auth_session, raw_token, raw_csrf


def login_with_password(
    session: Session,
    *,
    email: str,
    password: str,
    request: Request,
    settings: Settings,
) -> tuple[Account, AuthSession, str, str]:
    """Authenticate an active account, enforce rate limits, and issue a session."""
    normalized_email = normalize_email(email)
    client_ip = _extract_client_ip(request)
    rate_keys = [f"email:{normalized_email}", f"ip:{client_ip}"]
    now = utc_now()

    _check_rate_limit_locked(session, rate_keys=rate_keys, now=now, settings=settings)

    account = session.execute(
        select(Account).where(Account.email == normalized_email)
    ).scalar_one_or_none()

    if account is None:
        verify_password(password, None)
        _record_failed_login_attempt(
            session, rate_keys=rate_keys, now=now, settings=settings
        )
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_CREDENTIALS",
            "Invalid email or password.",
        )

    if account.status == "disabled":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "ACCOUNT_DISABLED",
            "This account has been disabled. Contact an administrator.",
        )
    if account.status == "pending_activation":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "ACCOUNT_PENDING_ACTIVATION",
            "This account is pending activation. Complete activation before signing in.",
        )

    if not verify_password(password, account.password_hash):
        _record_failed_login_attempt(
            session, rate_keys=rate_keys, now=now, settings=settings
        )
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_CREDENTIALS",
            "Invalid email or password.",
        )

    if account.password_hash and _PASSWORD_HASHER.check_needs_rehash(account.password_hash):
        account.password_hash = hash_password(password)

    _clear_rate_limit(session, rate_keys=rate_keys)
    auth_session, raw_token, raw_csrf = create_auth_session(
        session,
        account=account,
        settings=settings,
        now=now,
    )
    session.commit()
    return account, auth_session, raw_token, raw_csrf


def resolve_session_from_cookie(
    session: Session,
    *,
    raw_token: str | None,
    settings: Settings,
) -> tuple[Account, AuthSession]:
    """Validate an `auditra_session` token, enforce expiry/revocation, and slide idle TTL."""
    if not raw_token or not raw_token.strip():
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "UNAUTHENTICATED",
            "Authentication required.",
        )
    token_digest = sha256_hex(raw_token.strip())
    auth_session = session.execute(
        select(AuthSession)
        .where(AuthSession.token_hash == token_digest)
        .with_for_update()
    ).scalar_one_or_none()
    if auth_session is None:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "SESSION_EXPIRED",
            "Session is invalid or has expired.",
        )

    now = utc_now()
    if (
        auth_session.revoked_at is not None
        or _as_utc(auth_session.idle_expires_at) <= now
        or _as_utc(auth_session.absolute_expires_at) <= now
    ):
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "SESSION_EXPIRED",
            "Session has expired or been revoked.",
        )

    account = session.get(Account, auth_session.user_id)
    if account is None:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "SESSION_EXPIRED",
            "Session account is unavailable.",
        )
    if account.status == "disabled":
        revoke_all_user_sessions(session, user_id=account.user_id, now=now)
        session.commit()
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "ACCOUNT_DISABLED",
            "This account has been disabled.",
        )
    if account.status != "active":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "ACCOUNT_PENDING_ACTIVATION",
            "Account is not active.",
        )

    new_idle = now + timedelta(seconds=settings.session_idle_ttl_seconds)
    abs_exp = _as_utc(auth_session.absolute_expires_at)
    auth_session.last_active_at = now
    auth_session.idle_expires_at = new_idle if new_idle <= abs_exp else abs_exp
    session.commit()
    return account, auth_session


def revoke_all_user_sessions(
    session: Session,
    *,
    user_id: str,
    now: datetime | None = None,
) -> None:
    """Immediately revoke every active session belonging to `user_id`."""
    ts = now or utc_now()
    session.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=ts)
    )


def logout_session(session: Session, *, auth_session: AuthSession) -> None:
    """Revoke the active session row."""
    auth_session.revoked_at = utc_now()
    session.commit()


def change_account_password(
    session: Session,
    *,
    account: Account,
    current_password: str,
    new_password: str,
    settings: Settings,
) -> tuple[AuthSession, str, str]:
    """Verify current password, rotate password hash, revoke all prior sessions, and issue a new session."""
    if not verify_password(current_password, account.password_hash):
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_CREDENTIALS",
            "Current password is incorrect.",
        )
    validate_password_policy(new_password)
    if current_password == new_password:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "BAD_REQUEST",
            "New password must differ from the current password.",
        )
    now = utc_now()
    account.password_hash = hash_password(new_password)
    revoke_all_user_sessions(session, user_id=account.user_id, now=now)
    new_session, raw_token, raw_csrf = create_auth_session(
        session,
        account=account,
        settings=settings,
        now=now,
    )
    session.commit()
    return new_session, raw_token, raw_csrf


def issue_activation_token(
    session: Session,
    *,
    account: Account,
    created_by: str | None,
    settings: Settings,
    invalidate_existing: bool = True,
) -> tuple[ActivationToken, str, str]:
    """Create a single-use 48-hour activation token storing only its SHA-256 digest."""
    now = utc_now()
    if invalidate_existing:
        session.execute(
            update(ActivationToken)
            .where(
                ActivationToken.user_id == account.user_id,
                ActivationToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
    raw_token = generate_random_token()
    expires_at = now + timedelta(seconds=settings.activation_token_ttl_seconds)
    token_row = ActivationToken(
        token_id=f"act_{uuid4().hex[:16]}",
        user_id=account.user_id,
        token_hash=sha256_hex(raw_token),
        expires_at=expires_at,
        used_at=None,
        created_by=created_by,
        created_at=now,
    )
    session.add(token_row)
    session.flush()
    activation_url = f"{settings.frontend_base_url.rstrip('/')}/activate?token={raw_token}"
    return token_row, raw_token, activation_url


def validate_activation_token_readonly(
    session: Session,
    *,
    raw_token: str,
) -> tuple[ActivationToken, Account]:
    """Validate an activation token without consuming it."""
    cleaned = raw_token.strip()
    if not cleaned:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "TOKEN_INVALID",
            "Activation token is missing or invalid.",
        )
    token_row = session.execute(
        select(ActivationToken).where(ActivationToken.token_hash == sha256_hex(cleaned))
    ).scalar_one_or_none()
    if token_row is None:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "TOKEN_INVALID",
            "Activation token is invalid.",
        )
    if token_row.used_at is not None:
        raise ApiError(
            status.HTTP_410_GONE,
            "TOKEN_ALREADY_USED",
            "This activation link has already been used.",
        )
    if _as_utc(token_row.expires_at) <= utc_now():
        raise ApiError(
            status.HTTP_410_GONE,
            "TOKEN_EXPIRED",
            "This activation link has expired.",
        )
    account = session.get(Account, token_row.user_id)
    if account is None:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "TOKEN_INVALID",
            "Activation account does not exist.",
        )
    if account.status == "disabled":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "ACCOUNT_DISABLED",
            "This account has been disabled.",
        )
    return token_row, account


def activate_account_with_token(
    session: Session,
    *,
    raw_token: str,
    password: str,
) -> Account:
    """Atomically consume a single-use activation token and set Argon2id password."""
    cleaned = raw_token.strip()
    if not cleaned:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "TOKEN_INVALID",
            "Activation token is missing or invalid.",
        )
    validate_password_policy(password)
    now = utc_now()

    token_row = session.execute(
        select(ActivationToken)
        .where(ActivationToken.token_hash == sha256_hex(cleaned))
        .with_for_update()
    ).scalar_one_or_none()
    if token_row is None:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "TOKEN_INVALID",
            "Activation token is invalid.",
        )
    if token_row.used_at is not None:
        raise ApiError(
            status.HTTP_410_GONE,
            "TOKEN_ALREADY_USED",
            "This activation link has already been used.",
        )
    if _as_utc(token_row.expires_at) <= now:
        raise ApiError(
            status.HTTP_410_GONE,
            "TOKEN_EXPIRED",
            "This activation link has expired.",
        )

    account = session.execute(
        select(Account)
        .where(Account.user_id == token_row.user_id)
        .with_for_update()
    ).scalar_one_or_none()
    if account is None:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "TOKEN_INVALID",
            "Activation account does not exist.",
        )
    if account.status == "disabled":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "ACCOUNT_DISABLED",
            "This account has been disabled.",
        )

    token_row.used_at = now
    account.password_hash = hash_password(password)
    account.status = "active"
    account.disabled_at = None
    session.commit()
    return account
