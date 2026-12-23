"""Offline local PDF report generation with Unicode TTF support, privacy-verified thumbnails, and immutable snapshots."""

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
    Account,
    Audit,
    AuditBaseline,
    AuditBaselineItem,
    CorrectionProofAttempt,
    CorrectiveTask,
    Evidence,
    ProofVerificationDecision,
    ReportSnapshot,
    ReuseCandidate,
)
from auditra.services.corrections import compute_current_audit_score
from auditra.services.privacy_pipeline import verify_and_load_cleared_derivation
from auditra.services.storage import StorageBackend

_FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\arial.ttf"),
    Path(r"C:\Windows\Fonts\segoeui.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
)
_RENDERER_VERSION = "b3-pdf-2.0"


def _find_unicode_font() -> Path | None:
    for candidate in _FONT_CANDIDATES:
        if candidate.is_file():
            return candidate
    return None


def _clean_text(text: str | None, *, unicode_enabled: bool) -> str:
    if not text:
        return ""
    collapsed = " ".join(text.split())
    if unicode_enabled:
        return collapsed
    return collapsed.encode("latin-1", errors="replace").decode("latin-1")


def _make_thumbnail_bytes(raw_bytes: bytes, *, max_dim: int = 320) -> bytes:
    with BytesIO(raw_bytes) as stream:
        with Image.open(stream) as img:
            oriented = ImageOps.exif_transpose(img).convert("RGB")
            oriented.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            out = BytesIO()
            oriented.save(out, format="JPEG", quality=75, optimize=True)
            return out.getvalue()


