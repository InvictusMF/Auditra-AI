"""Administrative outlet CRUD and archival endpoints."""

from __future__ import annotations

import math
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_db_session,
    require_admin,
    require_admin_mutation,
)
from auditra.api.errors import ApiError
from auditra.models import Account, Audit, Company, Outlet
from auditra.schemas.admin import (
    ArchiveOutletRequest,
    CreateOutletRequest,
    OutletDto,
    OutletStatus,
    PaginatedResponse,
    UpdateOutletRequest,
)
from auditra.seed import CANONICAL_COMPANY_ID, CANONICAL_COMPANY_NAME

router = APIRouter(prefix="/api/v1/admin/outlets", tags=["admin-outlets"])


def _normalize_outlet_code(raw_code: str) -> str:
    cleaned = raw_code.strip().upper()
    if not cleaned:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Outlet code cannot be empty.",
        )
    return cleaned


def _validate_dealer_user(session: Session, dealer_user_id: str | None) -> str | None:
    if dealer_user_id is None or not dealer_user_id.strip():
        return None
    cleaned = dealer_user_id.strip()
    account = session.get(Account, cleaned)
    if account is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Assigned dealer account was not found.",
        )
    if account.role != "DEALER":
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Assigned account must have DEALER role.",
        )
    if account.status == "disabled":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "ACCOUNT_DISABLED",
            "Cannot assign a disabled dealer account to an outlet.",
        )
    return cleaned


def _ensure_default_company(session: Session) -> str:
    company = session.execute(select(Company).limit(1)).scalar_one_or_none()
    if company is not None:
        return company.company_id
    new_company = Company(
        company_id=CANONICAL_COMPANY_ID,
        name=CANONICAL_COMPANY_NAME,
    )
    session.add(new_company)
    session.flush()
    return new_company.company_id


def _build_outlet_dto(session: Session, outlet: Outlet) -> OutletDto:
    dealer_name: str | None = None
    dealer_email: str | None = None
    if outlet.assigned_dealer_user_id:
        dealer = session.get(Account, outlet.assigned_dealer_user_id)
        if dealer is not None:
            dealer_name = dealer.full_name
            dealer_email = dealer.email

    active_audit_count = (
        session.scalar(
            select(func.count())
            .select_from(Audit)
            .where(
                Audit.outlet_id == outlet.outlet_id,
                Audit.status != "review_completed",
            )
        )
        or 0
    )

    return OutletDto(
        outlet_id=outlet.outlet_id,
        company_id=outlet.company_id,
        code=outlet.code,
        name=outlet.name,
        city=outlet.city,
        region=outlet.region,
        status=outlet.status,  # type: ignore[arg-type]
        assigned_dealer_user_id=outlet.assigned_dealer_user_id,
        assigned_dealer_name=dealer_name,
        assigned_dealer_email=dealer_email,
        active_audit_count=active_audit_count,
        created_at=outlet.created_at,
        updated_at=outlet.updated_at,
    )


