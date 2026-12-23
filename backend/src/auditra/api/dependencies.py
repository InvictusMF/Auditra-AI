"""FastAPI dependencies for settings, database sessions, storage, authentication, and RBAC."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Depends, Request, status
from sqlalchemy.orm import Session, sessionmaker

from auditra.api.errors import ApiError
from auditra.config import Settings, get_settings
from auditra.models import Account, AuthSession
from auditra.services.analysis import AnalysisDispatcher
from auditra.services.auth import (
    SESSION_COOKIE_NAME,
    resolve_session_from_cookie,
    validate_trusted_origin,
    verify_csrf_token,
)
from auditra.services.authorization import (
    DEVELOPMENT_USER_HEADER,
    resolve_development_identity,
)
from auditra.services.storage import EvidenceStorage, StorageBackend, build_storage_backend


@dataclass(frozen=True, slots=True)
class AuthenticatedContext:
    """Authenticated caller identity, session (when cookie-backed), and auth mode."""

    account: Account
    auth_session: AuthSession | None
    is_legacy_override: bool = False


def get_request_settings(request: Request) -> Settings:
    """Return the Settings instance attached to the active FastAPI app."""
    app_settings = getattr(request.app.state, "settings", None)
    if isinstance(app_settings, Settings):
        return app_settings
    return get_settings()


def get_db_session(request: Request) -> Iterator[Session]:
    """Provide a per-request SQLAlchemy session with reliable rollback/close."""
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    session = session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_current_user_id(
    request: Request,
    settings: Settings = Depends(get_request_settings),
    session: Session = Depends(get_db_session),
) -> str:
    """Resolve authenticated user_id (session cookie first, or explicitly opted-in dev header)."""
    raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if raw_cookie:
        # Reject attempts to combine a session cookie with an arbitrary identity header.
        if request.headers.get(DEVELOPMENT_USER_HEADER) is not None:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "Development identity headers cannot be combined with session authentication.",
            )
        account, _auth_session = resolve_session_from_cookie(
            session,
            raw_token=raw_cookie,
            settings=settings,
        )
        return account.user_id

    return resolve_development_identity(request, settings)


def get_authenticated_context(
    request: Request,
    settings: Settings = Depends(get_request_settings),
    session: Session = Depends(get_db_session),
) -> AuthenticatedContext:
    """Require an active cookie-backed session for all Batch 2 endpoints."""
    raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if request.headers.get(DEVELOPMENT_USER_HEADER) is not None and raw_cookie:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Development identity headers cannot be combined with session authentication.",
        )
    account, auth_session = resolve_session_from_cookie(
        session,
        raw_token=raw_cookie,
        settings=settings,
    )
    return AuthenticatedContext(account=account, auth_session=auth_session)


def get_legacy_or_session_context(
    request: Request,
    settings: Settings = Depends(get_request_settings),
    session: Session = Depends(get_db_session),
) -> AuthenticatedContext:
    """Resolve session cookie or legacy Batch 1 `get_current_user_id` test override / dev opt-in."""
    raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if raw_cookie:
        if request.headers.get(DEVELOPMENT_USER_HEADER) is not None:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "Development identity headers cannot be combined with session authentication.",
            )
        account, auth_session = resolve_session_from_cookie(
            session,
            raw_token=raw_cookie,
            settings=settings,
        )
        return AuthenticatedContext(account=account, auth_session=auth_session)

    override = request.app.dependency_overrides.get(get_current_user_id)
    if override is not None:
        user_id = override()
        account = session.get(Account, user_id)
        if account is None:
            account = Account(
                user_id=user_id,
                email=f"{user_id}@legacy-test.invalid",
                full_name=user_id,
                role="DEALER",
                status="active",
            )
        return AuthenticatedContext(account=account, auth_session=None, is_legacy_override=True)

    user_id = resolve_development_identity(request, settings)
    account = session.get(Account, user_id)
    if account is None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Caller is not authorized.",
        )
    return AuthenticatedContext(account=account, auth_session=None, is_legacy_override=True)


def require_csrf_and_origin(
    request: Request,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    settings: Settings = Depends(get_request_settings),
) -> AuthenticatedContext:
    """Enforce trusted Origin and session-bound HMAC CSRF token on Batch 2 mutations."""
    validate_trusted_origin(request, settings)
    if auth.auth_session is None:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "UNAUTHENTICATED",
            "Authenticated session required.",
        )
    presented_csrf = request.headers.get("x-csrf-token")
    if not verify_csrf_token(
        presented_token=presented_csrf,
        session=auth.auth_session,
        session_secret=settings.session_secret,
    ):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "CSRF_INVALID",
            "Missing or invalid CSRF verification token.",
        )
    return auth


def require_admin(
    auth: AuthenticatedContext = Depends(get_authenticated_context),
) -> AuthenticatedContext:
    """Require an active ADMIN session for read requests."""
    if auth.account.role != "ADMIN":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Administrator privileges are required.",
        )
    return auth


def require_admin_mutation(
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
) -> AuthenticatedContext:
    """Require an active ADMIN session with CSRF + Origin validation for mutations."""
    if auth.account.role != "ADMIN":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Administrator privileges are required.",
        )
    return auth


def require_auditor_or_admin_mutation(
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
) -> AuthenticatedContext:
    """Require an active AUDITOR or ADMIN session with CSRF + Origin validation."""
    if auth.account.role not in {"AUDITOR", "ADMIN"}:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Auditor or administrator privileges are required.",
        )
    return auth


def get_storage_backend(
    request: Request,
    settings: Settings = Depends(get_request_settings),
) -> StorageBackend:
    """Return configured durable private storage backend (or legacy test / app-state override)."""
    legacy_override = request.app.dependency_overrides.get(get_evidence_storage)
    if legacy_override is not None:
        return legacy_override()
    override = getattr(request.app.state, "storage_backend", None)
    if override is not None:
        return override
    return build_storage_backend(settings)


def get_evidence_storage(
    settings: Settings = Depends(get_request_settings),
) -> EvidenceStorage:
    """Construct local private evidence storage service (Batch 1 compatibility)."""
    return EvidenceStorage(settings.resolve_evidence_storage_dir())


def get_analysis_dispatcher(request: Request) -> AnalysisDispatcher:
    """Return the application's background analysis dispatcher."""
    return request.app.state.analysis_dispatcher
