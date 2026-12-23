"""Gated privacy-preserving pseudonymous dataset export (disabled by default)."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.errors import ApiError
from auditra.models import (
    Audit,
    AuditBaselineItem,
    Evidence,
    EvidenceDerivation,
    TrainingExportExclusion,
)
from auditra.services.privacy_pipeline import get_audit_consent_status


@dataclass(frozen=True, slots=True)
class ExportedPseudonymousSample:
    pseudo_id: str
    rule_id: str
    final_outcome: str
    derived_storage_key: str
    derived_sha256_hex: str


def export_pseudonymous_training_dataset(
    session: Session,
    *,
    company_id: str,
    export_enabled: bool = False,
    pseudonym_salt: str = "auditra_local_eval_salt",
) -> dict[str, Any]:
    """Export EXIF-stripped pseudonymous records ONLY when explicitly enabled and never excluded/withdrawn."""
    if not export_enabled:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "TRAINING_EXPORT_DISABLED",
            "Training dataset export is disabled by default.",
        )

    exclusions = session.execute(select(TrainingExportExclusion)).scalars().all()
    excl_by_scope: dict[str, set[str]] = {"company": set(), "outlet": set(), "audit": set(), "evidence": set()}
    for ex in exclusions:
        excl_by_scope.setdefault(ex.scope_type, set()).add(ex.scope_id)

    if company_id in excl_by_scope["company"]:
        return {"samples": [], "excluded_count": 0, "reason": "company_excluded"}

    rows = session.execute(
        select(Audit, AuditBaselineItem, Evidence, EvidenceDerivation)
        .join(AuditBaselineItem, AuditBaselineItem.audit_id == Audit.audit_id)
        .join(
            Evidence,
            (Evidence.audit_id == Audit.audit_id) & (Evidence.rule_id == AuditBaselineItem.rule_id),
        )
        .join(EvidenceDerivation, EvidenceDerivation.evidence_id == Evidence.evidence_id)
        .where(Audit.company_id == company_id)
        .order_by(Audit.audit_id.asc(), Evidence.evidence_id.asc())
    ).all()

    samples: list[dict[str, str]] = []
    excluded_count = 0
    consent_cache: dict[str, str] = {}

    for audit, item, ev, drv in rows:
        if audit.outlet_id in excl_by_scope["outlet"] or audit.audit_id in excl_by_scope["audit"] or ev.evidence_id in excl_by_scope["evidence"] or ev.training_excluded:
            excluded_count += 1
            continue
        if audit.audit_id not in consent_cache:
            consent_cache[audit.audit_id] = get_audit_consent_status(session, audit_id=audit.audit_id)
        if consent_cache[audit.audit_id] != "granted" or drv.privacy_disposition != "cleared" or not drv.exif_stripped:
            excluded_count += 1
            continue

        pseudo = hashlib.sha256(f"{pseudonym_salt}:{ev.evidence_id}".encode("utf-8")).hexdigest()[:24]
        samples.append(
            {
                "pseudo_id": f"ps_{pseudo}",
                "rule_id": item.rule_id,
                "final_outcome": item.final_outcome,
                "derived_storage_key": drv.storage_key,
                "derived_sha256_hex": drv.sha256_hex,
            }
        )

    return {"samples": samples, "excluded_count": excluded_count}
