"""Batch 2 session authentication, CSRF, password change, and activation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_request_settings,
    require_csrf_and_origin,
)
from auditra.config import Settings
from auditra.schemas.auth import (
    ActivateAccountRequest,
    ActivateAccountResponse,
    ActivationValidationResponse,
    AuthSessionResponse,
    ChangePasswordRequest,
    LoginRequest,
)
from auditra.services.auth import (
    PASSWORD_POLICY_DESCRIPTION,
    activate_account_with_token,
    build_account_dto,
    build_csrf_token,
    change_account_password,
    clear_auth_cookies,
    login_with_password,
    logout_session,
    set_auth_cookies,
    validate_activation_token_readonly,
    validate_trusted_origin,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/login", response_model=AuthSessionResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
) -> AuthSessionResponse:
    """Authenticate email + password, issue PostgreSQL session, and set auth cookies."""
    validate_trusted_origin(request, settings)
    account, _auth_session, raw_token, raw_csrf = login_with_password(
        session,
        email=payload.email,
        password=payload.password,
        request=request,
        settings=settings,
    )
    set_auth_cookies(
        response,
        request=request,
        settings=settings,
        raw_session_token=raw_token,
        raw_csrf_token=raw_csrf,
    )
    return AuthSessionResponse(
        account=build_account_dto(session, account),
        csrf_token=raw_csrf,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
) -> Response:
    """Revoke the current session and clear authentication cookies."""
    assert auth.auth_session is not None
    logout_session(session, auth_session=auth.auth_session)
    res = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_auth_cookies(res, request=request, settings=settings)
    return res


@router.get("/me", response_model=AuthSessionResponse)
def get_me(
    request: Request,
    response: Response,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
) -> AuthSessionResponse:
    """Restore current authenticated account and issue a fresh session-bound CSRF token."""
    assert auth.auth_session is not None
    # Re-issue a fresh session-bound CSRF token hash on /me so React memory can always recover cleanly.
    from auditra.services.auth import sha256_hex

    raw_csrf = build_csrf_token(auth.auth_session.session_id, settings.session_secret)
    auth.auth_session.csrf_token_hash = sha256_hex(raw_csrf)
    session.commit()

    from auditra.services.auth import CSRF_COOKIE_NAME, resolve_cookie_secure

    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=raw_csrf,
        max_age=settings.session_absolute_ttl_seconds,
        path="/",
        httponly=False,
        samesite="lax",
        secure=resolve_cookie_secure(request, settings),
    )
    return AuthSessionResponse(
        account=build_account_dto(session, auth.account),
        csrf_token=raw_csrf,
    )


@router.post("/change-password", response_model=AuthSessionResponse)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
) -> AuthSessionResponse:
    """Update password, revoke prior sessions, and rotate into a fresh active session."""
    _new_session, raw_token, raw_csrf = change_account_password(
        session,
        account=auth.account,
        current_password=payload.current_password,
        new_password=payload.new_password,
        settings=settings,
    )
    set_auth_cookies(
        response,
        request=request,
        settings=settings,
        raw_session_token=raw_token,
        raw_csrf_token=raw_csrf,
    )
    return AuthSessionResponse(
        account=build_account_dto(session, auth.account),
        csrf_token=raw_csrf,
    )


@router.get("/activate/validate", response_model=ActivationValidationResponse)
def validate_activation(
    token: str = Query(..., min_length=1, max_length=256),
    session: Session = Depends(get_db_session),
) -> ActivationValidationResponse:
    """Validate an activation token without consuming it."""
    token_row, account = validate_activation_token_readonly(
        session,
        raw_token=token,
    )
    return ActivationValidationResponse(
        valid=True,
        email=account.email,
        full_name=account.full_name,
        expires_at=token_row.expires_at,
        password_policy=PASSWORD_POLICY_DESCRIPTION,
    )


@router.post("/activate", response_model=ActivateAccountResponse)
def activate_account(
    payload: ActivateAccountRequest,
    request: Request,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
) -> ActivateAccountResponse:
    """Consume an activation token atomically and activate the account."""
    validate_trusted_origin(request, settings)
    activate_account_with_token(
        session,
        raw_token=payload.token,
        password=payload.password,
    )
    return ActivateAccountResponse(activated=True)
