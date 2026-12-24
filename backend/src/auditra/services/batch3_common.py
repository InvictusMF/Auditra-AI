"""Shared Batch 3 concurrency, strong ETag/If-Match, caller company resolution, and scoped idempotency helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any
from uuid import uuid4

from fastapi import Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from auditra.api.errors import ApiError
from auditra.models import Account, Audit, Company, IdempotencyRecord, Outlet

_STRONG_ETAG_RE = re.compile(r'^"([1-9]\d*)"$')
_DEFAULT_IDEMPOTENCY_TTL = timedelta(days=7)


def resolve_caller_company_id(session: Session, account: Account) -> str:
    """Resolve authoritative tenant company_id for an Account."""
    if getattr(account, "company_id", None):
        return str(account.company_id)
    if account.role == "DEALER":
        cid = session.execute(
            select(Outlet.company_id).where(Outlet.assigned_dealer_user_id == account.user_id).limit(1)
        ).scalar_one_or_none()
        if cid:
            return cid
    elif account.role == "AUDITOR":
        cid = session.execute(
            select(Audit.company_id).where(Audit.assigned_auditor_user_id == account.user_id).limit(1)
        ).scalar_one_or_none()
        if cid:
            return cid
    cid = session.execute(select(Company.company_id).order_by(Company.created_at.asc()).limit(1)).scalar_one_or_none()
    if cid:
        return cid
    raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "No company tenant configured.")


def format_strong_etag(revision: int) -> str:
    """Format an integer revision as a strong HTTP ETag (`\"<rev>\"`)."""
    if revision < 1:
        raise ValueError(f"Revision must be >= 1 for strong ETag, got {revision!r}")
    return f'"{revision}"'


def set_etag_header(response: Response, revision: int) -> str:
    """Set strong ETag header on a FastAPI response and return it."""
    etag = format_strong_etag(revision)
    response.headers["ETag"] = etag
    return etag


def parse_strong_if_match(header_value: str | None) -> int:
    """Parse mandatory strong ETag from `If-Match` or raise 422."""
    if header_value is None or not header_value.strip():
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "MISSING_IF_MATCH",
            "If-Match header with a strong revision ETag (e.g. \"1\") is required.",
        )
    raw = header_value.strip()
    if raw.startswith("W/") or raw == "*":
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_IF_MATCH",
            "Weak ETags and wildcard '*' are not accepted; provide a strong revision ETag.",
        )
    match = _STRONG_ETAG_RE.match(raw)
    if not match:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_IF_MATCH",
            "If-Match must be a quoted positive integer revision ETag such as \"1\".",
        )
    return int(match.group(1))


def verify_revision_precondition(expected_revision: int, actual_revision: int, *, resource: str = "resource") -> None:
    """Raise 412 PRECONDITION_FAILED when the caller's strong ETag revision is stale."""
    if expected_revision != actual_revision:
        raise ApiError(
            status.HTTP_412_PRECONDITION_FAILED,
            "PRECONDITION_FAILED",
            f"Stale revision for {resource}: expected {expected_revision}, current is {actual_revision}.",
            details={"expected_revision": expected_revision, "current_revision": actual_revision},
        )


def require_idempotency_key(header_value: str | None) -> str:
    """Validate required `Idempotency-Key` header or raise 422."""
    if header_value is None or not header_value.strip():
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "MISSING_IDEMPOTENCY_KEY",
            "Idempotency-Key header is required for this command.",
        )
    key = header_value.strip()
    if len(key) > 128:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_IDEMPOTENCY_KEY",
            "Idempotency-Key must be at most 128 characters.",
        )
    return key


def canonical_request_hash(payload: Any) -> str:
    """Compute SHA-256 over canonical JSON serialization of the logical request payload."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def lookup_idempotency_replay(
    session: Session,
    *,
    company_id: str,
    actor_user_id: str,
    endpoint_key: str,
    resource_id: str,
    idempotency_key: str,
    request_fingerprint: str,
    now: datetime | None = None,
) -> JSONResponse | None:
    """Check scoped idempotency store *before* checking `If-Match` staleness."""
    ts = now or datetime.now(timezone.utc)
    rec = session.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.company_id == company_id,
            IdempotencyRecord.actor_user_id == actor_user_id,
            IdempotencyRecord.endpoint_key == endpoint_key,
            IdempotencyRecord.resource_id == resource_id,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
    ).scalar_one_or_none()
    if rec is None:
        return None
    exp = rec.expires_at if rec.expires_at.tzinfo else rec.expires_at.replace(tzinfo=timezone.utc)
    if exp <= ts:
        session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.record_id == rec.record_id))
        session.flush()
        return None
    if rec.request_fingerprint != request_fingerprint:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "IDEMPOTENCY_CONFLICT",
            "Idempotency-Key has already been used with a different request payload.",
        )
    headers: dict[str, str] = {"X-Idempotent-Replay": "true"}
    if isinstance(rec.response_body, dict) and "revision" in rec.response_body:
        try:
            rev = int(rec.response_body["revision"])
            if rev >= 1:
                headers["ETag"] = format_strong_etag(rev)
        except (TypeError, ValueError):
            pass
    return JSONResponse(
        status_code=rec.response_status,
        content=rec.response_body,
        headers=headers,
    )


def save_idempotency_record(
    session: Session,
    *,
    company_id: str,
    actor_user_id: str,
    endpoint_key: str,
    resource_id: str,
    idempotency_key: str,
    request_fingerprint: str,
    response_status: int,
    response_body: dict[str, Any] | list[Any],
    ttl: timedelta = _DEFAULT_IDEMPOTENCY_TTL,
    now: datetime | None = None,
) -> IdempotencyRecord:
    """Persist the completed command receipt for future exact idempotent replay."""
    ts = now or datetime.now(timezone.utc)
    rec = IdempotencyRecord(
        record_id=f"idem_{uuid4().hex[:16]}",
        company_id=company_id,
        actor_user_id=actor_user_id,
        endpoint_key=endpoint_key,
        resource_id=resource_id,
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        response_status=response_status,
        response_body=response_body,
        expires_at=ts + ttl,
        created_at=ts,
    )
    session.add(rec)
    session.flush()
    return rec