class _AuditReportPdf(FPDF):
    def __init__(self, header_title: str, unicode_font: Path | None, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._header_title = header_title
        self._font_family_name = "Helvetica"
        self.unicode_enabled = False
        if unicode_font is not None:
            try:
                self.add_font("AuditraSans", "", str(unicode_font))
                self.add_font("AuditraSans", "B", str(unicode_font))
                self.add_font("AuditraSans", "I", str(unicode_font))
                self._font_family_name = "AuditraSans"
                self.unicode_enabled = True
            except Exception:
                self._font_family_name = "Helvetica"
                self.unicode_enabled = False

    def use_font(self, style: str = "", size: int = 9) -> None:
        self.set_font(self._font_family_name, style, size)

    def header(self) -> None:
        self.use_font("B", 11)
        self.cell(0, 8, _clean_text(self._header_title, unicode_enabled=self.unicode_enabled), new_x="LMARGIN", new_y="NEXT")
        self.line(10, self.get_y(), 200, self.get_y())
        self.ln(3)

    def footer(self) -> None:
        self.set_y(-12)
        self.use_font("I", 8)
        self.cell(0, 8, f"Page {self.page_no()}/{{nb}}", align="C")


def _draw_table_header(pdf: _AuditReportPdf) -> None:
    pdf.use_font("B", 8)
    pdf.set_fill_color(230, 236, 244)
    pdf.cell(34, 7, "Rule ID", border=1, fill=True)
    pdf.cell(96, 7, "Rule Title", border=1, fill=True)
    pdf.cell(18, 7, "Weight", border=1, fill=True)
    pdf.cell(42, 7, "Outcome", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")


def render_audit_pdf_bytes(
    session: Session,
    *,
    audit: Audit,
    stage: str,
    audience: str,
    storage: StorageBackend,
) -> bytes:
    """Render deterministic local PDF bytes for `(audit, stage, audience)` with strict privacy thumbnail checks."""
    baseline = session.execute(
        select(AuditBaseline).where(AuditBaseline.audit_id == audit.audit_id)
    ).scalar_one_or_none()
    score = compute_current_audit_score(session, audit.audit_id)
    unicode_font = _find_unicode_font()

    pdf = _AuditReportPdf(
        f"Auditra AI Compliance Report — {stage.upper()} ({audience.upper()})",
        unicode_font=unicode_font,
    )
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()
    u = pdf.unicode_enabled

    pdf.use_font("", 9)
    pdf.multi_cell(0, 5.5, _clean_text(f"Audit ID: {audit.audit_id}  |  Status: {audit.status}  |  Lifecycle: {audit.lifecycle_version}  |  Revision: {audit.revision}", unicode_enabled=u), new_x="LMARGIN", new_y="NEXT")
    pdf.multi_cell(0, 5.5, _clean_text(f"Outlet: {audit.outlet.code} — {audit.outlet.name} ({audit.outlet.city or '—'})", unicode_enabled=u), new_x="LMARGIN", new_y="NEXT")
    pdf.multi_cell(0, 5.5, _clean_text(f"Checklist: {audit.checklist_id} v{audit.checklist_version}", unicode_enabled=u), new_x="LMARGIN", new_y="NEXT")
    if baseline is not None:
        approver = session.get(Account, baseline.approved_by)
        approver_label = approver.full_name if approver else baseline.approved_by
        pdf.multi_cell(0, 5.5, _clean_text(f"Approved by: {approver_label}  |  Approved at (UTC): {baseline.approved_at.isoformat()}", unicode_enabled=u), new_x="LMARGIN", new_y="NEXT")
        pdf.multi_cell(0, 5.5, _clean_text(f"Weights: T={baseline.total_scorable_weight_t}, P={baseline.passed_weight_p}, F={baseline.failed_weight_f}, Exempt={baseline.exempt_weight}, Unresolved critical={baseline.unresolved_critical_count}", unicode_enabled=u), new_x="LMARGIN", new_y="NEXT")
    if not score.is_unscorable:
        pdf.multi_cell(
            0,
            5.5,
            _clean_text(
                f"Coverage: {score.coverage_score_display or '—'}%  |  "
                f"Original Score: {score.original_score_display or '—'}% ({score.original_grade or '—'})  |  "
                f"Current Score: {score.current_score_display or '—'}% ({score.current_grade or '—'})",
                unicode_enabled=u,
            ),
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.ln(3)

    if audience == "internal":
        reuse_count = len(
            session.execute(select(ReuseCandidate).where(ReuseCandidate.audit_id == audit.audit_id)).scalars().all()
        )
        pdf.use_font("B", 8)
        pdf.multi_cell(0, 5, _clean_text(f"[INTERNAL DIAGNOSTICS] Reuse candidates flagged: {reuse_count}", unicode_enabled=u), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

    _draw_table_header(pdf)
    pdf.use_font("", 8)
    baseline_items: dict[str, AuditBaselineItem] = {}
    if baseline is not None:
        for it in session.execute(
            select(AuditBaselineItem).where(AuditBaselineItem.baseline_id == baseline.baseline_id)
        ).scalars():
            baseline_items[it.rule_id] = it

    for ar in sorted(audit.audit_rules, key=lambda r: (r.display_order_snapshot, r.rule_id)):
        if pdf.get_y() > 265:
            pdf.add_page()
            _draw_table_header(pdf)
            pdf.use_font("", 8)
        it = baseline_items.get(ar.rule_id)
        outcome = it.final_outcome if it else "pending"
        pdf.cell(34, 6, _clean_text(ar.rule_id[:20], unicode_enabled=u), border=1)
        pdf.cell(96, 6, _clean_text(ar.title_snapshot[:55], unicode_enabled=u), border=1)
        pdf.cell(18, 6, str(ar.weight_snapshot), border=1)
        pdf.cell(42, 6, _clean_text(outcome, unicode_enabled=u), border=1, new_x="LMARGIN", new_y="NEXT")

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
        pdf.use_font("B", 10)
        pdf.cell(0, 6, "Corrective Actions & Proof Attempts", new_x="LMARGIN", new_y="NEXT")
        pdf.use_font("", 8)
        for tk in tasks:
            pdf.multi_cell(
                0,
                5,
                _clean_text(
                    f"• {tk.rule_id} [{tk.status}] (weight={tk.weight_snapshot}, severity={tk.severity}, credited={tk.verified_credit_granted}): {tk.instruction}",
                    unicode_enabled=u,
                ),
                new_x="LMARGIN",
                new_y="NEXT",
            )
            attempts = (
                session.execute(
                    select(CorrectionProofAttempt)
                    .where(CorrectionProofAttempt.task_id == tk.task_id)
                    .order_by(CorrectionProofAttempt.attempt_number.asc())
                )
                .scalars()
                .all()
            )
            for att in attempts:
                dec = session.execute(
                    select(ProofVerificationDecision).where(ProofVerificationDecision.proof_id == att.proof_id)
                ).scalar_one_or_none()
                dec_txt = f" — {dec.decision.upper()}: {dec.reason}" if dec else " — pending verification"
                pdf.multi_cell(
                    0,
                    4.5,
                    _clean_text(f"    Attempt #{att.attempt_number} ({att.status}){dec_txt}", unicode_enabled=u),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )

    # Privacy-verified thumbnails ONLY: never fall back to raw original bytes.
    ev_rules = [ar for ar in audit.audit_rules if ar.latest_evidence_id][:6]
    embedded_any = False
    if ev_rules:
        pdf.ln(4)
        pdf.use_font("B", 10)
        pdf.cell(0, 6, "Privacy-Cleared Evidence Thumbnails", new_x="LMARGIN", new_y="NEXT")
        for ar in ev_rules:
            if not ar.latest_evidence_id:
                continue
            ev = session.get(Evidence, ar.latest_evidence_id)
            if ev is None:
                continue
            disp, derived_bytes = verify_and_load_cleared_derivation(
                session,
                evidence_id=ev.evidence_id,
                storage=storage,
            )
            if disp != "cleared" or derived_bytes is None:
                pdf.use_font("I", 8)
                pdf.cell(
                    0,
                    5,
                    _clean_text(f"Rule {ar.rule_id}: thumbnail withheld pending privacy clearance ({disp}).", unicode_enabled=u),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
                continue
            thumb = _make_thumbnail_bytes(derived_bytes)
            if pdf.get_y() > 235:
                pdf.add_page()
            pdf.use_font("", 8)
            pdf.cell(0, 5, _clean_text(f"Rule {ar.rule_id}:", unicode_enabled=u), new_x="LMARGIN", new_y="NEXT")
            pdf.image(BytesIO(thumb), w=42)
            pdf.ln(2)
            embedded_any = True
    del embedded_any

    out = pdf.output()
    return bytes(out)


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
