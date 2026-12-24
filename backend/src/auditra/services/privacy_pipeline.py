"""Runtime evidence & reference privacy pipeline: EXIF/GPS stripping, local masking, consent gating, and integrity checks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from io import BytesIO
from typing import Sequence
from uuid import uuid4

from PIL import Image, ImageDraw, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.models import Evidence, EvidenceDerivation, PrivacyConsent, ReferenceImage
from auditra.schemas.batch3 import MaskRegionDto, PrivacyClearanceStatusDto
from auditra.services.storage import StorageBackend, StorageError

_EXIF_ORIENTATION_TAG = 0x0112
_MASK_FILL_RGB = (30, 41, 59)  # Opaque neutral slate-800 redaction mask


@dataclass(frozen=True, slots=True)
class MaskRegion:
    """Normalized [0, 1] bounding rectangle to redact locally on derived images."""

    x_min: float
    y_min: float
    x_max: float
    y_max: float
    reason: str = "pii_redaction"

    def to_dict(self) -> dict[str, object]:
        return {
            "x_min": round(float(self.x_min), 6),
            "y_min": round(float(self.y_min), 6),
            "x_max": round(float(self.x_max), 6),
            "y_max": round(float(self.y_max), 6),
            "reason": self.reason.strip() or "pii_redaction",
        }

    def validate(self) -> None:
        if not (0.0 <= self.x_min < self.x_max <= 1.0 and 0.0 <= self.y_min < self.y_max <= 1.0):
            raise ValueError("MaskRegion coordinates must satisfy 0 <= min < max <= 1.")


@dataclass(frozen=True, slots=True)
class PrivacyDerivationResult:
    privacy_disposition: str
    derived_storage_key: str | None
    derived_sha256_hex: str | None
    exif_orientation: int | None
    exif_stripped: bool
    masked_region_count: int = 0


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


def strip_exif_and_create_derived_jpeg(
    image_bytes: bytes,
    *,
    mask_regions: Sequence[MaskRegion] = (),
    max_dimension: int = 2048,
) -> tuple[bytes, int | None, int, int]:
    """Auto-orient via EXIF, apply opaque local masks, verify redacted pixels, and strip ALL metadata."""
    for region in mask_regions:
        region.validate()

    exif_orientation: int | None = None
    with BytesIO(image_bytes) as stream:
        with Image.open(stream) as img:
            try:
                exif = img.getexif()
                if exif and _EXIF_ORIENTATION_TAG in exif:
                    exif_orientation = int(exif[_EXIF_ORIENTATION_TAG])
            except Exception:
                exif_orientation = None

            oriented = ImageOps.exif_transpose(img).convert("RGB")
            if max_dimension > 0 and max(oriented.size) > max_dimension:
                oriented.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
            width, height = oriented.size

            if mask_regions:
                draw = ImageDraw.Draw(oriented)
                for reg in mask_regions:
                    x0 = int(reg.x_min * width)
                    y0 = int(reg.y_min * height)
                    x1 = max(x0 + 1, min(width, int(reg.x_max * width)))
                    y1 = max(y0 + 1, min(height, int(reg.y_max * height)))
                    draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=_MASK_FILL_RGB)
                    # Sanity check center pixel was painted with the opaque mask color.
                    cx = min(width - 1, max(0, (x0 + x1 - 1) // 2))
                    cy = min(height - 1, max(0, (y0 + y1 - 1) // 2))
                    if oriented.getpixel((cx, cy)) != _MASK_FILL_RGB:
                        raise RuntimeError("Local redaction mask pixel verification failed.")

            # Re-encode into a fresh RGB buffer without EXIF, ICC, XMP, or IPTC chunks
            clean = Image.new("RGB", (width, height))
            clean.paste(oriented)
            out_buf = BytesIO()
            clean.save(out_buf, format="JPEG", quality=92, optimize=True)
            return out_buf.getvalue(), exif_orientation, width, height


def process_evidence_privacy_derivation(
    session: Session,
    *,
    evidence: Evidence,
    raw_bytes: bytes,
    storage: StorageBackend,
    mask_regions: Sequence[MaskRegion] = (),
    uncertain_masking: bool = False,
    insufficient_clearance: bool = False,
    explicit_clearance: bool = False,
    cleared_by_user_id: str | None = None,
    reviewer_role: str | None = None,
    clearance_decision: str | None = None,
    clearance_note: str | None = None,
) -> PrivacyDerivationResult:
    """Create EXIF-stripped (and locally masked) privacy derivation with strict disposition gating."""
    derived_bytes, orientation, width, height = strip_exif_and_create_derived_jpeg(
        raw_bytes,
        mask_regions=mask_regions,
    )
    evidence.exif_orientation = orientation
    evidence.width = width
    evidence.height = height

    latest_consent = session.execute(
        select(PrivacyConsent)
        .where(PrivacyConsent.audit_id == evidence.audit_id)
        .order_by(PrivacyConsent.created_at.desc(), PrivacyConsent.consent_id.desc())
        .limit(1)
    ).scalar_one_or_none()

    serialized_masks = [r.to_dict() for r in mask_regions]
    withheld = clearance_decision == "withhold_manual"
    if withheld:
        disposition = "blocked_uncertain_masking"
    elif latest_consent is None:
        disposition = "blocked_consent_absent"
    elif latest_consent.withdrawn_at is not None or not latest_consent.external_processing_consented:
        disposition = "blocked_consent_withdrawn"
    elif insufficient_clearance:
        disposition = "blocked_insufficient_clearance"
    elif uncertain_masking:
        disposition = "blocked_uncertain_masking"
    elif not serialized_masks and not explicit_clearance:
        # Empty masked_regions alone does not prove clearance without explicit local verification.
        disposition = "blocked_uncertain_masking"
    else:
        disposition = "cleared"

    effective_decision = clearance_decision or (
        ("clear_with_masks" if serialized_masks else "clear_no_mask")
        if disposition == "cleared" and explicit_clearance
        else ("withhold_manual" if withheld else "system_blocked")
    )

    derived_sha = hashlib.sha256(derived_bytes).hexdigest()
    derived_key = f"priv_{evidence.evidence_id}_{uuid4().hex[:8]}.jpg"
    storage.put_bytes(
        derived_key,
        derived_bytes,
        content_type="image/jpeg",
        expected_sha256=derived_sha,
    )

    fallback_reason: str | None
    if disposition == "cleared":
        reviewer = f" by {cleared_by_user_id}" if cleared_by_user_id else ""
        fallback_reason = (
            f"locally_cleared{reviewer} (masks={len(serialized_masks)})"
            if explicit_clearance
            else None
        )
    else:
        fallback_reason = clearance_note or f"Privacy gate: {disposition}"

    now = datetime.now(timezone.utc)
    scope = "correction_proof" if evidence.evidence_purpose == "correction_proof" else "evidence"
    derivation = EvidenceDerivation(
        derivation_id=f"drv_{uuid4().hex[:16]}",
        evidence_id=evidence.evidence_id,
        storage_key=derived_key,
        sha256_hex=derived_sha,
        exif_stripped=True,
        normalized_orientation=orientation,
        masked_regions=serialized_masks,
        privacy_disposition=disposition,
        manual_fallback_triggered=(disposition != "cleared"),
        fallback_reason=fallback_reason,
        consent_id=latest_consent.consent_id if latest_consent else None,
        cleared_by_user_id=cleared_by_user_id,
        reviewer_role=reviewer_role,
        clearance_scope=scope,
        source_sha256_hex=evidence.sha256_hex,
        clearance_decision=effective_decision,
        clearance_note=(clearance_note.strip() if clearance_note and clearance_note.strip() else None),
        evidence_version=int(evidence.upload_sequence),
        created_at=now,
    )
    session.add(derivation)
    evidence.derived_privacy_key = derived_key
    evidence.privacy_redacted_at = now
    session.flush()

    return PrivacyDerivationResult(
        privacy_disposition=disposition,
        derived_storage_key=derived_key,
        derived_sha256_hex=derived_sha,
        exif_orientation=orientation,
        exif_stripped=True,
        masked_region_count=len(serialized_masks),
    )


def process_reference_privacy_derivation(
    session: Session,
    *,
    reference_image: ReferenceImage,
    raw_bytes: bytes,
    storage: StorageBackend,
    mask_regions: Sequence[MaskRegion] = (),
    explicit_clearance: bool = False,
    withhold_manual: bool = False,
    cleared_by_user_id: str | None = None,
    reviewer_role: str | None = None,
    clearance_note: str | None = None,
) -> PrivacyDerivationResult:
    """Create EXIF-stripped (and optionally masked) privacy derivation for a template reference image."""
    derived_bytes, orientation, _width, _height = strip_exif_and_create_derived_jpeg(
        raw_bytes,
        mask_regions=mask_regions,
    )
    serialized_masks = [r.to_dict() for r in mask_regions]
    if withhold_manual:
        disposition = "blocked_uncertain_masking"
        decision = "withhold_manual"
    elif not serialized_masks and not explicit_clearance:
        disposition = "blocked_uncertain_masking"
        decision = "system_blocked"
    else:
        disposition = "cleared"
        decision = "clear_with_masks" if serialized_masks else "clear_no_mask"

    derived_sha = hashlib.sha256(derived_bytes).hexdigest()
    derived_key = f"priv_ref_{reference_image.reference_image_id}_{uuid4().hex[:8]}.jpg"
    storage.put_bytes(
        derived_key,
        derived_bytes,
        content_type="image/jpeg",
        expected_sha256=derived_sha,
    )

    reviewer = f" by {cleared_by_user_id}" if cleared_by_user_id else ""
    fallback_reason = (
        f"locally_cleared{reviewer} (masks={len(serialized_masks)})"
        if disposition == "cleared"
        else (clearance_note or f"Privacy gate: {disposition}")
    )
    now = datetime.now(timezone.utc)
    derivation = EvidenceDerivation(
        derivation_id=f"drv_{uuid4().hex[:16]}",
        reference_image_id=reference_image.reference_image_id,
        storage_key=derived_key,
        sha256_hex=derived_sha,
        exif_stripped=True,
        normalized_orientation=orientation,
        masked_regions=serialized_masks,
        privacy_disposition=disposition,
        manual_fallback_triggered=(disposition != "cleared"),
        fallback_reason=fallback_reason,
        cleared_by_user_id=cleared_by_user_id,
        reviewer_role=reviewer_role,
        clearance_scope="reference_image",
        source_sha256_hex=reference_image.sha256_hex,
        clearance_decision=decision,
        clearance_note=(clearance_note.strip() if clearance_note and clearance_note.strip() else None),
        created_at=now,
    )
    session.add(derivation)
    session.flush()
    return PrivacyDerivationResult(
        privacy_disposition=disposition,
        derived_storage_key=derived_key,
        derived_sha256_hex=derived_sha,
        exif_orientation=orientation,
        exif_stripped=True,
        masked_region_count=len(serialized_masks),
    )


def _is_derivation_cleared(derivation: EvidenceDerivation, *, expected_source_sha: str | None = None) -> tuple[bool, str]:
    if derivation.privacy_disposition != "cleared":
        return False, derivation.privacy_disposition
    if derivation.clearance_decision == "withhold_manual":
        return False, "blocked_uncertain_masking"
    if not derivation.exif_stripped or not derivation.storage_key or not derivation.sha256_hex:
        return False, "blocked_insufficient_clearance"
    if expected_source_sha and derivation.source_sha256_hex and derivation.source_sha256_hex != expected_source_sha:
        return False, "blocked_insufficient_clearance"
    if not derivation.masked_regions and not (
        derivation.clearance_decision == "clear_no_mask"
        or (derivation.fallback_reason and derivation.fallback_reason.startswith("locally_cleared"))
    ):
        return False, "blocked_uncertain_masking"
    return True, "cleared"


def verify_and_load_cleared_derivation(
    session: Session,
    *,
    evidence_id: str,
    storage: StorageBackend,
) -> tuple[str, bytes | None]:
    """Return `('cleared', derived_bytes)` ONLY when latest derivation is cleared, EXIF-stripped, and hash-valid.

    Never returns raw original bytes.
    """
    evidence = session.get(Evidence, evidence_id)
    if evidence is None:
        return "blocked_insufficient_clearance", None
    derivation = session.execute(
        select(EvidenceDerivation)
        .where(EvidenceDerivation.evidence_id == evidence_id)
        .order_by(EvidenceDerivation.created_at.desc(), EvidenceDerivation.derivation_id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if derivation is None:
        return "blocked_insufficient_clearance", None
    if evidence.derived_privacy_key and derivation.storage_key != evidence.derived_privacy_key:
        return "blocked_insufficient_clearance", None
    ok, disp = _is_derivation_cleared(derivation, expected_source_sha=evidence.sha256_hex)
    if not ok or not derivation.storage_key:
        return disp, None
    if not storage.exists(derivation.storage_key):
        return "blocked_insufficient_clearance", None
    try:
        derived_bytes = storage.get_bytes(
            derivation.storage_key,
            expected_sha256=derivation.sha256_hex,
        )
    except StorageError:
        return "blocked_insufficient_clearance", None
    return "cleared", derived_bytes


def verify_and_load_cleared_reference_derivation(
    session: Session,
    *,
    reference_image: ReferenceImage,
    storage: StorageBackend,
) -> tuple[str, bytes | None]:
    """Return `('cleared', derived_bytes)` ONLY when reference image has an explicit cleared derivation."""
    derivation = session.execute(
        select(EvidenceDerivation)
        .where(EvidenceDerivation.reference_image_id == reference_image.reference_image_id)
        .order_by(EvidenceDerivation.created_at.desc(), EvidenceDerivation.derivation_id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if derivation is None:
        return "blocked_insufficient_clearance", None
    ok, disp = _is_derivation_cleared(derivation, expected_source_sha=reference_image.sha256_hex)
    if not ok or not derivation.storage_key:
        return disp, None
    if not storage.exists(derivation.storage_key):
        return "blocked_insufficient_clearance", None
    try:
        derived_bytes = storage.get_bytes(
            derivation.storage_key,
            expected_sha256=derivation.sha256_hex,
        )
    except StorageError:
        return "blocked_insufficient_clearance", None
    return "cleared", derived_bytes


def resolve_job_privacy_disposition(
    session: Session,
    *,
    audit_id: str,
    evidence_ids: list[str],
    storage: StorageBackend | None = None,
) -> str:
    """Authoritative pre-provider privacy gate evaluated before external dispatch."""
    consent_status = get_audit_consent_status(session, audit_id=audit_id)
    if consent_status == "absent":
        return "blocked_consent_absent"
    if consent_status == "withdrawn":
        return "blocked_consent_withdrawn"

    unique_ids = list(dict.fromkeys(evidence_ids))
    if not unique_ids:
        return "blocked_insufficient_clearance"

    ev_rows = {
        e.evidence_id: e
        for e in session.execute(select(Evidence).where(Evidence.evidence_id.in_(unique_ids))).scalars()
    }
    derivations = (
        session.execute(
            select(EvidenceDerivation)
            .where(EvidenceDerivation.evidence_id.in_(unique_ids))
            .order_by(EvidenceDerivation.created_at.desc(), EvidenceDerivation.derivation_id.desc())
        )
        .scalars()
        .all()
    )
    latest_by_ev: dict[str, EvidenceDerivation] = {}
    for d in derivations:
        if d.evidence_id and d.evidence_id not in latest_by_ev:
            latest_by_ev[d.evidence_id] = d

    for eid in unique_ids:
        ev = ev_rows.get(eid)
        drv = latest_by_ev.get(eid)
        if ev is None or drv is None:
            return "blocked_insufficient_clearance"
        if ev.derived_privacy_key and drv.storage_key != ev.derived_privacy_key:
            return "blocked_insufficient_clearance"
        ok, disp = _is_derivation_cleared(drv, expected_source_sha=ev.sha256_hex)
        if not ok or not drv.storage_key:
            return disp
        if storage is not None:
            if not storage.exists(drv.storage_key):
                return "blocked_insufficient_clearance"
            try:
                storage.get_bytes(drv.storage_key, expected_sha256=drv.sha256_hex)
            except StorageError:
                return "blocked_insufficient_clearance"

    return "cleared"


def build_evidence_privacy_status_dto(session: Session, *, evidence: Evidence) -> PrivacyClearanceStatusDto:
    drv = session.execute(
        select(EvidenceDerivation)
        .where(EvidenceDerivation.evidence_id == evidence.evidence_id)
        .order_by(EvidenceDerivation.created_at.desc(), EvidenceDerivation.derivation_id.desc())
        .limit(1)
    ).scalar_one_or_none()
    consent_status = get_audit_consent_status(session, audit_id=evidence.audit_id)
    regions = [
        MaskRegionDto(
            x_min=float(r["x_min"]),
            y_min=float(r["y_min"]),
            x_max=float(r["x_max"]),
            y_max=float(r["y_max"]),
            reason=str(r.get("reason") or "pii_redaction"),
        )
        for r in (drv.masked_regions if drv else [])
        if isinstance(r, dict)
    ]
    asset_type = "correction_proof" if evidence.evidence_purpose == "correction_proof" else "evidence"
    return PrivacyClearanceStatusDto(
        asset_type=asset_type,
        asset_id=evidence.evidence_id,
        audit_id=evidence.audit_id,
        media_url=f"/api/v1/evidence/{evidence.evidence_id}/file",
        consent_status=consent_status,  # type: ignore[arg-type]
        privacy_disposition=drv.privacy_disposition if drv else "blocked_insufficient_clearance",
        clearance_decision=drv.clearance_decision if drv else None,
        clearance_note=drv.clearance_note if drv else None,
        cleared_by_user_id=drv.cleared_by_user_id if drv else None,
        reviewer_role=drv.reviewer_role if drv else None,
        source_sha256_hex=evidence.sha256_hex,
        derived_sha256_hex=drv.sha256_hex if drv else None,
        exif_orientation=evidence.exif_orientation,
        width=evidence.width,
        height=evidence.height,
        masked_regions=regions,
        created_at=drv.created_at if drv else None,
    )


def build_reference_privacy_status_dto(session: Session, *, reference_image: ReferenceImage) -> PrivacyClearanceStatusDto:
    drv = session.execute(
        select(EvidenceDerivation)
        .where(EvidenceDerivation.reference_image_id == reference_image.reference_image_id)
        .order_by(EvidenceDerivation.created_at.desc(), EvidenceDerivation.derivation_id.desc())
        .limit(1)
    ).scalar_one_or_none()
    regions = [
        MaskRegionDto(
            x_min=float(r["x_min"]),
            y_min=float(r["y_min"]),
            x_max=float(r["x_max"]),
            y_max=float(r["y_max"]),
            reason=str(r.get("reason") or "pii_redaction"),
        )
        for r in (drv.masked_regions if drv else [])
        if isinstance(r, dict)
    ]
    return PrivacyClearanceStatusDto(
        asset_type="reference_image",
        asset_id=reference_image.reference_image_id,
        audit_id=None,
        media_url=f"/api/v1/reference-images/{reference_image.reference_image_id}/file",
        consent_status="not_applicable",
        privacy_disposition=drv.privacy_disposition if drv else "blocked_insufficient_clearance",
        clearance_decision=drv.clearance_decision if drv else None,
        clearance_note=drv.clearance_note if drv else None,
        cleared_by_user_id=drv.cleared_by_user_id if drv else None,
        reviewer_role=drv.reviewer_role if drv else None,
        source_sha256_hex=reference_image.sha256_hex,
        derived_sha256_hex=drv.sha256_hex if drv else None,
        exif_orientation=drv.normalized_orientation if drv else None,
        masked_regions=regions,
        created_at=drv.created_at if drv else None,
    )