@router.get("", response_model=PaginatedResponse[OutletDto])
def list_outlets(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    search: str | None = Query(default=None, max_length=200),
    outlet_status: OutletStatus | None = Query(default=None, alias="status"),
    region: str | None = Query(default=None, max_length=128),
    _auth: AuthenticatedContext = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> PaginatedResponse[OutletDto]:
    """List outlets with pagination and search/status/region filters."""
    stmt = select(Outlet)
    count_stmt = select(func.count()).select_from(Outlet)

    if search and search.strip():
        pattern = f"%{search.strip().lower()}%"
        flt = or_(
            func.lower(Outlet.code).like(pattern),
            func.lower(Outlet.name).like(pattern),
            func.lower(Outlet.city).like(pattern),
        )
        stmt = stmt.where(flt)
        count_stmt = count_stmt.where(flt)
    if outlet_status is not None:
        stmt = stmt.where(Outlet.status == outlet_status)
        count_stmt = count_stmt.where(Outlet.status == outlet_status)
    if region and region.strip():
        reg_pattern = region.strip().lower()
        stmt = stmt.where(func.lower(func.coalesce(Outlet.region, "")) == reg_pattern)
        count_stmt = count_stmt.where(
            func.lower(func.coalesce(Outlet.region, "")) == reg_pattern
        )

    total = session.scalar(count_stmt) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    rows = (
        session.execute(
            stmt.order_by(Outlet.created_at.desc(), Outlet.outlet_id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return PaginatedResponse[OutletDto](
        items=[_build_outlet_dto(session, row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=OutletDto, status_code=status.HTTP_201_CREATED)
def create_outlet(
    payload: CreateOutletRequest,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> OutletDto:
    """Create an active electronics dealership outlet with unique uppercase code."""
    code = _normalize_outlet_code(payload.code)
    name = " ".join(payload.name.split())
    if not name:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Outlet name cannot be empty.",
        )

    dup = session.execute(select(Outlet).where(Outlet.code == code)).scalar_one_or_none()
    if dup is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "DUPLICATE_OUTLET_CODE",
            f"An outlet with code '{code}' already exists.",
        )

    dealer_id_raw = payload.assigned_dealer_user_id or payload.dealer_user_id
    dealer_id = _validate_dealer_user(session, dealer_id_raw)
    company_id = _ensure_default_company(session)

    outlet = Outlet(
        outlet_id=f"outlet_{uuid4().hex[:12]}",
        company_id=company_id,
        code=code,
        name=name,
        city=(payload.city or "").strip() or "Unspecified",
        region=payload.region.strip() if payload.region and payload.region.strip() else None,
        status="active",
        assigned_dealer_user_id=dealer_id,
    )
    session.add(outlet)
    session.commit()
    session.refresh(outlet)
    return _build_outlet_dto(session, outlet)


@router.get("/{outlet_id}", response_model=OutletDto)
def get_outlet(
    outlet_id: str,
    _auth: AuthenticatedContext = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> OutletDto:
    """Inspect a single outlet."""
    outlet = session.get(Outlet, outlet_id)
    if outlet is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Outlet not found.")
    return _build_outlet_dto(session, outlet)


@router.patch("/{outlet_id}", response_model=OutletDto)
def update_outlet(
    outlet_id: str,
    payload: UpdateOutletRequest,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> OutletDto:
    """Update outlet metadata or dealer assignment."""
    outlet = session.get(Outlet, outlet_id)
    if outlet is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Outlet not found.")

    if payload.code is not None:
        new_code = _normalize_outlet_code(payload.code)
        dup = session.execute(
            select(Outlet).where(Outlet.code == new_code, Outlet.outlet_id != outlet_id)
        ).scalar_one_or_none()
        if dup is not None:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "DUPLICATE_OUTLET_CODE",
                f"An outlet with code '{new_code}' already exists.",
            )
        outlet.code = new_code

    if payload.name is not None:
        cleaned_name = " ".join(payload.name.split())
        if not cleaned_name:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "Outlet name cannot be empty.",
            )
        outlet.name = cleaned_name

    if "city" in payload.model_fields_set and payload.city is not None:
        outlet.city = payload.city.strip() or outlet.city

    if "region" in payload.model_fields_set:
        outlet.region = (
            payload.region.strip() if payload.region and payload.region.strip() else None
        )

    if (
        "assigned_dealer_user_id" in payload.model_fields_set
        or "dealer_user_id" in payload.model_fields_set
    ):
        raw_dealer = (
            payload.assigned_dealer_user_id
            if "assigned_dealer_user_id" in payload.model_fields_set
            else payload.dealer_user_id
        )
        outlet.assigned_dealer_user_id = _validate_dealer_user(session, raw_dealer)

    session.commit()
    session.refresh(outlet)
    return _build_outlet_dto(session, outlet)


@router.post("/{outlet_id}/archive", response_model=OutletDto)
def archive_outlet(
    outlet_id: str,
    payload: ArchiveOutletRequest | None = None,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> OutletDto:
    """Archive an outlet only when zero incomplete audits remain."""
    del payload
    outlet = session.execute(
        select(Outlet)
        .where(Outlet.outlet_id == outlet_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if outlet is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Outlet not found.")

    incomplete_count = (
        session.scalar(
            select(func.count())
            .select_from(Audit)
            .where(
                Audit.outlet_id == outlet_id,
                Audit.status.notin_(("review_completed", "closed", "superseded")),
            )
        )
        or 0
    )
    if incomplete_count > 0:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "OUTLET_HAS_ACTIVE_WORK",
            "Outlet cannot be archived while audits remain incomplete.",
        )

    outlet.status = "archived"
    session.commit()
    session.refresh(outlet)
    return _build_outlet_dto(session, outlet)
