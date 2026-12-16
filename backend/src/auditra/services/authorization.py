"""Server-side RBAC authorization and restricted development-only identity resolution."""

from __future__ import annotations

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from auditra.api.errors import ApiError
from auditra.config import Settings
from auditra.models import Account, Audit, AuditRule, Evidence

DEVELOPMENT_USER_HEADER = "X-Auditra-User-Id"
_LOCAL_CLIENT_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def resolve_development_identity(request: Request, settings: Settings) -> str:
    """Resolve caller identity from the development-only header.

    Fails closed unless `environment == "development"` AND `allow_dev_header_auth == True`
    AND the request originates from a local client host without a session cookie.
    """
    if not settings.is_dev_header_auth_enabled():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication is not configured for this environment.",
        )

    if request.cookies.get("auditra_session"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Development identity headers cannot override an authenticated session.",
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


def load_audit_with_relations(session: Session, *, audit_id: str) -> Audit:
    """Load an audit and its core relational context or raise 404."""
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
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Audit not found.",
        )
    return audit


def authorize_audit_read(
    session: Session,
    *,
    audit_id: str,
    user_id: str,
    user_role: str | None = None,
) -> Audit:
    """Verify caller (`ADMIN`, assigned `AUDITOR`, or assigned outlet `DEALER`) can read the audit."""
    audit = load_audit_with_relations(session, audit_id=audit_id)

    effective_role = user_role
    if effective_role is None:
        account = session.get(Account, user_id)
        effective_role = account.role if account is not None else None

    if effective_role == "ADMIN":
        return audit

    if effective_role == "AUDITOR":
        if audit.assigned_auditor_user_id != user_id:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "Caller is not authorized to access this audit.",
            )
        return audit

    if effective_role == "DEALER":
        if audit.outlet.assigned_dealer_user_id != user_id:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "Caller is not authorized to access this audit.",
            )
        return audit

    allowed_users = {
        audit.outlet.assigned_dealer_user_id,
        audit.assigned_auditor_user_id,
    }
    if user_id not in allowed_users:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Caller is not authorized to access this audit.",
        )
    return audit


def authorize_evidence_upload(
    session: Session,
    *,
    audit_id: str,
    rule_id: str,
    user_id: str,
    user_role: str | None = None,
) -> tuple[Audit, AuditRule]:
    """Verify the audit-rule exists and the caller is the outlet's assigned DEALER."""
    audit = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=user_id,
        user_role=user_role,
    )
    if user_role is not None and user_role != "DEALER":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only the assigned outlet dealer may upload evidence.",
        )
    if user_id != audit.outlet.assigned_dealer_user_id:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only the assigned outlet dealer may upload evidence.",
        )

    audit_rule = next(
        (item for item in audit.audit_rules if item.rule_id == rule_id),
        None,
    )
    if audit_rule is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Audit rule not found.",
        )
    return audit, audit_rule


def authorize_evidence_read(
    session: Session,
    *,
    evidence_id: str,
    user_id: str,
    user_role: str | None = None,
) -> Evidence:
    """Load evidence metadata and verify caller RBAC authorization on its audit."""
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
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Evidence not found.",
        )

    audit = evidence.audit_rule.audit
    effective_role = user_role
    if effective_role is None:
        account = session.get(Account, user_id)
        effective_role = account.role if account is not None else None

    if effective_role == "ADMIN":
        return evidence
    if effective_role == "AUDITOR" and audit.assigned_auditor_user_id == user_id:
        return evidence
    if effective_role == "DEALER" and audit.outlet.assigned_dealer_user_id == user_id:
        return evidence

    if effective_role is None:
        allowed_users = {
            audit.outlet.assigned_dealer_user_id,
            audit.assigned_auditor_user_id,
        }
        if user_id in allowed_users:
            return evidence

    raise ApiError(
        status.HTTP_403_FORBIDDEN,
        "FORBIDDEN",
        "Caller is not authorized to access this evidence.",
    )


def authorize_finding_read(
    session: Session,
    *,
    audit_id: str,
    user_id: str,
    user_role: str | None = None,
) -> Audit:
    """Verify only ADMIN or assigned AUDITOR can inspect unapproved AI findings."""
    audit = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=user_id,
        user_role=user_role,
    )
    effective_role = user_role
    if effective_role is None:
        account = session.get(Account, user_id)
        effective_role = account.role if account is not None else None

    if effective_role == "DEALER" or (
        effective_role is None and user_id == audit.outlet.assigned_dealer_user_id
    ):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Dealers cannot access unapproved AI findings.",
        )
    if effective_role == "ADMIN":
        return audit
    if audit.assigned_auditor_user_id == user_id:
        return audit

    raise ApiError(
        status.HTTP_403_FORBIDDEN,
        "FORBIDDEN",
        "Caller is not authorized to access findings for this audit.",
    )
