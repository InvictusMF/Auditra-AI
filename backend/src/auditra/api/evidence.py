"""Private evidence binary retrieval endpoint supporting local and S3-compatible storage."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_db_session,
    get_legacy_or_session_context,
    get_storage_backend,
)
from auditra.api.errors import ApiError
from auditra.services.authorization import authorize_evidence_read
from auditra.services.storage import StorageBackend, StorageError

router = APIRouter(prefix="/api/v1/evidence", tags=["evidence"])


@router.get("/{evidence_id}/file")
def get_private_evidence_file(
    evidence_id: str,
    auth: AuthenticatedContext = Depends(get_legacy_or_session_context),
    session: Session = Depends(get_db_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> Response:
    """Stream an original privately stored evidence image (JPEG/PNG/legacy WebP) to an authorized caller."""
    evidence = authorize_evidence_read(
        session,
        evidence_id=evidence_id,
        user_id=auth.account.user_id,
        user_role=None if auth.is_legacy_override else auth.account.role,
    )

    try:
        data = storage.get_bytes(
            evidence.storage_key,
            expected_sha256=evidence.sha256_hex,
        )
    except StorageError as exc:
        raise ApiError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "Stored evidence file is unavailable.",
        ) from exc

    return Response(
        content=data,
        media_type=evidence.media_type,
        headers={
            "Cache-Control": "private, no-store",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )
