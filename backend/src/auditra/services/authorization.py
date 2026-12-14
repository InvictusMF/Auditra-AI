"""Server-side authorization and development-only identity resolution."""

from __future__ import annotations

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from auditra.config import Settings
from auditra.models import Audit, AuditRule, Evidence

DEVELOPMENT_USER_HEADER = "X-Auditra-User-Id"
_LOCAL_CLIENT_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def resolve_development_identity(request: Request, settings: Settings) -> str:
    """Resolve caller identity from the development-only header.

    Outside `environment == "development"`, this fails closed with HTTP 401 so
    test and production environments cannot accept spoofed identity headers.
    """
    if settings.environment != "development":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication is not configured for this environment.",
        )

    client_host = request.client.host if request.client else None
    if client_host and client_host.startswith("::ffff:"):
        client_host = client_host[len("::ffff:") :]
    if client_host not in _LOCAL_CLIENT_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Development identity headers are restricted to local requests.",
        )

    raw_user_id = request.headers.get(DEVELOPMENT_USER_HEADER)
    if raw_user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Missing {DEVELOPMENT_USER_HEADER} header.",
        )

    user_id = raw_user_id.strip()
    if not user_id or len(user_id) > 64:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid {DEVELOPMENT_USER_HEADER} header.",
        )
    return user_id


def authorize_audit_read(session: Session, *, audit_id: str, user_id: str) -> Audit:
    """Load an audit and verify the caller is its assigned dealer or auditor."""
    stmt = (
        select(Audit)
        .options(
            joinedload(Audit.company),
            joinedload(Audit.outlet),
            joinedload(Audit.checklist),
            joinedload(Audit.audit_rules).joinedload(AuditRule.checklist_rule),
        )
        .where(Audit.audit_id == audit_id)
    )
    audit = session.execute(stmt).unique().scalar_one_or_none()
    if audit is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Audit not found.",
        )

    allowed_users = {
        audit.outlet.assigned_dealer_user_id,
        audit.assigned_auditor_user_id,
    }
    if user_id not in allowed_users:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to access this audit.",
        )
    return audit


def authorize_evidence_upload(
    session: Session,
    *,
    audit_id: str,
    rule_id: str,
    user_id: str,
) -> tuple[Audit, AuditRule]:
    """Verify the audit-rule exists and the caller is the outlet's assigned dealer."""
    audit = authorize_audit_read(session, audit_id=audit_id, user_id=user_id)
    if user_id != audit.outlet.assigned_dealer_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned outlet dealer may upload evidence.",
        )

    audit_rule = next(
        (item for item in audit.audit_rules if item.rule_id == rule_id),
        None,
    )
    if audit_rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Audit rule not found.",
        )
    return audit, audit_rule


def authorize_evidence_read(
    session: Session,
    *,
    evidence_id: str,
    user_id: str,
) -> Evidence:
    """Load evidence metadata and verify caller authorization on its audit."""
    stmt = (
        select(Evidence)
        .options(
            joinedload(Evidence.audit_rule)
            .joinedload(AuditRule.audit)
            .joinedload(Audit.outlet)
        )
        .where(Evidence.evidence_id == evidence_id)
    )
    evidence = session.execute(stmt).scalar_one_or_none()
    if evidence is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence not found.",
        )

    audit = evidence.audit_rule.audit
    allowed_users = {
        audit.outlet.assigned_dealer_user_id,
        audit.assigned_auditor_user_id,
    }
    if user_id not in allowed_users:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to access this evidence.",
        )
    return evidence
