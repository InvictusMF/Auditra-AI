"""PDF compliance report generation, retry, and streaming download APIs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_storage_backend,
    require_csrf_and_origin,
)
from auditra.api.errors import ApiError
from auditra.models import ReportSnapshot
from auditra.schemas.batch3 import GenerateReportRequest, ReportSnapshotDto
from auditra.services.authorization import authorize_audit_read
from auditra.services.pdf_reports import generate_or_get_report_snapshot
from auditra.services.storage import StorageBackend, StorageError

reports_router = APIRouter(prefix="/api/v1", tags=["reports"])


def _to_report_dto(r: ReportSnapshot) -> ReportSnapshotDto:
    rev = 1
    if r.snapshot_ref.startswith("rev:"):
        try:
            rev = int(r.snapshot_ref.split(":", 1)[1])
        except ValueError:
            rev = 1
    return ReportSnapshotDto(
        report_id=r.report_id,
        audit_id=r.audit_id,
        stage=r.report_type,  # type: ignore[arg-type]
        audience=r.audience,  # type: ignore[arg-type]
        audit_revision=rev,
        status=r.status,
        sha256_hex=r.sha256_hex,
        byte_size=r.byte_size,
        failure_code=r.error_code,
        generated_at=r.completed_at,
        created_at=r.created_at,
        download_url=f"/api/v1/reports/{r.report_id}/download",
    )


@reports_router.post(
    "/audits/{audit_id}/reports",
    response_model=ReportSnapshotDto,
    status_code=status.HTTP_201_CREATED,
)
def create_audit_report(
    audit_id: str,
    payload: GenerateReportRequest,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> ReportSnapshotDto:
    """Generate or retrieve immutable audit compliance PDF snapshot."""
    audit = authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    if auth.account.role == "DEALER" and payload.audience != "dealer":
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Dealers cannot generate internal audience reports.")
    report = generate_or_get_report_snapshot(
        session,
        audit=audit,
        stage=payload.stage,
        audience=payload.audience,
        actor_user_id=auth.account.user_id,
        storage=storage,
    )
    session.commit()
    return _to_report_dto(report)


@reports_router.get("/audits/{audit_id}/reports", response_model=list[ReportSnapshotDto])
def list_audit_reports(
    audit_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> list[ReportSnapshotDto]:
    """List role-filtered persisted report snapshots for an audit."""
    authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    stmt = select(ReportSnapshot).where(ReportSnapshot.audit_id == audit_id)
    if auth.account.role == "DEALER":
        stmt = stmt.where(ReportSnapshot.audience == "dealer")
    rows = session.execute(stmt.order_by(ReportSnapshot.created_at.desc())).scalars().all()
    return [_to_report_dto(r) for r in rows]


@reports_router.get("/reports/{report_id}", response_model=ReportSnapshotDto)
def get_report_detail(
    report_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> ReportSnapshotDto:
    """Retrieve a single report snapshot metadata record with audience isolation."""
    report = session.get(ReportSnapshot, report_id)
    if report is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Report not found.")
    authorize_audit_read(
        session, audit_id=report.audit_id, user_id=auth.account.user_id, user_role=auth.account.role
    )
    if auth.account.role == "DEALER" and report.audience != "dealer":
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Dealers cannot access internal audience reports.")
    return _to_report_dto(report)


@reports_router.post("/reports/{report_id}/retry", response_model=ReportSnapshotDto)
def retry_failed_report(
    report_id: str,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> ReportSnapshotDto:
    """Retry PDF generation for a failed report snapshot."""
    report = session.execute(
        select(ReportSnapshot).where(ReportSnapshot.report_id == report_id).with_for_update()
    ).scalar_one_or_none()
    if report is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Report not found.")
    audit = authorize_audit_read(
        session, audit_id=report.audit_id, user_id=auth.account.user_id, user_role=auth.account.role
    )
    if auth.account.role == "DEALER" and report.audience != "dealer":
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Access denied.")
    if report.status != "failed":
        raise ApiError(status.HTTP_409_CONFLICT, "CONFLICT", "Only failed reports may be retried.")
    retried = generate_or_get_report_snapshot(
        session,
        audit=audit,
        stage=report.report_type,
        audience=report.audience,
        actor_user_id=auth.account.user_id,
        storage=storage,
    )
    session.commit()
    return _to_report_dto(retried)


@reports_router.get("/reports/{report_id}/download")
def download_report_pdf(
    report_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> Response:
    """Stream private immutable PDF bytes with audience isolation and SHA-256 verification."""
    report = session.get(ReportSnapshot, report_id)
    if report is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Report not found.")
    authorize_audit_read(
        session, audit_id=report.audit_id, user_id=auth.account.user_id, user_role=auth.account.role
    )
    if auth.account.role == "DEALER" and report.audience != "dealer":
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Dealers cannot access internal audience reports.")
    if report.status != "ready" or not report.storage_key:
        raise ApiError(status.HTTP_409_CONFLICT, "REPORT_NOT_READY", f"Report status is '{report.status}'.")
    try:
        pdf_bytes = storage.get_bytes(report.storage_key, expected_sha256=report.sha256_hex)
    except StorageError as exc:
        raise ApiError(status.HTTP_500_INTERNAL_SERVER_ERROR, "INTERNAL_ERROR", "Stored report unavailable.") from exc
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{report.report_id}.pdf"',
            "X-Content-Type-Options": "nosniff",
        },
    )
