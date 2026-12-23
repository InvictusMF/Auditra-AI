"""Human review workspace, independent decisions, N/A resolution, retakes, and completion endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, Response, status
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    require_csrf_and_origin,
)
from auditra.api.errors import ApiError
from auditra.models import (
    Account,
    AnalysisFinding,
    AnalysisJob,
    Audit,
    Evidence,
    HumanReviewDecision,
    NaRequest,
    RetakeRequest,
    Submission,
    SubmissionEvidence,
)
from auditra.schemas.batch3 import BaselineApprovalReceiptDto
from auditra.schemas.review import (
    AuditorReviewRuleDto,
    AuditorReviewWorkspaceDto,
    AuditorSubmissionVersionDto,
    CompleteReviewRequest,
    CompleteReviewResponse,
    DraftNaRequestItem,
    HumanDecisionDto,
    HumanDecisionRequest,
)
from auditra.services.audit_lifecycle import (
    build_analysis_job_dto,
    build_audit_detail_dto,
    build_audit_rule_dto,
    build_finding_b2_dto,
    build_human_decision_dto,
    build_retake_dto,
    build_uploaded_evidence_dto,
    record_audit_event,
    transition_audit_status,
)
from auditra.services.authorization import authorize_audit_read
from auditra.services.batch3_common import (
    canonical_request_hash,
    lookup_idempotency_replay,
    parse_strong_if_match,
    require_idempotency_key,
    save_idempotency_record,
    set_etag_header,
    verify_revision_precondition,
)
from auditra.services.corrections import execute_v3_baseline_approval

router = APIRouter(prefix="/api/v1/audits", tags=["reviews"])

_TERMINAL_OUTCOMES = frozenset({"pass", "fail", "not_applicable"})
_REVIEWABLE_AUDIT_STATUSES = frozenset({"submitted", "in_review", "resubmitted"})


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _authorize_review_read(
    session: Session,
    *,
    audit_id: str,
    auth: AuthenticatedContext,
) -> Audit:
    if auth.account.role == "DEALER":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Dealers cannot access the auditor review workspace.",
        )
    return authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )


def _verify_auditor_lock_ownership(
    session: Session,
    *,
    locked_audit: Audit,
    user_id: str,
) -> None:
    """Revalidate fresh account status and auditor assignment under PostgreSQL row lock."""
    fresh_account = session.execute(
        select(Account)
        .where(Account.user_id == user_id)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if fresh_account is None or fresh_account.status != "active":
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "UNAUTHENTICATED",
            "Authenticated account is no longer active.",
        )
    if fresh_account.role != "AUDITOR" or locked_audit.assigned_auditor_user_id != user_id:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only the currently assigned auditor may mutate this review.",
        )


def _authorize_assigned_auditor_mutation(
    session: Session,
    *,
    audit_id: str,
    auth: AuthenticatedContext,
) -> Audit:
    if auth.account.role != "AUDITOR":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only the assigned auditor may record review decisions or complete reviews.",
        )
    audit = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )
    if audit.assigned_auditor_user_id != auth.account.user_id:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only the currently assigned auditor may mutate this review.",
        )
    return audit


@router.get("/{audit_id}/review", response_model=AuditorReviewWorkspaceDto)
def get_review_workspace(
    audit_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> AuditorReviewWorkspaceDto:
    """Return nested review workspace (rules, evidence versions, jobs, findings, decisions, retakes)."""
    audit = _authorize_review_read(session, audit_id=audit_id, auth=auth)
    audit_detail = build_audit_detail_dto(session, audit, viewer_role=auth.account.role)

    submitted_subs = (
        session.execute(
            select(Submission)
            .where(Submission.audit_id == audit_id, Submission.status == "submitted")
            .order_by(Submission.submission_version.asc())
        )
        .scalars()
        .all()
    )

    manifest_rows = (
        session.execute(
            select(SubmissionEvidence, Evidence)
            .join(
                Evidence,
                and_(
                    Evidence.evidence_id == SubmissionEvidence.evidence_id,
                    Evidence.audit_id == SubmissionEvidence.audit_id,
                ),
            )
            .where(SubmissionEvidence.audit_id == audit_id)
            .order_by(Evidence.upload_sequence.asc())
        )
        .all()
    )

    jobs_all = (
        session.execute(
            select(AnalysisJob)
            .where(AnalysisJob.audit_id == audit_id)
            .order_by(AnalysisJob.submission_version.asc(), AnalysisJob.created_at.asc())
        )
        .scalars()
        .all()
    )
    job_by_sub_rule = {(j.submission_id, j.rule_id): j for j in jobs_all}

    findings_all = (
        session.execute(
            select(AnalysisFinding)
            .where(AnalysisFinding.audit_id == audit_id)
            .order_by(AnalysisFinding.created_at.asc())
        )
        .scalars()
        .all()
    )
    finding_by_job = {f.job_id: f for f in findings_all if f.job_id}

    na_all = (
        session.execute(select(NaRequest).where(NaRequest.audit_id == audit_id))
        .scalars()
        .all()
    )
    na_by_sub_rule = {(n.submission_id, n.rule_id): n for n in na_all}

    decisions_all = (
        session.execute(
            select(HumanReviewDecision)
            .where(HumanReviewDecision.audit_id == audit_id)
            .order_by(HumanReviewDecision.decided_at.desc(), HumanReviewDecision.decision_id.desc())
        )
        .scalars()
        .all()
    )
    retakes_all = (
        session.execute(
            select(RetakeRequest)
            .where(RetakeRequest.audit_id == audit_id)
            .order_by(RetakeRequest.created_at.desc())
        )
        .scalars()
        .all()
    )

    user_ids = {d.decided_by for d in decisions_all} | {r.requested_by for r in retakes_all}
    name_map: dict[str, str] = {}
    if user_ids:
        for acct in session.execute(select(Account).where(Account.user_id.in_(user_ids))).scalars():
            name_map[acct.user_id] = acct.full_name

    sub_version_map = {s.submission_id: s.submission_version for s in submitted_subs}
    ev_by_sub: dict[str, list] = {s.submission_id: [] for s in submitted_subs}
    ev_by_sub_rule: dict[tuple[str, str], list] = {}
    seen_ev_in_sub: dict[str, set[str]] = {s.submission_id: set() for s in submitted_subs}

    for se, ev in manifest_rows:
        sub_ver = sub_version_map.get(se.submission_id)
        if sub_ver is None:
            continue
        job = job_by_sub_rule.get((se.submission_id, se.rule_id))
        dto = build_uploaded_evidence_dto(
            ev,
            submission_id=se.submission_id,
            submission_version=sub_ver,
            processing_status=job.status if job else None,
        )
        ev_by_sub_rule.setdefault((se.submission_id, se.rule_id), []).append(dto)
        if ev.evidence_id not in seen_ev_in_sub[se.submission_id]:
            seen_ev_in_sub[se.submission_id].add(ev.evidence_id)
            ev_by_sub[se.submission_id].append(dto)

    submission_dtos = [
        AuditorSubmissionVersionDto(
            submission_id=s.submission_id,
            submission_version=s.submission_version,
            submission_type=s.submission_type,  # type: ignore[arg-type]
            submitted_at=s.submitted_at or s.updated_at or s.created_at,
            evidence_items=ev_by_sub.get(s.submission_id, []),
        )
        for s in submitted_subs
    ]

    rule_dtos: list[AuditorReviewRuleDto] = []
    incomplete_reasons: list[str] = []
    sorted_rules = sorted(
        audit.audit_rules,
        key=lambda r: (r.display_order_snapshot, r.rule_id),
    )

    for ar in sorted_rules:
        rid = ar.rule_id
        applicable_sub: Submission | None = None
        for sub in reversed(submitted_subs):
            if (
                (sub.submission_id, rid) in ev_by_sub_rule
                or (sub.submission_id, rid) in na_by_sub_rule
                or (sub.submission_id, rid) in job_by_sub_rule
            ):
                applicable_sub = sub
                break

        current_ev = (
            ev_by_sub_rule.get((applicable_sub.submission_id, rid), [])
            if applicable_sub is not None
            else []
        )
        historical_ev = []
        for sub in submitted_subs:
            if applicable_sub is not None and sub.submission_id == applicable_sub.submission_id:
                continue
            historical_ev.extend(ev_by_sub_rule.get((sub.submission_id, rid), []))

        na_row = (
            na_by_sub_rule.get((applicable_sub.submission_id, rid))
            if applicable_sub is not None
            else None
        )
        na_dto = (
            DraftNaRequestItem(
                rule_id=na_row.rule_id,
                reason=na_row.reason,
                status=na_row.status,  # type: ignore[arg-type]
                decision_reason=na_row.decision_reason,
            )
            if na_row is not None
            else None
        )

        job_row = (
            job_by_sub_rule.get((applicable_sub.submission_id, rid))
            if applicable_sub is not None
            else None
        )
        finding_row = finding_by_job.get(job_row.job_id) if job_row is not None else None

        rule_decisions = [
            build_human_decision_dto(d, decided_by_name=name_map.get(d.decided_by))
            for d in decisions_all
            if d.rule_id == rid
        ]
        current_decision = next((d for d in rule_decisions if d.is_current), None)
        rule_retakes = [
            build_retake_dto(rt, requested_by_name=name_map.get(rt.requested_by))
            for rt in retakes_all
            if rt.rule_id == rid
        ]

        has_open_retake = any(rt.status == "open" for rt in rule_retakes)
        if has_open_retake:
            incomplete_reasons.append(f"Rule '{rid}' has an open retake request.")
        elif current_decision is None or current_decision.final_outcome not in _TERMINAL_OUTCOMES:
            incomplete_reasons.append(f"Rule '{rid}' does not have a terminal human decision.")

        rule_dtos.append(
            AuditorReviewRuleDto(
                rule=build_audit_rule_dto(ar),
                current_submission_id=applicable_sub.submission_id if applicable_sub else None,
                current_submission_version=(
                    applicable_sub.submission_version if applicable_sub else None
                ),
                current_evidence=current_ev,
                historical_evidence=historical_ev,
                na_request=na_dto,
                analysis_job=build_analysis_job_dto(job_row) if job_row else None,
                finding=build_finding_b2_dto(finding_row) if finding_row else None,
                current_decision=current_decision,
                decision_history=rule_decisions,
                retakes=rule_retakes,
            )
        )

    can_complete = (
        audit.status in _REVIEWABLE_AUDIT_STATUSES
        and len(submitted_subs) > 0
        and len(incomplete_reasons) == 0
    )

    return AuditorReviewWorkspaceDto(
        audit=audit_detail,
        submissions=submission_dtos,
        rules=rule_dtos,
        can_complete_review=can_complete,
        incomplete_reasons=incomplete_reasons,
    )


@router.post("/{audit_id}/rules/{rule_id}/decision", response_model=HumanDecisionDto)
def record_human_rule_decision(
    audit_id: str,
    rule_id: str,
    payload: HumanDecisionRequest,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
) -> HumanDecisionDto:
    """Record an independent human auditor decision, N/A resolution, or retake request."""
    _authorize_assigned_auditor_mutation(session, audit_id=audit_id, auth=auth)

    locked_audit = session.execute(
        select(Audit)
        .where(Audit.audit_id == audit_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if locked_audit is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit not found.")
    _verify_auditor_lock_ownership(session, locked_audit=locked_audit, user_id=auth.account.user_id)
    if (
        locked_audit.status not in _REVIEWABLE_AUDIT_STATUSES
        and not (
            locked_audit.status == "retake_requested"
            and payload.decision_type == "request_retake"
        )
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Review decisions cannot be recorded while audit is in '{locked_audit.status}' status.",
        )

    audit_rule = next(
        (r for r in locked_audit.audit_rules if r.rule_id == rule_id),
        None,
    )
    if audit_rule is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit rule not found.")

    submitted_subs = (
        session.execute(
            select(Submission)
            .where(Submission.audit_id == audit_id, Submission.status == "submitted")
            .order_by(Submission.submission_version.desc())
        )
        .scalars()
        .all()
    )
    if not submitted_subs:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            "Audit has no submitted evidence package to review.",
        )

    target_sub: Submission | None = None
    for sub in submitted_subs:
        has_ev = (
            session.execute(
                select(SubmissionEvidence.evidence_id)
                .where(
                    SubmissionEvidence.submission_id == sub.submission_id,
                    SubmissionEvidence.rule_id == rule_id,
                )
                .limit(1)
            ).scalar_one_or_none()
            is not None
        )
        has_na = (
            session.execute(
                select(NaRequest.na_request_id)
                .where(
                    NaRequest.submission_id == sub.submission_id,
                    NaRequest.rule_id == rule_id,
                )
                .limit(1)
            ).scalar_one_or_none()
            is not None
        )
        if has_ev or has_na:
            target_sub = sub
            break
    if target_sub is None:
        target_sub = submitted_subs[0]

    reason = payload.reason.strip()
    dtype = payload.decision_type
    final_outcome = payload.final_outcome

    linked_ids = [eid.strip() for eid in payload.linked_evidence_ids if eid and eid.strip()]
    if linked_ids:
        found_ids = {
            eid
            for eid in session.execute(
                select(SubmissionEvidence.evidence_id)
                .join(
                    Evidence,
                    and_(
                        Evidence.evidence_id == SubmissionEvidence.evidence_id,
                        Evidence.audit_id == SubmissionEvidence.audit_id,
                        Evidence.rule_id == SubmissionEvidence.rule_id,
                    ),
                )
                .where(
                    SubmissionEvidence.submission_id == target_sub.submission_id,
                    SubmissionEvidence.audit_id == audit_id,
                    SubmissionEvidence.rule_id == rule_id,
                    SubmissionEvidence.evidence_id.in_(linked_ids),
                )
            ).scalars()
        }
        if found_ids != set(linked_ids):
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "linked_evidence_ids must belong to the reviewed rule and submission version.",
            )

    job = session.execute(
        select(AnalysisJob).where(
            AnalysisJob.submission_id == target_sub.submission_id,
            AnalysisJob.rule_id == rule_id,
            AnalysisJob.proof_id.is_(None),
        )
    ).scalar_one_or_none()
    finding = (
        session.execute(
            select(AnalysisFinding).where(AnalysisFinding.job_id == job.job_id)
        ).scalar_one_or_none()
        if job is not None
        else None
    )

    if dtype == "confirm_ai":
        if (
            finding is None
            or finding.processing_status != "completed"
            or finding.proposed_outcome not in {"pass", "fail"}
        ):
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "CONFLICT",
                "confirm_ai requires a completed AI finding with proposed_outcome 'pass' or 'fail'.",
            )
        final_outcome = finding.proposed_outcome  # type: ignore[assignment]
    elif dtype == "override_ai":
        if not reason:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "A reason is required when overriding an AI finding.",
            )
        if final_outcome not in {"pass", "fail"}:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "override_ai requires final_outcome 'pass' or 'fail'.",
            )
    elif dtype == "manual_decision":
        if final_outcome not in {"pass", "fail"}:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "manual_decision requires final_outcome 'pass' or 'fail'.",
            )
    elif dtype == "accept_na":
        if not audit_rule.na_eligible_snapshot:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "Rule is not eligible for N/A.",
            )
        na_req = session.execute(
            select(NaRequest).where(
                NaRequest.submission_id == target_sub.submission_id,
                NaRequest.rule_id == rule_id,
            )
        ).scalar_one_or_none()
        if na_req is None:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "CONFLICT",
                "No dealer N/A request exists for this rule.",
            )
        if not reason:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "A reason is required when accepting an N/A request.",
            )
        final_outcome = "not_applicable"
        na_req.status = "accepted"
        na_req.decided_by = auth.account.user_id
        na_req.decision_reason = reason
        na_req.decided_at = datetime.now(timezone.utc)
    elif dtype == "reject_na":
        na_req = session.execute(
            select(NaRequest).where(
                NaRequest.submission_id == target_sub.submission_id,
                NaRequest.rule_id == rule_id,
            )
        ).scalar_one_or_none()
        if na_req is None:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "CONFLICT",
                "No dealer N/A request exists for this rule.",
            )
        if not reason:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "A reason is required when rejecting an N/A request.",
            )
        final_outcome = None
        na_req.status = "rejected"
        na_req.decided_by = auth.account.user_id
        na_req.decision_reason = reason
        na_req.decided_at = datetime.now(timezone.utc)
    elif dtype == "request_retake":
        if not reason:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "A reason is required when requesting a retake.",
            )
        if payload.retake_due_at is None:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "retake_due_at is required when requesting a retake.",
            )
        retake_due = _as_utc(payload.retake_due_at)
        if retake_due <= datetime.now(timezone.utc):
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "retake_due_at must be in the future.",
            )
        final_outcome = None

    now = datetime.now(timezone.utc)

    previous_current = (
        session.execute(
            select(HumanReviewDecision).where(
                HumanReviewDecision.audit_id == audit_id,
                HumanReviewDecision.rule_id == rule_id,
                HumanReviewDecision.is_current.is_(True),
            )
        )
        .scalars()
        .all()
    )
    for prev in previous_current:
        prev.is_current = False
    session.flush()

    decision = HumanReviewDecision(
        decision_id=f"dec_{uuid4().hex[:14]}",
        audit_id=audit_id,
        rule_id=rule_id,
        submission_id=target_sub.submission_id,
        submission_version=target_sub.submission_version,
        finding_id=finding.finding_id if finding is not None else None,
        decision_type=dtype,
        final_outcome=final_outcome,
        reason=reason or None,
        linked_evidence_ids=linked_ids,
        decided_by=auth.account.user_id,
        decided_at=now,
        is_current=True,
    )
    session.add(decision)
    session.flush()

    if final_outcome in _TERMINAL_OUTCOMES:
        resubmitted_retakes = (
            session.execute(
                select(RetakeRequest).where(
                    RetakeRequest.audit_id == audit_id,
                    RetakeRequest.rule_id == rule_id,
                    RetakeRequest.status == "resubmitted",
                )
            )
            .scalars()
            .all()
        )
        for rt in resubmitted_retakes:
            rt.status = "resolved"

    if dtype == "request_retake":
        existing_open = session.execute(
            select(RetakeRequest).where(
                RetakeRequest.audit_id == audit_id,
                RetakeRequest.rule_id == rule_id,
                RetakeRequest.status == "open",
            )
        ).scalar_one_or_none()
        if existing_open is not None:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "CONFLICT",
                f"An open retake request already exists for rule '{rule_id}'.",
            )
        assert payload.retake_due_at is not None
        retake_due = _as_utc(payload.retake_due_at)
        retake_row = RetakeRequest(
            retake_id=f"rtk_{uuid4().hex[:14]}",
            audit_id=audit_id,
            rule_id=rule_id,
            submission_id=target_sub.submission_id,
            requested_by=auth.account.user_id,
            reason=reason,
            retake_due_at=retake_due,
            status="open",
            resolved_submission_id=None,
            created_at=now,
        )
        session.add(retake_row)
        transition_audit_status(locked_audit, "retake_requested")
        if locked_audit.active_retake_due_at is None or retake_due < _as_utc(
            locked_audit.active_retake_due_at
        ):
            locked_audit.active_retake_due_at = retake_due
        record_audit_event(
            session,
            audit_id=audit_id,
            actor_user_id=auth.account.user_id,
            actor_role=auth.account.role,
            event_type="retake_requested",
            summary=f"Requested retake for {rule_id}.",
            payload={
                "retake_id": retake_row.retake_id,
                "rule_id": rule_id,
                "retake_due_at": retake_due.isoformat().replace("+00:00", "Z"),
                "reason": reason,
            },
            created_at=now,
        )
    else:
        if locked_audit.status in {"submitted", "resubmitted"}:
            transition_audit_status(locked_audit, "in_review")
        event_type = (
            "na_decision_recorded"
            if dtype in {"accept_na", "reject_na"}
            else "human_decision_recorded"
        )
        record_audit_event(
            session,
            audit_id=audit_id,
            actor_user_id=auth.account.user_id,
            actor_role=auth.account.role,
            event_type=event_type,
            summary=f"Recorded {dtype} for {rule_id}.",
            payload={
                "decision_id": decision.decision_id,
                "rule_id": rule_id,
                "decision_type": dtype,
                "final_outcome": final_outcome,
            },
            created_at=now,
        )

    session.commit()
    return build_human_decision_dto(decision, decided_by_name=auth.account.full_name)


@router.post("/{audit_id}/complete-review", response_model=CompleteReviewResponse | BaselineApprovalReceiptDto)
def complete_audit_review(
    audit_id: str,
    response: Response,
    payload: CompleteReviewRequest | None = None,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
):
    """Complete initial audit review (v2) or immutable baseline approval + corrective task generation (v3)."""
    _authorize_assigned_auditor_mutation(session, audit_id=audit_id, auth=auth)

    locked_audit = session.execute(
        select(Audit)
        .where(Audit.audit_id == audit_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if locked_audit is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit not found.")
    _verify_auditor_lock_ownership(session, locked_audit=locked_audit, user_id=auth.account.user_id)

    if locked_audit.lifecycle_version == "v3":
        idem_key = require_idempotency_key(idempotency_key)
        note_val = payload.summary_note.strip() if payload and payload.summary_note and payload.summary_note.strip() else None
        task_specs_val = payload.task_specs if payload else None
        req_hash = canonical_request_hash({
            "audit_id": audit_id,
            "summary_note": note_val,
            "task_specs": [s.model_dump(mode="json") for s in task_specs_val] if task_specs_val is not None else None,
        })
        replay = lookup_idempotency_replay(
            session,
            company_id=locked_audit.company_id,
            actor_user_id=auth.account.user_id,
            endpoint_key="complete_review",
            resource_id=audit_id,
            idempotency_key=idem_key,
            request_fingerprint=req_hash,
        )
        if replay is not None:
            return replay

        expected_rev = parse_strong_if_match(if_match)
        verify_revision_precondition(expected_rev, locked_audit.revision, resource="audit")
        receipt = execute_v3_baseline_approval(
            session,
            audit=locked_audit,
            actor_user_id=auth.account.user_id,
            actor_role=auth.account.role,
            summary_note=note_val,
            task_specs=task_specs_val,
        )
        save_idempotency_record(
            session,
            company_id=locked_audit.company_id,
            actor_user_id=auth.account.user_id,
            endpoint_key="complete_review",
            resource_id=audit_id,
            idempotency_key=idem_key,
            request_fingerprint=req_hash,
            response_status=status.HTTP_200_OK,
            response_body=receipt.model_dump(mode="json"),
        )
        session.commit()
        set_etag_header(response, receipt.revision)
        return receipt

    if locked_audit.status not in _REVIEWABLE_AUDIT_STATUSES:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Cannot complete review while audit is in '{locked_audit.status}' status.",
        )

    open_retakes = (
        session.execute(
            select(RetakeRequest).where(
                RetakeRequest.audit_id == audit_id,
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
            "Cannot complete review while open retake requests remain.",
        )

    current_decisions = {
        d.rule_id: d
        for d in session.execute(
            select(HumanReviewDecision).where(
                HumanReviewDecision.audit_id == audit_id,
                HumanReviewDecision.is_current.is_(True),
            )
        ).scalars()
    }
    missing = [
        r.rule_id
        for r in locked_audit.audit_rules
        if r.rule_id not in current_decisions
        or current_decisions[r.rule_id].final_outcome not in _TERMINAL_OUTCOMES
    ]
    if missing:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "REVIEW_INCOMPLETE",
            f"All rules must have terminal human decisions before completion (missing: {', '.join(sorted(missing))}).",
        )

    for rt in (
        session.execute(
            select(RetakeRequest).where(
                RetakeRequest.audit_id == audit_id,
                RetakeRequest.status == "resubmitted",
            )
        )
        .scalars()
        .all()
    ):
        rt.status = "resolved"

    now = datetime.now(timezone.utc)
    transition_audit_status(locked_audit, "review_completed")
    locked_audit.reviewed_at = now
    locked_audit.active_retake_due_at = None
    locked_audit.summary_note = (
        payload.summary_note.strip()
        if payload and payload.summary_note and payload.summary_note.strip()
        else None
    )

    record_audit_event(
        session,
        audit_id=audit_id,
        actor_user_id=auth.account.user_id,
        actor_role=auth.account.role,
        event_type="review_completed",
        summary="Completed initial audit review.",
        payload={"reviewed_at": now.isoformat().replace("+00:00", "Z")},
        created_at=now,
    )
    session.commit()
    return CompleteReviewResponse(status="review_completed")
