"""Offline local PDF report generation with fpdf2, audience redaction, thumbnails, and immutable snapshots."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi import status
from fpdf import FPDF
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.errors import ApiError
from auditra.models import (
    Audit,
    AuditBaseline,
    AuditBaselineItem,
    CorrectiveTask,
    ReportSnapshot,
    ReuseCandidate,
)
from auditra.services.corrections import compute_current_audit_score
from auditra.services.storage import StorageBackend

_FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\arial.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
)


def _safe_text(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(text.encode("latin-1", errors="replace").decode("latin-1").split())


def _make_thumbnail_bytes(raw_bytes: bytes, *, max_dim: int = 320) -> bytes:
    with BytesIO(raw_bytes) as stream:
        with Image.open(stream) as img:
            oriented = ImageOps.exif_transpose(img).convert("RGB")
            oriented.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            out = BytesIO()
            oriented.save(out, format="JPEG", quality=75, optimize=True)
            return out.getvalue()


class _AuditReportPdf(FPDF):
    def __init__(self, header_title: str, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._header_title = header_title

    def header(self) -> None:
        self.set_font("Helvetica", "B", 11)
        self.cell(0, 8, _safe_text(self._header_title), new_x="LMARGIN", new_y="NEXT")
        self.line(10, self.get_y(), 200, self.get_y())
        self.ln(3)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", "I", 8)
        self.cell(0, 8, f"Page {self.page_no()}/{{nb}}", align="C")


def _draw_table_header(pdf: _AuditReportPdf) -> None:
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_fill_color(230, 236, 244)
    pdf.cell(35, 7, "Rule ID", border=1, fill=True)
    pdf.cell(95, 7, "Rule Title", border=1, fill=True)
    pdf.cell(20, 7, "Weight", border=1, fill=True)
    pdf.cell(40, 7, "Outcome", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")


def render_audit_pdf_bytes(
    session: Session,
    *,
    audit: Audit,
    stage: str,
    audience: str,
    storage: StorageBackend,
) -> bytes:
    """Render deterministic local PDF bytes for `(audit, stage, audience)`."""
    baseline = session.execute(
        select(AuditBaseline).where(AuditBaseline.audit_id == audit.audit_id)
    ).scalar_one_or_none()
    score = compute_current_audit_score(session, audit.audit_id)

    pdf = _AuditReportPdf(f"Auditra AI Compliance Report - {stage.upper()} ({audience.upper()})")
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()

    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, _safe_text(f"Audit ID: {audit.audit_id}   |   Status: {audit.status}   |   Revision: {audit.revision}"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, _safe_text(f"Outlet: {audit.outlet.code} - {audit.outlet.name} ({audit.outlet.city})"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, _safe_text(f"Checklist: {audit.checklist_id} v{audit.checklist_version}"), new_x="LMARGIN", new_y="NEXT")
    if not score.is_unscorable:
        pdf.cell(
            0,
            6,
            _safe_text(
                f"Coverage: {score.coverage_score_display}%   |   "
                f"Original Score: {score.original_score_display}% ({score.original_grade})   |   "
                f"Current Score: {score.current_score_display}% ({score.current_grade})"
            ),
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.ln(3)

    if audience == "internal":
        reuse_count = len(
            session.execute(select(ReuseCandidate).where(ReuseCandidate.audit_id == audit.audit_id)).scalars().all()
        )
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(
            0,
            6,
            _safe_text(f"[INTERNAL DIAGNOSTICS] Reuse candidates flagged: {reuse_count}"),
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.ln(2)

    _draw_table_header(pdf)
    pdf.set_font("Helvetica", "", 8)
    baseline_items = {}
    if baseline is not None:
        for it in session.execute(
            select(AuditBaselineItem).where(AuditBaselineItem.baseline_id == baseline.baseline_id)
        ).scalars():
            baseline_items[it.rule_id] = it.final_outcome

    for ar in sorted(audit.audit_rules, key=lambda r: (r.display_order_snapshot, r.rule_id)):
        if pdf.get_y() > 265:
            pdf.add_page()
            _draw_table_header(pdf)
            pdf.set_font("Helvetica", "", 8)
        outcome = baseline_items.get(ar.rule_id, "pending")
        pdf.cell(35, 6, _safe_text(ar.rule_id[:20]), border=1)
        pdf.cell(95, 6, _safe_text(ar.title_snapshot[:55]), border=1)
        pdf.cell(20, 6, str(ar.weight_snapshot), border=1)
        pdf.cell(40, 6, _safe_text(outcome), border=1, new_x="LMARGIN", new_y="NEXT")

    tasks = (
        session.execute(
            select(CorrectiveTask)
            .where(CorrectiveTask.audit_id == audit.audit_id)
            .order_by(CorrectiveTask.rule_id.asc())
        )
        .scalars()
        .all()
    )
    if tasks:
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 6, "Corrective Actions", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        for tk in tasks:
            pdf.cell(
                0,
                5,
                _safe_text(
                    f"- {tk.rule_id} [{tk.status}] (weight={tk.weight_snapshot}, credited={tk.verified_credit_granted}): {tk.instruction[:90]}"
                ),
                new_x="LMARGIN",
                new_y="NEXT",
            )

    # Embed bounded evidence thumbnails for up to 4 evidence rules
    ev_rules = [ar for ar in audit.audit_rules if ar.latest_evidence_id][:4]
    if ev_rules:
        from auditra.models import Evidence

        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 6, "Evidence Thumbnails", new_x="LMARGIN", new_y="NEXT")
        for ar in ev_rules:
            ev = session.get(Evidence, ar.latest_evidence_id)
            if ev is None:
                continue
            key = ev.derived_privacy_key if (ev.derived_privacy_key and storage.exists(ev.derived_privacy_key)) else ev.storage_key
            if not storage.exists(key):
                continue
            thumb = _make_thumbnail_bytes(storage.get_bytes(key))
            if pdf.get_y() > 235:
                pdf.add_page()
            pdf.set_font("Helvetica", "", 8)
            pdf.cell(0, 5, _safe_text(f"Rule {ar.rule_id}:"), new_x="LMARGIN", new_y="NEXT")
            pdf.image(BytesIO(thumb), w=42)
            pdf.ln(2)

    out = pdf.output()
    return bytes(out)


_RENDERER_VERSION = "b3-pdf-1.0"


def _norm_audience(audience: str) -> str:
    return "dealer" if audience == "dealer" else "internal_auditor"


def generate_or_get_report_snapshot(
    session: Session,
    *,
    audit: Audit,
    stage: str,
    audience: str,
    actor_user_id: str,
    storage: StorageBackend,
) -> ReportSnapshot:
    """Validate stage prerequisites, return existing immutable snapshot, or generate & persist PDF."""
    norm_aud = _norm_audience(audience)
    if stage == "baseline":
        baseline = session.execute(
            select(AuditBaseline).where(AuditBaseline.audit_id == audit.audit_id)
        ).scalar_one_or_none()
        if baseline is None:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "BASELINE_REQUIRED",
                "Baseline report cannot be generated before baseline approval.",
            )
    elif stage == "final":
        if audit.status not in {"closed", "review_completed"}:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "FINAL_REPORT_REQUIRES_CLOSURE",
                f"Final report requires audit closure; current status is '{audit.status}'.",
            )

    snap_ref = f"rev:{audit.revision}"
    existing = session.execute(
        select(ReportSnapshot).where(
            ReportSnapshot.audit_id == audit.audit_id,
            ReportSnapshot.report_type == stage,
            ReportSnapshot.snapshot_ref == snap_ref,
            ReportSnapshot.audience == norm_aud,
            ReportSnapshot.renderer_version == _RENDERER_VERSION,
        )
    ).scalar_one_or_none()
    if existing is not None and existing.status == "ready":
        return existing

    now = datetime.now(timezone.utc)
    if existing is None:
        report = ReportSnapshot(
            report_id=f"rpt_{uuid4().hex[:16]}",
            audit_id=audit.audit_id,
            company_id=audit.company_id,
            report_type=stage,
            snapshot_ref=snap_ref,
            audience=norm_aud,
            renderer_version=_RENDERER_VERSION,
            status="generating",
            requested_by=actor_user_id,
            created_at=now,
        )
        session.add(report)
        session.flush()
    else:
        report = existing

    try:
        pdf_bytes = render_audit_pdf_bytes(
            session,
            audit=audit,
            stage=stage,
            audience=("dealer" if norm_aud == "dealer" else "internal"),
            storage=storage,
        )
        sha_hex = hashlib.sha256(pdf_bytes).hexdigest()
        storage_key = f"{report.report_id}.pdf"
        storage.put_bytes(
            storage_key,
            pdf_bytes,
            content_type="application/pdf",
            expected_sha256=sha_hex,
        )
        report.storage_key = storage_key
        report.sha256_hex = sha_hex
        report.byte_size = len(pdf_bytes)
        report.status = "ready"
        report.error_code = None
        report.completed_at = now
    except Exception:
        report.status = "failed"
        report.error_code = "REPORT_RENDER_FAILED"
    session.flush()
    return report
