"""Runtime evidence privacy pipeline: EXIF/GPS stripping, consent gating, and derived redaction."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from io import BytesIO
from uuid import uuid4

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.models import Evidence, EvidenceDerivation, PrivacyConsent
from auditra.services.storage import StorageBackend

_EXIF_ORIENTATION_TAG = 0x0112


@dataclass(frozen=True, slots=True)
class PrivacyDerivationResult:
    privacy_disposition: str
    derived_storage_key: str | None
    derived_sha256_hex: str | None
    exif_orientation: int | None
    exif_stripped: bool


def get_audit_consent_status(session: Session, *, audit_id: str) -> str:
    """Return 'absent', 'granted', or 'withdrawn' from the latest PrivacyConsent row."""
    latest = session.execute(
        select(PrivacyConsent)
        .where(PrivacyConsent.audit_id == audit_id)
        .order_by(PrivacyConsent.created_at.desc(), PrivacyConsent.consent_id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest is None:
        return "absent"
    if latest.withdrawn_at is not None or not latest.external_processing_consented:
        return "withdrawn"
    return "granted"


def strip_exif_and_create_derived_jpeg(image_bytes: bytes) -> tuple[bytes, int | None, int, int]:
    """Read EXIF orientation, auto-orient pixels upright, strip all EXIF/GPS metadata, and re-encode JPEG."""
    exif_orientation: int | None = None
    with BytesIO(image_bytes) as stream:
        with Image.open(stream) as img:
            try:
                exif = img.getexif()
                if exif and _EXIF_ORIENTATION_TAG in exif:
                    exif_orientation = int(exif[_EXIF_ORIENTATION_TAG])
            except Exception:
                exif_orientation = None

            oriented = ImageOps.exif_transpose(img)
            rgb = oriented.convert("RGB")
            width, height = rgb.size
            out_buf = BytesIO()
            rgb.save(out_buf, format="JPEG", quality=92, optimize=True)
            return out_buf.getvalue(), exif_orientation, width, height


def process_evidence_privacy_derivation(
    session: Session,
    *,
    evidence: Evidence,
    raw_bytes: bytes,
    storage: StorageBackend,
    uncertain_masking: bool = False,
    insufficient_clearance: bool = False,
) -> PrivacyDerivationResult:
    """Create EXIF-stripped privacy derivation if consent is granted; otherwise record privacy disposition."""
    derived_bytes, orientation, width, height = strip_exif_and_create_derived_jpeg(raw_bytes)
    evidence.exif_orientation = orientation
    evidence.width = width
    evidence.height = height

    latest_consent = session.execute(
        select(PrivacyConsent)
        .where(PrivacyConsent.audit_id == evidence.audit_id)
        .order_by(PrivacyConsent.created_at.desc(), PrivacyConsent.consent_id.desc())
        .limit(1)
    ).scalar_one_or_none()

    if latest_consent is None:
        disposition = "blocked_consent_absent"
    elif latest_consent.withdrawn_at is not None or not latest_consent.external_processing_consented:
        disposition = "blocked_consent_withdrawn"
    elif insufficient_clearance:
        disposition = "blocked_insufficient_clearance"
    elif uncertain_masking:
        disposition = "blocked_uncertain_masking"
    else:
        disposition = "cleared"

    derived_sha = hashlib.sha256(derived_bytes).hexdigest()
    derived_key = f"priv_{evidence.evidence_id}.jpg"
    storage.put_bytes(
        derived_key,
        derived_bytes,
        content_type="image/jpeg",
        expected_sha256=derived_sha,
    )

    derivation = EvidenceDerivation(
        derivation_id=f"drv_{uuid4().hex[:16]}",
        evidence_id=evidence.evidence_id,
        storage_key=derived_key,
        sha256_hex=derived_sha,
        exif_stripped=True,
        normalized_orientation=orientation,
        masked_regions=[],
        privacy_disposition=disposition,
        manual_fallback_triggered=(disposition != "cleared"),
        fallback_reason=(None if disposition == "cleared" else f"Privacy gate: {disposition}"),
        consent_id=latest_consent.consent_id if latest_consent else None,
        created_at=datetime.now(timezone.utc),
    )
    session.add(derivation)
    evidence.derived_privacy_key = derived_key
    evidence.privacy_redacted_at = datetime.now(timezone.utc)
    session.flush()

    return PrivacyDerivationResult(
        privacy_disposition=disposition,
        derived_storage_key=derived_key,
        derived_sha256_hex=derived_sha,
        exif_orientation=orientation,
        exif_stripped=True,
    )


def resolve_job_privacy_disposition(
    session: Session,
    *,
    audit_id: str,
    evidence_ids: list[str],
) -> str:
    """Authoritative pre-provider privacy gate evaluated by worker before external dispatch."""
    consent_status = get_audit_consent_status(session, audit_id=audit_id)
    if consent_status == "absent":
        return "blocked_consent_absent"
    if consent_status == "withdrawn":
        return "blocked_consent_withdrawn"

    if not evidence_ids:
        return "blocked_insufficient_clearance"

    derivations = (
        session.execute(
            select(EvidenceDerivation)
            .where(EvidenceDerivation.evidence_id.in_(evidence_ids))
            .order_by(EvidenceDerivation.created_at.desc())
        )
        .scalars()
        .all()
    )
    latest_by_ev: dict[str, EvidenceDerivation] = {}
    for d in derivations:
        if d.evidence_id and d.evidence_id not in latest_by_ev:
            latest_by_ev[d.evidence_id] = d

    for eid in evidence_ids:
        drv = latest_by_ev.get(eid)
        if drv is None:
            return "blocked_insufficient_clearance"
        if drv.privacy_disposition != "cleared":
            return drv.privacy_disposition

    return "cleared"
