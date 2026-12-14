"""Response schemas matching the Batch 1 uploaded-evidence contract."""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, field_serializer

from auditra.vision.contracts import AllowedMediaType, ProcessingStatus


class UploadedEvidenceResponse(BaseModel):
    """Batch 1 upload receipt matching `uploaded-evidence.json`."""

    evidence_id: str
    audit_id: str
    rule_id: str
    uploaded_by: str
    media_type: AllowedMediaType
    byte_size: int
    private_url: str
    processing_status: ProcessingStatus
    uploaded_at: datetime

    @field_serializer("uploaded_at")
    def _serialize_uploaded_at(self, value: datetime) -> str:
        utc_value = (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
        return utc_value.isoformat().replace("+00:00", "Z")
