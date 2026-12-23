"""Batch 3 tenant-isolated analytics REST API."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.dependencies import AuthenticatedContext, get_authenticated_context, get_db_session
from auditra.api.errors import ApiError
from auditra.models import Outlet
from auditra.services.analytics import (
    analytics_categories,
    analytics_corrective_actions,
    analytics_drilldown,
    analytics_overview,
    analytics_rankings,
    analytics_trends,
)
from auditra.services.batch3_common import resolve_caller_company_id

analytics_router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


def _scope_outlet_for_role(
    session: Session,
    auth: AuthenticatedContext,
    requested_outlet_id: str | None,
) -> str | None:
    if auth.account.role == "DEALER":
        dealer_outlet_id = session.execute(
            select(Outlet.outlet_id).where(Outlet.assigned_dealer_user_id == auth.account.user_id).limit(1)
        ).scalar_one_or_none()
        if not dealer_outlet_id:
            raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Dealer has no assigned outlet.")
        if requested_outlet_id and requested_outlet_id != dealer_outlet_id:
            raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Dealers may only query their own outlet analytics.")
        return dealer_outlet_id
    return requested_outlet_id


@analytics_router.get("/overview")
def get_overview(
    checklist_id: str | None = Query(default=None),
    checklist_version: str | None = Query(default=None),
    region: str | None = Query(default=None),
    outlet_id: str | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> dict[str, Any]:
    scoped_outlet = _scope_outlet_for_role(session, auth, outlet_id)
    company_id = resolve_caller_company_id(session, auth.account)
    return analytics_overview(
        session,
        company_id=company_id,
        checklist_id=checklist_id,
        checklist_version=checklist_version,
        region=region,
        outlet_id=scoped_outlet,
        start_date=start_date,
        end_date=end_date,
    )


@analytics_router.get("/categories")
def get_categories(
    checklist_id: str | None = Query(default=None),
    checklist_version: str | None = Query(default=None),
    region: str | None = Query(default=None),
    outlet_id: str | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> list[dict[str, Any]]:
    scoped_outlet = _scope_outlet_for_role(session, auth, outlet_id)
    company_id = resolve_caller_company_id(session, auth.account)
    return analytics_categories(
        session,
        company_id=company_id,
        checklist_id=checklist_id,
        checklist_version=checklist_version,
        region=region,
        outlet_id=scoped_outlet,
        start_date=start_date,
        end_date=end_date,
    )


@analytics_router.get("/trends")
def get_trends(
    checklist_id: str | None = Query(default=None),
    checklist_version: str | None = Query(default=None),
    region: str | None = Query(default=None),
    outlet_id: str | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> list[dict[str, Any]]:
    scoped_outlet = _scope_outlet_for_role(session, auth, outlet_id)
    company_id = resolve_caller_company_id(session, auth.account)
    return analytics_trends(
        session,
        company_id=company_id,
        checklist_id=checklist_id,
        checklist_version=checklist_version,
        region=region,
        outlet_id=scoped_outlet,
        start_date=start_date,
        end_date=end_date,
    )


@analytics_router.get("/rankings")
def get_rankings(
    checklist_id: str | None = Query(default=None),
    checklist_version: str | None = Query(default=None),
    region: str | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> dict[str, Any]:
    if auth.account.role == "DEALER":
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Outlets cannot view peer rankings.")
    company_id = resolve_caller_company_id(session, auth.account)
    return analytics_rankings(
        session,
        company_id=company_id,
        checklist_id=checklist_id,
        checklist_version=checklist_version,
        region=region,
        start_date=start_date,
        end_date=end_date,
    )


@analytics_router.get("/corrective-actions")
def get_corrective_actions(
    outlet_id: str | None = Query(default=None),
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> dict[str, Any]:
    scoped_outlet = _scope_outlet_for_role(session, auth, outlet_id)
    company_id = resolve_caller_company_id(session, auth.account)
    return analytics_corrective_actions(
        session, company_id=company_id, outlet_id=scoped_outlet
    )


@analytics_router.get("/drilldown")
def get_drilldown(
    checklist_id: str | None = Query(default=None),
    checklist_version: str | None = Query(default=None),
    region: str | None = Query(default=None),
    outlet_id: str | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> list[dict[str, Any]]:
    scoped_outlet = _scope_outlet_for_role(session, auth, outlet_id)
    company_id = resolve_caller_company_id(session, auth.account)
    return analytics_drilldown(
        session,
        company_id=company_id,
        checklist_id=checklist_id,
        checklist_version=checklist_version,
        region=region,
        outlet_id=scoped_outlet,
        start_date=start_date,
        end_date=end_date,
    )
