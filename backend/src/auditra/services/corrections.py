"""Transactional Batch 3 baseline approval, T=0 supersession, simulation, and corrective task workflows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from auditra.api.errors import ApiError
from auditra.models import (
    AnalysisJob,
    Audit,
    AuditBaseline,
    AuditBaselineItem,
    AuditRule,
    Checklist,
    CorrectionProofAttempt,
    CorrectiveTask,
    Evidence,
    FocusArea,
    HumanReviewDecision,
    OutletRuleStreak,
    ProofVerificationDecision,
    ReferenceImage,
    RetakeRequest,
)
from auditra.schemas.batch3 import (
    ApprovalPreviewDto,
    ApprovalPreviewItemDto,
    BaselineApprovalReceiptDto,
    CorrectiveTaskDto,
    ProofAttemptDto,
    ProofVerificationDecisionDto,
    RationalScoreDto,
    SimulateScoreRequest,
    SimulateScoreResponseDto,
    SupersedeAuditRequest,
    SupersedeAuditResponseDto,
    TaskDecisionReceiptDto,
    TaskOwnerOptionDto,
)
from auditra.services.audit_lifecycle import record_audit_event, transition_audit_status
from auditra.services.notifications import emit_notification
from auditra.services.privacy_pipeline import resolve_job_privacy_disposition
from auditra.services.scoring import compute_rational_score

_TERMINAL_OUTCOMES = frozenset({"pass", "fail", "not_applicable"})


def _load_current_decisions(session: Session, audit_id: str) -> dict[str, HumanReviewDecision]:
    return {
        d.rule_id: d
        for d in session.execute(
            select(HumanReviewDecision).where(
                HumanReviewDecision.audit_id == audit_id,
                HumanReviewDecision.is_current.is_(True),
            )
        ).scalars()
    }


def compute_current_audit_score(session: Session, audit_id: str) -> RationalScoreDto:
    """Compute live RationalScoreDto from persisted AuditBaseline + CorrectiveTasks (or current decisions)."""
    baseline = session.execute(
        select(AuditBaseline).where(AuditBaseline.audit_id == audit_id)
    ).scalar_one_or_none()
    if baseline is not None:
        items = (
            session.execute(
                select(AuditBaselineItem).where(AuditBaselineItem.baseline_id == baseline.baseline_id)
            )
            .scalars()
            .all()
        )
        tasks_by_rule = {
            t.rule_id: t
            for t in session.execute(
                select(CorrectiveTask).where(CorrectiveTask.audit_id == audit_id)
            ).scalars()
        }
        tuples = []
        for it in items:
            task = tasks_by_rule.get(it.rule_id)
            credited = bool(task.verified_credit_granted) if (it.final_outcome == "fail" and task is not None) else False
            tuples.append((it.weight_snapshot, it.final_outcome, credited))
        return compute_rational_score(tuples)

    audit = session.get(Audit, audit_id)
    if audit is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit not found.")
    decs = _load_current_decisions(session, audit_id)
    tuples = [
        (ar.weight_snapshot, decs[ar.rule_id].final_outcome or "fail", False)
        for ar in audit.audit_rules
        if ar.rule_id in decs and decs[ar.rule_id].final_outcome in _TERMINAL_OUTCOMES
    ]
    return compute_rational_score(tuples) if tuples else compute_rational_score([])


def resolve_eligible_task_dealer(
    session: Session,
    *,
    audit: Audit,
    fresh: bool = False,
):
    """Return the ONLY eligible corrective task owner for an audit's outlet.

    Enforces: active DEALER currently assigned to `audit.outlet` within `audit.company_id`,
    distinct from `audit.assigned_auditor_user_id`. Never returns AUDITOR, ADMIN, inactive
    accounts, prior assignees, or cross-company users.
    """
    from auditra.models import Account, Outlet

    outlet_stmt = select(Outlet).where(Outlet.outlet_id == audit.outlet_id)
    if fresh:
        outlet_stmt = outlet_stmt.execution_options(populate_existing=True)
    outlet = session.execute(outlet_stmt).scalar_one_or_none()
    if outlet is None or outlet.company_id != audit.company_id:
        return None
    dealer_id = outlet.assigned_dealer_user_id
    if not dealer_id or dealer_id == audit.assigned_auditor_user_id:
        return None
    acct_stmt = select(Account).where(Account.user_id == dealer_id)
    if fresh:
        acct_stmt = acct_stmt.execution_options(populate_existing=True)
    acct = session.execute(acct_stmt).scalar_one_or_none()
    if acct is None or acct.status != "active" or acct.role != "DEALER":
        return None
    if acct.company_id is not None and acct.company_id != audit.company_id:
        return None
    return acct


def build_approval_preview(session: Session, *, audit: Audit) -> ApprovalPreviewDto:
    """Compute non-mutating baseline score & task preview prior to approval."""
    decs = _load_current_decisions(session, audit.audit_id)
    open_retakes = (
        session.execute(
            select(RetakeRequest).where(
                RetakeRequest.audit_id == audit.audit_id,
                RetakeRequest.status == "open",
            )
        )
        .scalars()
        .all()
    )

    fingerprints = [ar.rule_fingerprint for ar in audit.audit_rules if ar.rule_fingerprint]
    streak_map: dict[str, int] = {}
    if fingerprints:
        for st in session.execute(
            select(OutletRuleStreak).where(
                OutletRuleStreak.outlet_id == audit.outlet_id,
                OutletRuleStreak.rule_fingerprint.in_(fingerprints),
            )
        ).scalars():
            streak_map[st.rule_fingerprint] = st.consecutive_fail_count

    blocking: list[str] = []
    if audit.status not in {"submitted", "in_review", "resubmitted"}:
        blocking.append(f"Audit status '{audit.status}' is not ready for baseline approval.")
    if open_retakes:
        blocking.append(f"{len(open_retakes)} open retake request(s) remain.")

    score_tuples: list[tuple[int, str, bool]] = []
    items_out: list[ApprovalPreviewItemDto] = []
    failed_count = 0
    pending_weight = 0
    decided_weight = 0
    exempt_weight = 0
    for ar in sorted(audit.audit_rules, key=lambda r: (r.display_order_snapshot, r.rule_id)):
        dec = decs.get(ar.rule_id)
        outcome = dec.final_outcome if dec and dec.final_outcome in _TERMINAL_OUTCOMES else None
        if outcome is None:
            blocking.append(f"Rule '{ar.rule_id}' lacks a terminal human outcome.")
            pending_weight += ar.weight_snapshot
        else:
            score_tuples.append((ar.weight_snapshot, outcome, False))
            if outcome == "not_applicable":
                exempt_weight += ar.weight_snapshot
            else:
                decided_weight += ar.weight_snapshot
                if outcome == "fail":
                    failed_count += 1
        repeat_flag = (
            outcome == "fail"
            and bool(ar.rule_fingerprint)
            and streak_map.get(ar.rule_fingerprint, 0) >= 1
        )
        items_out.append(
            ApprovalPreviewItemDto(
                rule_id=ar.rule_id,
                title=ar.title_snapshot,
                weight=ar.weight_snapshot,
                severity=ar.severity_snapshot,
                final_outcome=outcome,  # type: ignore[arg-type]
                evidence_ready=ar.latest_evidence_id is not None or outcome == "not_applicable",
                is_repeat_failure=repeat_flag,
            )
        )

    if pending_weight > 0:
        from fractions import Fraction
        from auditra.services.scoring import format_fraction_pct_round_half_up

        total_scorable = decided_weight + pending_weight
        cov_display = (
            format_fraction_pct_round_half_up(Fraction(100 * decided_weight, total_scorable))
            if total_scorable > 0
            else None
        )
        score = RationalScoreDto(
            total_scorable_weight_t=total_scorable,
            exempt_weight=exempt_weight,
            passed_weight_p=sum(w for w, o, _ in score_tuples if o == "pass"),
            failed_weight_f=sum(w for w, o, _ in score_tuples if o == "fail"),
            verified_weight_v=0,
            coverage_numerator=100 * decided_weight,
            coverage_score_display=cov_display,
            original_score_num=0,
            original_score_den=max(1, total_scorable),
            original_score_display=None,
            original_grade=None,
            current_score_num=0,
            current_score_den=max(1, total_scorable),
            current_score_display=None,
            current_grade=None,
            is_unscorable=(total_scorable == 0),
        )
    else:
        score = compute_rational_score(score_tuples)
        if not blocking and score.is_unscorable:
            blocking.append("Total scorable weight T=0 (all rules N/A); audit must be superseded.")

    eligible_dealer = resolve_eligible_task_dealer(session, audit=audit, fresh=True)
    eligible_owners: list[TaskOwnerOptionDto] = (
        [
            TaskOwnerOptionDto(
                user_id=eligible_dealer.user_id,
                full_name=eligible_dealer.full_name,
                role="DEALER",
            )
        ]
        if eligible_dealer is not None
        else []
    )
    if failed_count > 0 and eligible_dealer is None:
        blocking.append(
            "No active DEALER is currently assigned to this outlet. Assign or activate an outlet dealer before approving failed rules."
        )

    return ApprovalPreviewDto(
        audit_id=audit.audit_id,
        lifecycle_version=audit.lifecycle_version,
        revision=audit.revision,
        ready_for_approval=len(blocking) == 0,
        blocking_reasons=blocking,
        score_preview=score,
        will_open_correction=(failed_count > 0),
        open_task_count=failed_count,
        pending_weight=pending_weight,
        eligible_owners=eligible_owners,
        items=items_out,
    )


def execute_v3_baseline_approval(
    session: Session,
    *,
    audit: Audit,
    actor_user_id: str,
    actor_role: str,
    summary_note: str | None,
    task_specs: list[Any] | None = None,
    now: datetime | None = None,
) -> BaselineApprovalReceiptDto:
    """Freeze immutable AuditBaseline, create CorrectiveTasks for failed rules, update streaks, and transition status."""
    ts = now or datetime.now(timezone.utc)
    if audit.status not in {"submitted", "in_review", "resubmitted"}:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Cannot complete baseline approval while audit is in '{audit.status}' status.",
        )

    open_retakes = (
        session.execute(
            select(RetakeRequest).where(
                RetakeRequest.audit_id == audit.audit_id,
                RetakeRequest.status == "open",
            )
        )
        .scalars()
        .all()
    )
    if open_retakes:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "REVIEW_INCOMPLETE",
            "Cannot complete baseline approval while open retake requests remain.",
        )

    decs = _load_current_decisions(session, audit.audit_id)
    missing = [
        r.rule_id
        for r in audit.audit_rules
        if r.rule_id not in decs or decs[r.rule_id].final_outcome not in _TERMINAL_OUTCOMES
    ]
    if missing:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "REVIEW_INCOMPLETE",
            f"All rules must have terminal human decisions before approval (missing: {', '.join(sorted(missing))}).",
        )

    ordered_rules = sorted(audit.audit_rules, key=lambda r: (r.display_order_snapshot, r.rule_id))
    score = compute_rational_score(
        [(ar.weight_snapshot, str(decs[ar.rule_id].final_outcome), False) for ar in ordered_rules]
    )
    if score.is_unscorable or score.total_scorable_weight_t < 1:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "UNSCORABLE_AUDIT",
            "All rules are exempt (total scorable weight T=0). Supersede the audit instead of approving a baseline.",
        )

    for rt in (
        session.execute(
            select(RetakeRequest).where(
                RetakeRequest.audit_id == audit.audit_id,
                RetakeRequest.status == "resubmitted",
            )
        )
        .scalars()
        .all()
    ):
        rt.status = "resolved"

    unresolved_critical = sum(
        1
        for ar in ordered_rules
        if decs[ar.rule_id].final_outcome == "fail" and ar.severity_snapshot == "critical"
    )
    baseline_id = f"bsl_{uuid4().hex[:16]}"
    audit.revision += 1
    assert score.original_score_display is not None and score.original_grade is not None
    baseline = AuditBaseline(
        baseline_id=baseline_id,
        audit_id=audit.audit_id,
        company_id=audit.company_id,
        outlet_id=audit.outlet_id,
        approved_by=actor_user_id,
        approved_at=ts,
        audit_revision=audit.revision,
        total_scorable_weight_t=score.total_scorable_weight_t,
        passed_weight_p=score.passed_weight_p,
        failed_weight_f=score.failed_weight_f,
        exempt_weight=score.exempt_weight,
        coverage_numerator=score.coverage_numerator,
        original_score_num=score.original_score_num,
        original_score_den=score.original_score_den,
        original_score_display=score.original_score_display,
        original_grade=score.original_grade,
        unresolved_critical_count=unresolved_critical,
        summary_note=summary_note,
    )
    session.add(baseline)
    session.flush()

    failed_rule_ids = {
        ar.rule_id for ar in ordered_rules if str(decs[ar.rule_id].final_outcome) == "fail"
    }
    specs_by_rule: dict[str, Any] = {}
    eligible_dealer = resolve_eligible_task_dealer(session, audit=audit, fresh=True)
    if failed_rule_ids and eligible_dealer is None:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            "No active DEALER is currently assigned to this outlet. Assign or activate an outlet dealer before approving failed rules.",
        )
    if failed_rule_ids and task_specs is None:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            f"Explicit task_specs are required for every confirmed failed rule ({', '.join(sorted(failed_rule_ids))}).",
        )
    if task_specs is not None:
        for sp in task_specs:
            rid = sp.rule_id.strip()
            if rid in specs_by_rule:
                raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "VALIDATION_ERROR", f"Duplicate task_spec for rule '{rid}'.")
            if rid not in failed_rule_ids:
                raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "VALIDATION_ERROR", f"Unexpected task_spec for non-failing rule '{rid}'.")
            requested_owner = sp.owner_user_id.strip()
            if eligible_dealer is None or requested_owner != eligible_dealer.user_id:
                raise ApiError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "VALIDATION_ERROR",
                    "Task owner must be the active DEALER currently assigned to this outlet within the same company.",
                )
            instr = sp.instruction.strip()
            preq = sp.proof_requirement.strip()
            if len(instr) < 3 or len(preq) < 3:
                raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "VALIDATION_ERROR", f"Task instruction and proof_requirement for '{rid}' cannot be blank.")
            if sp.due_at.tzinfo is None or sp.due_at.utcoffset() is None:
                raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "VALIDATION_ERROR", f"Task due_at for '{rid}' must include an explicit timezone.")
            due_utc = sp.due_at.astimezone(timezone.utc)
            if due_utc <= ts:
                raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "VALIDATION_ERROR", f"Task due_at for '{rid}' must be in the future.")
            specs_by_rule[rid] = sp
        missing_specs = failed_rule_ids - set(specs_by_rule)
        if missing_specs:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "VALIDATION_ERROR",
                f"Missing task_specs for failed rule(s): {', '.join(sorted(missing_specs))}.",
            )

    task_ids: list[str] = []

    for ar in ordered_rules:
        dec = decs[ar.rule_id]
        outcome = str(dec.final_outcome)
        fp = ar.rule_fingerprint or ar.rule_id
        is_repeat = False
        streak = session.get(OutletRuleStreak, (audit.outlet_id, fp))
        if outcome == "fail":
            prev_cnt = streak.consecutive_fail_count if streak is not None else 0
            new_cnt = prev_cnt + 1
            is_repeat = new_cnt >= 2
            if streak is None:
                session.add(
                    OutletRuleStreak(
                        outlet_id=audit.outlet_id,
                        rule_fingerprint=fp,
                        consecutive_fail_count=new_cnt,
                        last_audit_id=audit.audit_id,
                        last_baseline_id=baseline_id,
                        updated_at=ts,
                    )
                )
            else:
                streak.consecutive_fail_count = new_cnt
                streak.last_audit_id = audit.audit_id
                streak.last_baseline_id = baseline_id
                streak.updated_at = ts
        elif outcome in {"pass", "not_applicable"} and streak is not None:
            streak.consecutive_fail_count = 0
            streak.last_audit_id = audit.audit_id
            streak.last_baseline_id = baseline_id
            streak.updated_at = ts

        session.add(
            AuditBaselineItem(
                item_id=f"bli_{uuid4().hex[:16]}",
                baseline_id=baseline_id,
                audit_id=audit.audit_id,
                rule_id=ar.rule_id,
                weight_snapshot=ar.weight_snapshot,
                severity_snapshot=ar.severity_snapshot,
                rule_fingerprint=fp,
                final_outcome=outcome,
                is_repeat_failure=is_repeat,
            )
        )

        if outcome == "fail":
            task_id = f"tsk_{uuid4().hex[:16]}"
            spec = specs_by_rule[ar.rule_id]
            instruction = spec.instruction.strip()
            proof_req = spec.proof_requirement.strip()
            task_owner = spec.owner_user_id.strip()
            task_sev = spec.severity
            task_due = spec.due_at.astimezone(timezone.utc)
            session.add(
                CorrectiveTask(
                    task_id=task_id,
                    audit_id=audit.audit_id,
                    baseline_id=baseline_id,
                    company_id=audit.company_id,
                    outlet_id=audit.outlet_id,
                    rule_id=ar.rule_id,
                    owner_user_id=task_owner,
                    issued_by=actor_user_id,
                    revision=1,
                    status="open",
                    weight_snapshot=ar.weight_snapshot,
                    severity=task_sev,
                    instruction=instruction,
                    proof_requirement=proof_req,
                    due_at=task_due,
                    verified_credit_granted=False,
                    created_at=ts,
                )
            )
            task_ids.append(task_id)

    target_status = "correction_open" if task_ids else "closed"
    transition_audit_status(audit, target_status)
    audit.reviewed_at = ts
    audit.active_retake_due_at = None
    audit.summary_note = summary_note
    if target_status == "closed":
        audit.closed_at = ts

    if audit.outlet.assigned_dealer_user_id:
        emit_notification(
            session,
            recipient_user_id=audit.outlet.assigned_dealer_user_id,
            company_id=audit.company_id,
            audit_id=audit.audit_id,
            event_type="baseline_approved",
            priority="high" if task_ids else "normal",
            title=f"Audit Baseline Approved ({score.original_score_display}% - {score.original_grade})",
            body=(
                f"{len(task_ids)} corrective action(s) opened for audit {audit.audit_id}."
                if task_ids
                else f"Audit {audit.audit_id} passed with zero failed rules and is closed."
            ),
            dedupe_key=f"baseline:{baseline_id}:dealer",
            created_at=ts,
        )

    record_audit_event(
        session,
        audit_id=audit.audit_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type="baseline_approved",
        summary=f"Approved baseline score {score.original_score_display}% ({score.original_grade}); created {len(task_ids)} corrective tasks.",
        payload={
            "baseline_id": baseline_id,
            "original_score": score.original_score_display,
            "original_grade": score.original_grade,
            "task_ids": task_ids,
            "audit_status": target_status,
        },
        created_at=ts,
    )
    session.flush()
    return BaselineApprovalReceiptDto(
        baseline_id=baseline_id,
        audit_id=audit.audit_id,
        status=audit.status,
        revision=audit.revision,
        score=score,
        task_ids_created=task_ids,
        approved_at=ts,
    )


def supersede_unscorable_audit(
    session: Session,
    *,
    audit: Audit,
    payload: SupersedeAuditRequest,
    actor_user_id: str,
    actor_role: str,
    now: datetime | None = None,
) -> SupersedeAuditResponseDto:
    """Strictly supersede an unscorable (T=0) v3 audit and spawn a replacement v3 assignment."""
    ts = now or datetime.now(timezone.utc)
    if audit.lifecycle_version != "v3":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Only v3 lifecycle audits support unscorable replacement supersession.",
        )
    if audit.status in {"closed", "superseded", "correction_open", "review_completed"}:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Cannot supersede audit in '{audit.status}' status.",
        )

    decs = _load_current_decisions(session, audit.audit_id)
    non_exempt_count = sum(
        1
        for ar in audit.audit_rules
        if ar.rule_id not in decs or decs[ar.rule_id].final_outcome != "not_applicable"
    )
    if non_exempt_count > 0:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "AUDIT_IS_SCORABLE",
            "Cannot supersede a scorable audit (total scorable weight T > 0); complete normal review instead.",
        )

    new_version = (payload.checklist_version or audit.checklist_version).strip()
    checklist = session.get(Checklist, (audit.checklist_id, new_version))
    if checklist is None or checklist.status != "published":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Replacement checklist version must exist and be published.",
        )

    new_due = payload.new_due_at if payload.new_due_at.tzinfo else payload.new_due_at.replace(tzinfo=timezone.utc)
    if new_due <= ts:
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "VALIDATION_ERROR", "new_due_at must be in the future.")

    new_audit_id = f"aud_{uuid4().hex[:12]}"
    new_audit = Audit(
        audit_id=new_audit_id,
        company_id=audit.company_id,
        outlet_id=audit.outlet_id,
        checklist_id=checklist.checklist_id,
        checklist_version=checklist.version,
        assigned_auditor_user_id=audit.assigned_auditor_user_id,
        assigned_auditor_display_name=audit.assigned_auditor_display_name,
        status="assigned",
        lifecycle_version="v3",
        revision=1,
        supersedes_audit_id=audit.audit_id,
        due_at=new_due,
    )
    session.add(new_audit)
    session.flush()

    focus_map = {
        f.focus_area_id: f.title
        for f in session.execute(
            select(FocusArea).where(
                FocusArea.checklist_id == checklist.checklist_id,
                FocusArea.checklist_version == checklist.version,
            )
        ).scalars()
    }
    ref_ids = {cr.reference_image_id for cr in checklist.rules if cr.reference_image_id}
    ref_sha: dict[str, str] = {}
    if ref_ids:
        for ref in session.execute(
            select(ReferenceImage).where(ReferenceImage.reference_image_id.in_(ref_ids))
        ).scalars():
            ref_sha[ref.reference_image_id] = ref.sha256_hex

    for cr in sorted(checklist.rules, key=lambda r: (r.display_order, r.rule_id)):
        session.add(
            AuditRule(
                audit_id=new_audit_id,
                rule_id=cr.rule_id,
                checklist_id=checklist.checklist_id,
                checklist_version=checklist.version,
                title_snapshot=cr.title,
                category_snapshot=cr.category,
                criterion_snapshot=cr.criterion,
                required_view_snapshot=cr.required_view,
                evidence_required_snapshot=cr.evidence_required,
                weight_snapshot=cr.weight,
                severity_snapshot=cr.severity,
                na_eligible_snapshot=cr.na_eligible,
                reference_image_required_snapshot=cr.reference_image_required,
                reference_image_id_snapshot=cr.reference_image_id,
                display_order_snapshot=cr.display_order,
                focus_area_title_snapshot=focus_map.get(cr.focus_area_id) if cr.focus_area_id else None,
                source_question_id_snapshot=cr.source_question_id,
                verification_mode_snapshot=cr.verification_mode,
                reference_sha256_snapshot=ref_sha.get(cr.reference_image_id) if cr.reference_image_id else None,
                rule_fingerprint=cr.rule_fingerprint or "",
                latest_evidence_id=None,
                last_upload_sequence=0,
            )
        )

    transition_audit_status(audit, "superseded")
    audit.unscorable_at = ts
    audit.superseded_by_audit_id = new_audit_id
    audit.supersede_reason = payload.reason.strip()
    audit.revision += 1

    record_audit_event(
        session,
        audit_id=audit.audit_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type="audit_superseded",
        summary=f"Superseded unscorable audit by {new_audit_id}.",
        payload={"replacement_audit_id": new_audit_id, "reason": payload.reason.strip()},
        created_at=ts,
    )
    session.flush()
    return SupersedeAuditResponseDto(
        superseded_audit_id=audit.audit_id,
        superseded_revision=audit.revision,
        replacement_audit_id=new_audit_id,
        replacement_status=new_audit.status,
        replacement_due_at=new_due,
    )


def simulate_audit_score(
    session: Session,
    *,
    audit: Audit,
    payload: SimulateScoreRequest,
    require_baseline: bool = False,
) -> SimulateScoreResponseDto:
    """Pure read-only rational score simulator with zero persistent side effects."""
    baseline = session.execute(
        select(AuditBaseline).where(AuditBaseline.audit_id == audit.audit_id)
    ).scalar_one_or_none()
    if baseline is None and require_baseline:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "BASELINE_REQUIRED",
            "Score simulation is available only after baseline approval.",
        )

    raw_task_ids = list(payload.mark_task_ids_verified)
    if len(raw_task_ids) != len(set(raw_task_ids)):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            "Duplicate task IDs are not permitted in mark_task_ids_verified.",
        )

    decs = _load_current_decisions(session, audit.audit_id)
    overrides = {o.rule_id: o.simulated_outcome for o in payload.overrides}
    sim_verified_task_ids = set(raw_task_ids)

    if baseline is not None:
        items = (
            session.execute(
                select(AuditBaselineItem).where(AuditBaselineItem.baseline_id == baseline.baseline_id)
            )
            .scalars()
            .all()
        )
        all_tasks = (
            session.execute(
                select(CorrectiveTask).where(CorrectiveTask.audit_id == audit.audit_id)
            )
            .scalars()
            .all()
        )
        tasks_by_id = {t.task_id: t for t in all_tasks}
        for tid in sim_verified_task_ids:
            tk = tasks_by_id.get(tid)
            if tk is None:
                raise ApiError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "FOREIGN_TASK_NOT_ALLOWED",
                    f"Task '{tid}' does not belong to audit '{audit.audit_id}'.",
                )
            if tk.status == "resolved" or tk.verified_credit_granted:
                raise ApiError(
                    status.HTTP_409_CONFLICT,
                    "TASK_ALREADY_RESOLVED",
                    f"Task '{tid}' is already resolved.",
                )

        tasks_by_rule = {t.rule_id: t for t in all_tasks}
        base_tuples = []
        sim_tuples = []
        for it in items:
            task = tasks_by_rule.get(it.rule_id)
            base_cred = bool(task.verified_credit_granted) if (it.final_outcome == "fail" and task) else False
            base_tuples.append((it.weight_snapshot, it.final_outcome, base_cred))
            sim_outcome = overrides.get(it.rule_id, it.final_outcome)
            sim_cred = base_cred or (task is not None and task.task_id in sim_verified_task_ids)
            sim_tuples.append((it.weight_snapshot, sim_outcome, sim_cred))
        return SimulateScoreResponseDto(
            audit_id=audit.audit_id,
            baseline_score=compute_rational_score(base_tuples),
            simulated_score=compute_rational_score(sim_tuples),
        )

    if sim_verified_task_ids:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "FOREIGN_TASK_NOT_ALLOWED",
            "No baseline corrective tasks exist for this audit yet.",
        )

    base_tuples = []
    sim_tuples = []
    for ar in audit.audit_rules:
        d = decs.get(ar.rule_id)
        if d is None or d.final_outcome not in _TERMINAL_OUTCOMES:
            continue
        cur_outcome = str(d.final_outcome)
        base_tuples.append((ar.weight_snapshot, cur_outcome, False))
        sim_tuples.append((ar.weight_snapshot, overrides.get(ar.rule_id, cur_outcome), False))

    return SimulateScoreResponseDto(
        audit_id=audit.audit_id,
        baseline_score=compute_rational_score(base_tuples),
        simulated_score=compute_rational_score(sim_tuples),
    )


def build_task_dto(session: Session, task: CorrectiveTask) -> CorrectiveTaskDto:
    """Serialize CorrectiveTask with ordered proof attempts and verification decisions."""
    attempts = (
        session.execute(
            select(CorrectionProofAttempt)
            .where(CorrectionProofAttempt.task_id == task.task_id)
            .order_by(CorrectionProofAttempt.attempt_number.asc())
        )
        .scalars()
        .all()
    )
    decisions = (
        session.execute(
            select(ProofVerificationDecision)
            .where(ProofVerificationDecision.task_id == task.task_id)
            .order_by(ProofVerificationDecision.decided_at.asc())
        )
        .scalars()
        .all()
    )
    audit_row = session.get(Audit, task.audit_id)
    eligible_dealer = (
        resolve_eligible_task_dealer(session, audit=audit_row, fresh=True)
        if audit_row is not None
        else None
    )
    owner_eligible = (
        task.status == "resolved"
        or (eligible_dealer is not None and task.owner_user_id == eligible_dealer.user_id)
    )
    return CorrectiveTaskDto(
        task_id=task.task_id,
        audit_id=task.audit_id,
        baseline_id=task.baseline_id,
        outlet_id=task.outlet_id,
        rule_id=task.rule_id,
        owner_user_id=task.owner_user_id,
        issued_by=task.issued_by,
        revision=task.revision,
        status=task.status,  # type: ignore[arg-type]
        weight_snapshot=task.weight_snapshot,
        severity=task.severity,
        instruction=task.instruction,
        proof_requirement=task.proof_requirement,
        due_at=task.due_at,
        verified_credit_granted=task.verified_credit_granted,
        resolved_by=task.resolved_by,
        resolved_at=task.resolved_at,
        created_at=task.created_at,
        owner_eligible=owner_eligible,
        eligible_dealer_user_id=eligible_dealer.user_id if eligible_dealer else None,
        eligible_dealer_name=eligible_dealer.full_name if eligible_dealer else None,
        proof_attempts=[
            ProofAttemptDto(
                proof_id=a.proof_id,
                task_id=a.task_id,
                attempt_number=a.attempt_number,
                submitted_by=a.submitted_by,
                evidence_ids=list(a.evidence_ids or []),
                note=a.note,
                status=a.status,
                submitted_at=a.submitted_at,
            )
            for a in attempts
        ],
        decisions=[
            ProofVerificationDecisionDto(
                decision_id=d.decision_id,
                proof_id=d.proof_id,
                task_id=d.task_id,
                auditor_user_id=d.auditor_user_id,
                decision=d.decision,  # type: ignore[arg-type]
                reason=d.reason,
                decided_at=d.decided_at,
            )
            for d in decisions
        ],
    )


def submit_task_proof_attempt(
    session: Session,
    *,
    task: CorrectiveTask,
    audit: Audit,
    actor_user_id: str,
    evidence_ids: list[str],
    note: str | None,
    max_attempts: int = 3,
    now: datetime | None = None,
) -> tuple[CorrectiveTaskDto, str | None]:
    """Validate fresh correction-proof evidence and advance task -> awaiting_verification."""
    ts = now or datetime.now(timezone.utc)
    if task.status == "resolved":
        raise ApiError(status.HTTP_409_CONFLICT, "TASK_ALREADY_RESOLVED", "Corrective task is already resolved.")
    if task.status == "awaiting_verification":
        raise ApiError(status.HTTP_409_CONFLICT, "CONFLICT", "Task already has a pending proof awaiting verification.")

    unique_eids = list(dict.fromkeys(evidence_ids))
    ev_rows = (
        session.execute(
            select(Evidence).where(
                Evidence.audit_id == task.audit_id,
                Evidence.rule_id == task.rule_id,
                Evidence.evidence_id.in_(unique_eids),
            )
        )
        .scalars()
        .all()
    )
    if len(ev_rows) != len(unique_eids):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_PROOF_EVIDENCE",
            "Proof references missing or cross-audit/cross-rule evidence.",
        )
    non_proof = [e.evidence_id for e in ev_rows if e.evidence_purpose != "correction_proof"]
    if non_proof:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_PROOF_EVIDENCE",
            "Original submission evidence cannot be submitted as corrective proof; upload fresh proof photos.",
            details={"invalid_evidence_ids": non_proof},
        )
    # Prevent reusing evidence IDs already submitted on any prior proof attempt for this task.
    prior_attempts = (
        session.execute(
            select(CorrectionProofAttempt.evidence_ids).where(
                CorrectionProofAttempt.task_id == task.task_id
            )
        )
        .scalars()
        .all()
    )
    prior_eids: set[str] = set()
    for p_list in prior_attempts:
        if isinstance(p_list, list):
            prior_eids.update(str(x) for x in p_list if x)
    reused_prior = [eid for eid in unique_eids if eid in prior_eids]
    if reused_prior:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_PROOF_EVIDENCE",
            "Previously submitted or rejected proof evidence cannot be reused; upload fresh proof photo(s).",
            details={"reused_evidence_ids": reused_prior},
        )

    max_attempt = (
        session.scalar(
            select(func.coalesce(func.max(CorrectionProofAttempt.attempt_number), 0)).where(
                CorrectionProofAttempt.task_id == task.task_id
            )
        )
        or 0
    )
    proof_id = f"prf_{uuid4().hex[:16]}"
    attempt = CorrectionProofAttempt(
        proof_id=proof_id,
        task_id=task.task_id,
        audit_id=task.audit_id,
        attempt_number=max_attempt + 1,
        submitted_by=actor_user_id,
        evidence_ids=unique_eids,
        note=note,
        status="pending_verification",
        submitted_at=ts,
    )
    session.add(attempt)
    task.status = "awaiting_verification"
    task.revision += 1

    # Enqueue correction_comparison AI job when a non-manual submission exists on this audit
    ar_row = session.execute(
        select(AuditRule).where(AuditRule.audit_id == task.audit_id, AuditRule.rule_id == task.rule_id)
    ).scalar_one_or_none()
    job_id: str | None = None
    from auditra.models import Submission

    sub = session.execute(
        select(Submission)
        .where(Submission.audit_id == task.audit_id, Submission.status == "submitted")
        .order_by(Submission.submission_version.desc())
        .limit(1)
    ).scalar_one_or_none()
    if sub is not None and ar_row is not None:
        priv_disp = resolve_job_privacy_disposition(
            session, audit_id=task.audit_id, evidence_ids=unique_eids
        )
        job_id = f"job_{uuid4().hex[:16]}"
        session.add(
            AnalysisJob(
                job_id=job_id,
                submission_id=sub.submission_id,
                submission_version=sub.submission_version,
                audit_id=task.audit_id,
                rule_id=task.rule_id,
                job_purpose="correction_comparison",
                verification_mode=ar_row.verification_mode_snapshot,
                proof_id=proof_id,
                input_version=attempt.attempt_number,
                privacy_disposition=priv_disp,
                status="pending",
                attempt_count=0,
                max_attempts=max_attempts,
            )
        )

    emit_notification(
        session,
        recipient_user_id=audit.assigned_auditor_user_id,
        company_id=audit.company_id,
        audit_id=audit.audit_id,
        task_id=task.task_id,
        event_type="proof_submitted",
        priority="high",
        title=f"Correction Proof Submitted (Attempt #{attempt.attempt_number})",
        body=f"Dealer uploaded corrective proof for task {task.task_id} ({task.rule_id}).",
        dedupe_key=f"proof:{proof_id}:submitted",
        created_at=ts,
    )
    session.flush()
    return build_task_dto(session, task), job_id


def verify_task_proof_decision(
    session: Session,
    *,
    task: CorrectiveTask,
    audit: Audit,
    actor_user_id: str,
    proof_id: str,
    decision: str,
    reason: str,
    now: datetime | None = None,
) -> TaskDecisionReceiptDto:
    """Verify (accept/reject) pending correction proof, crediting weight at most once and closing audit when clear."""
    ts = now or datetime.now(timezone.utc)
    if task.status == "resolved":
        raise ApiError(status.HTTP_409_CONFLICT, "TASK_ALREADY_RESOLVED", "Corrective task is already resolved.")
    if task.status != "awaiting_verification":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "STALE_PROOF_TARGET",
            f"Task is in '{task.status}' status and has no proof awaiting verification.",
        )

    proof = session.execute(
        select(CorrectionProofAttempt)
        .where(
            CorrectionProofAttempt.proof_id == proof_id,
            CorrectionProofAttempt.task_id == task.task_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if proof is None or proof.status != "pending_verification":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "STALE_PROOF_TARGET",
            "Target proof_id does not match the active pending proof attempt.",
        )

    ver_dec = ProofVerificationDecision(
        decision_id=f"pvd_{uuid4().hex[:16]}",
        proof_id=proof.proof_id,
        task_id=task.task_id,
        auditor_user_id=actor_user_id,
        decision=decision,
        reason=reason.strip(),
        decided_at=ts,
    )
    session.add(ver_dec)

    if decision == "accept":
        proof.status = "accepted"
        task.status = "resolved"
        task.verified_credit_granted = True
        task.resolved_by = actor_user_id
        task.resolved_at = ts
        task.revision += 1
        session.flush()

        remaining_open = (
            session.scalar(
                select(func.count())
                .select_from(CorrectiveTask)
                .where(
                    CorrectiveTask.audit_id == audit.audit_id,
                    CorrectiveTask.status != "resolved",
                )
            )
            or 0
        )
        if remaining_open == 0:
            transition_audit_status(audit, "closed")
            audit.closed_at = ts
            audit.revision += 1
    else:
        proof.status = "rejected"
        task.status = "in_progress"
        task.verified_credit_granted = False
        task.revision += 1

    emit_notification(
        session,
        recipient_user_id=task.owner_user_id,
        company_id=audit.company_id,
        audit_id=audit.audit_id,
        task_id=task.task_id,
        event_type=f"proof_{decision}ed",
        priority="high" if decision == "reject" else "normal",
        title=f"Correction Proof {decision.title()}ed",
        body=reason.strip(),
        dedupe_key=f"proof:{proof.proof_id}:{decision}",
        created_at=ts,
    )
    record_audit_event(
        session,
        audit_id=audit.audit_id,
        actor_user_id=actor_user_id,
        actor_role="AUDITOR",
        event_type=f"task_proof_{decision}ed",
        summary=f"{decision.title()}ed correction proof for task {task.task_id}.",
        payload={"task_id": task.task_id, "proof_id": proof.proof_id, "audit_status": audit.status},
        created_at=ts,
    )
    session.flush()

    score = compute_current_audit_score(session, audit.audit_id)
    return TaskDecisionReceiptDto(
        task=build_task_dto(session, task),
        audit_status=audit.status,
        audit_revision=audit.revision,
        score=score,
    )
