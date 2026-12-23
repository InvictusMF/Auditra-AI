"""64-bit dHash perceptual duplicate/reuse detection scoped strictly within tenant company."""

from __future__ import annotations

from io import BytesIO
from uuid import uuid4

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.models import Audit, Evidence, ReuseCandidate

DEFAULT_DHASH_THRESHOLD = 6


def compute_dhash_hex(image_bytes: bytes) -> str:
    """Compute a 64-bit difference hash (dHash) after normalizing EXIF orientation."""
    with BytesIO(image_bytes) as stream:
        with Image.open(stream) as img:
            oriented = ImageOps.exif_transpose(img).convert("L")
            resized = oriented.resize((9, 8), Image.Resampling.LANCZOS)
            pixels = list(
                resized.get_flattened_data()
                if hasattr(resized, "get_flattened_data")
                else resized.getdata()
            )

    bits = 0
    bit_pos = 0
    for row in range(8):
        row_offset = row * 9
        for col in range(8):
            left = pixels[row_offset + col]
            right = pixels[row_offset + col + 1]
            if left > right:
                bits |= 1 << bit_pos
            bit_pos += 1
    return f"{bits:016x}"


def hamming_distance_hex(h1: str, h2: str) -> int:
    """Return Hamming distance between two 16-hex-character 64-bit hashes."""
    if len(h1) != 16 or len(h2) != 16:
        raise ValueError("Hashes must be 16 hexadecimal characters.")
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def detect_and_record_reuse(
    session: Session,
    *,
    audit: Audit,
    evidence: Evidence,
    sha256_hex: str,
    dhash_hex: str,
    threshold: int = DEFAULT_DHASH_THRESHOLD,
) -> list[ReuseCandidate]:
    """Scan existing evidence in the same company for exact SHA-256 or near dHash matches."""
    stmt = (
        select(Evidence, Audit.outlet_id)
        .join(Audit, Audit.audit_id == Evidence.audit_id)
        .where(
            Audit.company_id == audit.company_id,
            Evidence.evidence_id != evidence.evidence_id,
            Evidence.media_type.in_(("image/jpeg", "image/png")),
        )
    )
    rows = session.execute(stmt).all()
    created: list[ReuseCandidate] = []
    seen_matches: set[str] = set()

    for other_ev, other_outlet_id in rows:
        if other_ev.evidence_id in seen_matches:
            continue
        # Only compare across distinct audits or distinct rules so normal view retries aren't flagged noisily,
        # OR exact match on different rule/audit is flagged.
        same_audit_same_rule = other_ev.audit_id == evidence.audit_id and other_ev.rule_id == evidence.rule_id
        if same_audit_same_rule and other_ev.evidence_purpose == evidence.evidence_purpose:
            # Exact hash match within same rule on different upload still worth surfacing if from different audit;
            # skip same-audit same-rule replacement unless exact SHA matches across audits/rules.
            pass

        method: str | None = None
        dist = 64
        if other_ev.sha256_hex == sha256_hex:
            method = "sha256"
            dist = 0
        elif other_ev.perceptual_hash_hex and len(other_ev.perceptual_hash_hex) == 16:
            dist = hamming_distance_hex(dhash_hex, other_ev.perceptual_hash_hex)
            if dist <= threshold:
                method = "dhash_64"

        if method is None:
            continue
        # If same audit and same rule, only flag if different audit OR exact cross-rule reuse
        if same_audit_same_rule and evidence.evidence_purpose == "submission":
            continue

        seen_matches.add(other_ev.evidence_id)
        cand = ReuseCandidate(
            candidate_id=f"reuse_{uuid4().hex[:16]}",
            audit_id=audit.audit_id,
            rule_id=evidence.rule_id,
            evidence_id=evidence.evidence_id,
            matched_evidence_id=other_ev.evidence_id,
            same_outlet=(other_outlet_id == audit.outlet_id),
            method=method,
            hamming_distance=dist,
            disposition="pending_review",
        )
        session.add(cand)
        created.append(cand)

    if created:
        session.flush()
    return created
