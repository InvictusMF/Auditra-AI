"""Administrative overview and account provisioning/lifecycle endpoints."""

from __future__ import annotations

import math
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_db_session,
    get_request_settings,
    require_admin,
    require_admin_mutation,
)
from auditra.api.errors import ApiError
from auditra.config import Settings
from auditra.models import Account, Audit, AuditEvent, Outlet
from auditra.schemas.admin import (
    AdminOverviewResponse,
    AuditEventDto,
    CreateAccountRequest,
    PaginatedResponse,
    ProvisionedAccountResponse,
    ReissueActivationResponse,
    UpdateAccountRequest,
)
from auditra.schemas.auth import AccountRole, AccountStatus, AuthAccountDto
from auditra.services.audit_lifecycle import build_audit_event_dto, compute_is_overdue
from auditra.services.auth import (
    build_account_dto,
    issue_activation_token,
    normalize_email,
    revoke_all_user_sessions,
    utc_now,
)

router = APIRouter(prefix="/api/v1/admin", tags=["admin-accounts"])


@router.get("/overview", response_model=AdminOverviewResponse)
def get_admin_overview(
    _auth: AuthenticatedContext = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AdminOverviewResponse:
    """Return real operational counts and recent chronological activity."""
    total_outlets = (
        session.scalar(
            select(func.count()).select_from(Outlet).where(Outlet.status == "active")
        )
        or 0
    )
    audits = session.execute(select(Audit)).scalars().all()
    total_assigned_audits = len(audits)
    pending_submissions = sum(
        1 for a in audits if a.status in {"assigned", "in_progress", "retake_requested"}
    )
    awaiting_review = sum(
        1 for a in audits if a.status in {"submitted", "in_review", "resubmitted"}
    )
    now = utc_now()
    overdue_audits = sum(1 for a in audits if compute_is_overdue(a, now=now))

    recent_events = (
        session.execute(
            select(AuditEvent).order_by(AuditEvent.created_at.desc()).limit(15)
        )
        .scalars()
        .all()
    )
    actor_ids = {ev.actor_user_id for ev in recent_events if ev.actor_user_id}
    actor_names: dict[str, str] = {}
    if actor_ids:
        for acct in session.execute(select(Account).where(Account.user_id.in_(actor_ids))).scalars():
            actor_names[acct.user_id] = acct.full_name

    activity: list[AuditEventDto] = [
        build_audit_event_dto(ev, actor_names=actor_names) for ev in recent_events
    ]
    return AdminOverviewResponse(
        total_outlets=total_outlets,
        total_assigned_audits=total_assigned_audits,
        pending_submissions=pending_submissions,
        awaiting_review=awaiting_review,
        overdue_audits=overdue_audits,
        recent_activity=activity,
    )


@router.get("/accounts", response_model=PaginatedResponse[AuthAccountDto])
def list_accounts(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    search: str | None = Query(default=None, max_length=200),
    role: AccountRole | None = Query(default=None),
    account_status: AccountStatus | None = Query(default=None, alias="status"),
    _auth: AuthenticatedContext = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> PaginatedResponse[AuthAccountDto]:
    """List provisioned accounts with search, role, and status filters."""
    stmt = select(Account)
    count_stmt = select(func.count()).select_from(Account)

    if search and search.strip():
        pattern = f"%{search.strip().lower()}%"
        flt = or_(
            func.lower(Account.email).like(pattern),
            func.lower(Account.full_name).like(pattern),
        )
        stmt = stmt.where(flt)
        count_stmt = count_stmt.where(flt)
    if role is not None:
        stmt = stmt.where(Account.role == role)
        count_stmt = count_stmt.where(Account.role == role)
    if account_status is not None:
        stmt = stmt.where(Account.status == account_status)
        count_stmt = count_stmt.where(Account.status == account_status)

    total = session.scalar(count_stmt) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    rows = (
        session.execute(
            stmt.order_by(Account.created_at.desc(), Account.user_id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return PaginatedResponse[AuthAccountDto](
        items=[build_account_dto(session, row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def _assign_dealer_to_outlet(
    session: Session,
    *,
    dealer_user_id: str,
    outlet_id: str | None,
) -> None:
    if outlet_id is None:
        return
    outlet = session.get(Outlet, outlet_id)
    if outlet is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Assigned outlet was not found.",
        )
    if outlet.status == "archived":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Cannot assign a dealer to an archived outlet.",
        )
    outlet.assigned_dealer_user_id = dealer_user_id


@router.post(
    "/accounts",
    response_model=ProvisionedAccountResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_account(
    payload: CreateAccountRequest,
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
) -> ProvisionedAccountResponse:
    """Provision a new `pending_activation` account and emit a 48h single-use activation link."""
    normalized_email = normalize_email(payload.email)
    cleaned_name = " ".join(payload.full_name.split())
    if not cleaned_name:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Full name cannot be empty.",
        )
    if payload.outlet_id is not None and payload.role != "DEALER":
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Only DEALER accounts may be linked to an outlet.",
        )

    existing = session.execute(
        select(Account).where(Account.email == normalized_email)
    ).scalar_one_or_none()
    if existing is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "DUPLICATE_EMAIL",
            "An account with this email address already exists.",
        )

    prefix = {"ADMIN": "usr_admin", "AUDITOR": "usr_auditor", "DEALER": "usr_dealer"}[
        payload.role
    ]
    account = Account(
        user_id=f"{prefix}_{uuid4().hex[:12]}",
        email=normalized_email,
        full_name=cleaned_name,
        role=payload.role,
        status="pending_activation",
        password_hash=None,
    )
    session.add(account)
    session.flush()

    if payload.role == "DEALER" and payload.outlet_id:
        _assign_dealer_to_outlet(
            session,
            dealer_user_id=account.user_id,
            outlet_id=payload.outlet_id,
        )

    token_row, _raw_token, activation_url = issue_activation_token(
        session,
        account=account,
        created_by=auth.account.user_id,
        settings=settings,
        invalidate_existing=False,
    )
    session.commit()
    session.refresh(account)
    return ProvisionedAccountResponse(
        account=build_account_dto(session, account),
        activation_url=activation_url,
        expires_at=token_row.expires_at,
    )


@router.get("/accounts/{user_id}", response_model=AuthAccountDto)
def get_account(
    user_id: str,
    _auth: AuthenticatedContext = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> AuthAccountDto:
    """Inspect a single account by `user_id`."""
    account = session.get(Account, user_id)
    if account is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Account not found.")
    return build_account_dto(session, account)


@router.patch("/accounts/{user_id}", response_model=AuthAccountDto)
def update_account(
    user_id: str,
    payload: UpdateAccountRequest,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> AuthAccountDto:
    """Update account full name or dealer outlet linkage."""
    account = session.get(Account, user_id)
    if account is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Account not found.")

    if payload.full_name is not None:
        cleaned = " ".join(payload.full_name.split())
        if not cleaned:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "Full name cannot be empty.",
            )
        account.full_name = cleaned

    if "outlet_id" in payload.model_fields_set:
        if payload.outlet_id is not None and account.role != "DEALER":
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "Only DEALER accounts may be assigned to an outlet.",
            )
        if account.role == "DEALER":
            current_outlets = (
                session.execute(
                    select(Outlet).where(Outlet.assigned_dealer_user_id == account.user_id)
                )
                .scalars()
                .all()
            )
            for out in current_outlets:
                if out.outlet_id != payload.outlet_id:
                    out.assigned_dealer_user_id = None
            if payload.outlet_id is not None:
                _assign_dealer_to_outlet(
                    session,
                    dealer_user_id=account.user_id,
                    outlet_id=payload.outlet_id,
                )

    session.commit()
    session.refresh(account)
    return build_account_dto(session, account)


@router.post("/accounts/{user_id}/disable", response_model=AuthAccountDto)
def disable_account(
    user_id: str,
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> AuthAccountDto:
    """Disable an account and immediately revoke all active sessions."""
    account = session.get(Account, user_id)
    if account is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Account not found.")
    if account.user_id == auth.account.user_id:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Administrators cannot disable their own active account.",
        )

    now = utc_now()
    account.status = "disabled"
    account.disabled_at = now
    revoke_all_user_sessions(session, user_id=account.user_id, now=now)
    session.commit()
    session.refresh(account)
    return build_account_dto(session, account)


@router.post("/accounts/{user_id}/enable", response_model=AuthAccountDto)
def enable_account(
    user_id: str,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> AuthAccountDto:
    """Re-enable a disabled account back to active (or pending_activation if unactivated)."""
    account = session.get(Account, user_id)
    if account is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Account not found.")

    account.status = "active" if account.password_hash else "pending_activation"
    account.disabled_at = None
    session.commit()
    session.refresh(account)
    return build_account_dto(session, account)


@router.post(
    "/accounts/{user_id}/reissue-activation",
    response_model=ReissueActivationResponse,
)
def reissue_activation(
    user_id: str,
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
) -> ReissueActivationResponse:
    """Invalidate prior unused activation tokens and issue a fresh 48-hour link."""
    account = session.get(Account, user_id)
    if account is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Account not found.")
    if account.status == "disabled":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "ACCOUNT_DISABLED",
            "Cannot reissue activation for a disabled account.",
        )
    if account.status == "active":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Account is already active.",
        )

    token_row, _raw, activation_url = issue_activation_token(
        session,
        account=account,
        created_by=auth.account.user_id,
        settings=settings,
        invalidate_existing=True,
    )
    session.commit()
    return ReissueActivationResponse(
        activation_url=activation_url,
        expires_at=token_row.expires_at,
    )
