"""Private evidence binary retrieval endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    get_current_user_id,
    get_db_session,
    get_evidence_storage,
)
from auditra.services.authorization import authorize_evidence_read
from auditra.services.storage import EvidenceStorage, StorageError

router = APIRouter(prefix="/api/v1/evidence", tags=["evidence"])


@router.get("/{evidence_id}/file")
def get_private_evidence_file(
    evidence_id: str,
    user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
    storage: EvidenceStorage = Depends(get_evidence_storage),
) -> FileResponse:
    """Stream an original privately stored evidence image to an authorized caller."""
    evidence = authorize_evidence_read(
        session,
        evidence_id=evidence_id,
        user_id=user_id,
    )

    try:
        file_path = storage.get_existing_file_path(evidence.storage_key)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored evidence file is unavailable.",
        ) from exc

    return FileResponse(
        path=file_path,
        media_type=evidence.media_type,
        headers={
            "Cache-Control": "private, no-store",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )
