"""Tests for the isolated Batch 1 and Batch 2 vision contracts and JSON examples."""

from datetime import datetime, timezone
import json
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from auditra.vision.contracts import (
    AnalysisJobInput,
    AnalysisJobResult,
    AnalysisRequest,
    BoundingRegion,
    EvidenceInput,
    MultiRuleVisionService,
    ProcessingStatus,
    ProposedFinding,
    ProposedFindingV2,
    ProposedOutcome,
    QualityWarning,
    QualityWarningCode,
    ReferenceImageInput,
    VisionAnalyzer,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = REPO_ROOT / "contracts" / "batch-1" / "examples"


def test_vision_contract_imports_without_framework_db_or_sdk() -> None:
    code = (
        "import sys; "
        "import auditra.vision.contracts as c; "
        "forbidden = {'fastapi', 'sqlalchemy', 'psycopg', 'google.genai'}; "
        "loaded = forbidden.intersection(sys.modules); "
        "assert not loaded, f'Unexpected imports: {loaded}'; "
        "assert hasattr(c, 'ProposedFinding')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_proposed_finding_fixture_matches_python_contract_and_ids() -> None:
    assigned = json.loads((EXAMPLES_DIR / "assigned-audit.json").read_text(encoding="utf-8"))
    uploaded = json.loads((EXAMPLES_DIR / "uploaded-evidence.json").read_text(encoding="utf-8"))
    finding_raw = json.loads((EXAMPLES_DIR / "proposed-finding.json").read_text(encoding="utf-8"))

    finding = ProposedFinding.model_validate(finding_raw)

    assert finding.advisory_only is True
    assert finding.processing_status == ProcessingStatus.COMPLETED
    assert finding.proposed_outcome == ProposedOutcome.INSUFFICIENT_EVIDENCE
    assert finding.audit_id == assigned["audit_id"] == uploaded["audit_id"]
    assert finding.rule_id == assigned["rules"][0]["rule_id"] == uploaded["rule_id"]
    assert finding.evidence_id == uploaded["evidence_id"]


def test_pending_and_unavailable_states_cannot_carry_an_outcome() -> None:
    with pytest.raises(ValidationError):
        ProposedFinding(
            finding_id="fnd_1",
            audit_id="aud_1",
            rule_id="rule_counter_unobstructed",
            evidence_id="ev_1",
            processing_status=ProcessingStatus.PENDING,
            proposed_outcome=ProposedOutcome.PASS,
            observation="Pending jobs must not include an outcome.",
        )

    pending = ProposedFinding(
        finding_id="fnd_1",
        audit_id="aud_1",
        rule_id="rule_counter_unobstructed",
        evidence_id="ev_1",
        processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
        proposed_outcome=None,
        observation="Vision provider is temporarily unreachable.",
    )
    assert pending.proposed_outcome is None


def test_completed_status_requires_proposed_outcome() -> None:
    with pytest.raises(ValidationError):
        ProposedFinding(
            finding_id="fnd_2",
            audit_id="aud_1",
            rule_id="rule_counter_unobstructed",
            evidence_id="ev_2",
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=None,
            observation="Completed jobs require an outcome.",
        )


def test_analysis_request_and_protocol_contract() -> None:
    class StubAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            return ProposedFinding(
                finding_id="fnd_stub",
                audit_id=request.audit_id,
                rule_id=request.rule_id,
                evidence_id=request.evidence_id,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.NEEDS_REVIEW,
                observation="Stub check completed for contract verification.",
            )

    analyzer: VisionAnalyzer = StubAnalyzer()
    req = AnalysisRequest(
        audit_id="aud_2026_12_voltra_s17",
        rule_id="rule_counter_unobstructed",
        rule_criterion="Counter and approach must be clear.",
        required_view="Full counter and customer approach.",
        evidence_id="ev_20261211_s17_counter_01",
        image_bytes=b"\xff\xd8\xff\xe0stub-jpeg",
        media_type="image/jpeg",
    )
    finding = analyzer.analyze(req)
    assert finding.proposed_outcome == ProposedOutcome.NEEDS_REVIEW


def test_batch2_contracts_import_without_framework_db_or_sdk() -> None:
    code = (
        "import sys; "
        "import auditra.vision as v; "
        "import auditra.vision.contracts as c; "
        "forbidden = {'fastapi', 'sqlalchemy', 'psycopg', 'google.genai'}; "
        "loaded = forbidden.intersection(sys.modules); "
        "assert not loaded, f'Unexpected imports: {loaded}'; "
        "symbols = ('QualityWarningCode', 'QualityWarning', 'BoundingRegion', "
        "'EvidenceInput', 'ReferenceImageInput', 'AnalysisJobInput', "
        "'ProposedFindingV2', 'AnalysisJobResult', 'MultiRuleVisionService'); "
        "assert all(hasattr(c, sym) and hasattr(v, sym) for sym in symbols)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_quality_warning_enum_and_validation() -> None:
    assert [member.value for member in QualityWarningCode] == [
        "low_resolution",
        "blurry",
        "too_dark",
        "too_bright",
        "framing_warning",
        "ambiguous_view",
    ]
    warning = QualityWarning(
        code=QualityWarningCode.TOO_DARK,
        guidance="Retake the photograph with better lighting.",
    )
    assert warning.severity == "warning"

    with pytest.raises(ValidationError):
        QualityWarning(code=QualityWarningCode.BLURRY, guidance="   ")
    with pytest.raises(ValidationError):
        QualityWarning(code=QualityWarningCode.BLURRY, guidance="x" * 241)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"x_min": -0.01, "y_min": 0.1, "x_max": 0.5, "y_max": 0.5},
        {"x_min": 0.1, "y_min": 0.1, "x_max": 1.01, "y_max": 0.5},
        {"x_min": 0.5, "y_min": 0.1, "x_max": 0.5, "y_max": 0.5},
        {"x_min": 0.6, "y_min": 0.1, "x_max": 0.4, "y_max": 0.5},
        {"x_min": 0.1, "y_min": 0.7, "x_max": 0.5, "y_max": 0.7},
        {"x_min": 0.1, "y_min": 0.8, "x_max": 0.5, "y_max": 0.4},
        {"x_min": float("nan"), "y_min": 0.1, "x_max": 0.5, "y_max": 0.5},
        {"evidence_id": "   ", "label": "Box", "x_min": 0.1, "y_min": 0.1, "x_max": 0.5, "y_max": 0.5},
        {"evidence_id": "ev_1", "label": "   ", "x_min": 0.1, "y_min": 0.1, "x_max": 0.5, "y_max": 0.5},
    ],
)
def test_bounding_region_rejects_invalid_coordinates_and_labels(kwargs: dict[str, object]) -> None:
    payload: dict[str, object] = {
        "evidence_id": "ev_1",
        "label": "Obstructing boxes",
    }
    payload.update(kwargs)
    with pytest.raises(ValidationError):
        BoundingRegion(**payload)  # type: ignore[arg-type]


def test_analysis_job_input_allows_empty_evidence_and_rejects_duplicates() -> None:
    empty_job = AnalysisJobInput(
        job_id="job_1",
        audit_id="aud_1",
        submission_id="sub_1",
        submission_version=1,
        rule_id="rule_counter_unobstructed",
        rule_version="2.0.0",
        rule_category="store_operations",
        rule_criterion="Counter and approach must remain clear.",
        required_view="Full counter and customer approach.",
        na_eligible=False,
        evidence_items=[],
        reference_image=ReferenceImageInput(
            reference_image_id="ref_1",
            image_bytes=b"\xff\xd8\xff\xe0ref",
            media_type="image/jpeg",
        ),
        prompt_version="b2-v1.0",
    )
    assert empty_job.evidence_items == []
    assert empty_job.reference_image is not None

    with pytest.raises(ValidationError):
        AnalysisJobInput(
            job_id="job_2",
            audit_id="aud_1",
            submission_id="sub_1",
            submission_version=1,
            rule_id="rule_counter_unobstructed",
            rule_version="2.0.0",
            rule_category="store_operations",
            rule_criterion="Counter and approach must remain clear.",
            required_view="Full counter and customer approach.",
            evidence_items=[
                EvidenceInput(evidence_id="ev_dup", image_bytes=b"1", media_type="image/jpeg"),
                EvidenceInput(evidence_id="ev_dup", image_bytes=b"2", media_type="image/png"),
            ],
        )


def test_proposed_finding_v2_and_job_result_invariants() -> None:
    completed_at = datetime(2026, 12, 15, 10, 55, 0, tzinfo=timezone.utc)
    finding = ProposedFindingV2(
        finding_id="fnd_v2_1",
        job_id="job_1",
        audit_id="aud_1",
        rule_id="rule_counter_unobstructed",
        submission_id="sub_1",
        submission_version=1,
        evidence_ids=["ev_1"],
        processing_status=ProcessingStatus.COMPLETED,
        proposed_outcome=ProposedOutcome.FAIL,
        observation="Boxes obstruct the customer approach path.",
        bounding_regions=[
            BoundingRegion(
                evidence_id="ev_1",
                label="Obstructing boxes",
                x_min=0.18,
                y_min=0.42,
                x_max=0.64,
                y_max=0.88,
            )
        ],
        quality_warnings=[
            QualityWarning(
                code=QualityWarningCode.TOO_DARK,
                guidance="Retake the photograph with better lighting.",
            )
        ],
        model_name="gemini-4-hydrogen",
        prompt_version="b2-v1.0",
        completed_at=completed_at,
    )
    dumped = json.loads(finding.model_dump_json())
    assert dumped["advisory_only"] is True
    assert dumped["completed_at"] == "2026-12-15T10:55:00Z"

    result = AnalysisJobResult(
        finding=finding,
        error_code=None,
        retryable=False,
        latency_ms=1250,
    )
    assert result.error_code is None

    # Unauthorized evidence_id in bounding_regions must be rejected.
    with pytest.raises(ValidationError):
        ProposedFindingV2(
            finding_id="fnd_v2_bad_ref",
            job_id="job_1",
            audit_id="aud_1",
            rule_id="rule_counter_unobstructed",
            submission_id="sub_1",
            submission_version=1,
            evidence_ids=["ev_1"],
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=ProposedOutcome.FAIL,
            observation="Boxes obstruct the counter.",
            bounding_regions=[
                BoundingRegion(
                    evidence_id="ev_other",
                    label="Boxes",
                    x_min=0.1,
                    y_min=0.1,
                    x_max=0.5,
                    y_max=0.5,
                )
            ],
        )

    # Completed result cannot carry error_code or retryable=True.
    with pytest.raises(ValidationError):
        AnalysisJobResult(finding=finding, error_code="timeout", retryable=False)
    with pytest.raises(ValidationError):
        AnalysisJobResult(finding=finding, error_code=None, retryable=True)

    # Failed finding cannot be retryable and requires error_code.
    failed_finding = ProposedFindingV2(
        finding_id="fnd_v2_fail",
        job_id="job_1",
        audit_id="aud_1",
        rule_id="rule_counter_unobstructed",
        submission_id="sub_1",
        submission_version=1,
        evidence_ids=["ev_1"],
        processing_status=ProcessingStatus.FAILED,
        proposed_outcome=None,
        observation="Malformed provider JSON.",
    )
    with pytest.raises(ValidationError):
        AnalysisJobResult(finding=failed_finding, error_code="malformed_json", retryable=True)
    with pytest.raises(ValidationError):
        AnalysisJobResult(finding=failed_finding, error_code=None, retryable=False)

    # Provider unavailable requires error_code and allows retryable=True or False.
    unavailable_finding = ProposedFindingV2(
        finding_id="fnd_v2_unavail",
        job_id="job_1",
        audit_id="aud_1",
        rule_id="rule_counter_unobstructed",
        submission_id="sub_1",
        submission_version=1,
        evidence_ids=["ev_1"],
        processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
        proposed_outcome=None,
        observation="Vision provider timed out.",
    )
    with pytest.raises(ValidationError):
        AnalysisJobResult(finding=unavailable_finding, error_code=None, retryable=True)
    retryable_result = AnalysisJobResult(
        finding=unavailable_finding,
        error_code="timeout",
        retryable=True,
        latency_ms=30000,
    )
    assert retryable_result.retryable is True

    # Completed finding invariants, observation length, and advisory_only=True.
    with pytest.raises(ValidationError):
        ProposedFindingV2(
            finding_id="fnd_v2_missing_outcome",
            job_id="job_1",
            audit_id="aud_1",
            rule_id="rule_counter_unobstructed",
            submission_id="sub_1",
            submission_version=1,
            evidence_ids=["ev_1"],
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=None,
            observation="Outcome missing.",
        )
    with pytest.raises(ValidationError):
        ProposedFindingV2(
            finding_id="fnd_v2_non_completed_outcome",
            job_id="job_1",
            audit_id="aud_1",
            rule_id="rule_counter_unobstructed",
            submission_id="sub_1",
            submission_version=1,
            evidence_ids=["ev_1"],
            processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
            proposed_outcome=ProposedOutcome.PASS,
            observation="Non-completed cannot carry outcome.",
        )
    with pytest.raises(ValidationError):
        ProposedFindingV2(
            finding_id="fnd_v2_long_obs",
            job_id="job_1",
            audit_id="aud_1",
            rule_id="rule_counter_unobstructed",
            submission_id="sub_1",
            submission_version=1,
            evidence_ids=["ev_1"],
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=ProposedOutcome.PASS,
            observation="x" * 501,
        )
    with pytest.raises(ValidationError):
        ProposedFindingV2(
            finding_id="fnd_v2_adv_false",
            job_id="job_1",
            audit_id="aud_1",
            rule_id="rule_counter_unobstructed",
            submission_id="sub_1",
            submission_version=1,
            evidence_ids=["ev_1"],
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=ProposedOutcome.PASS,
            observation="Valid.",
            advisory_only=False,  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        AnalysisJobResult(finding=finding, error_code=None, retryable=False, latency_ms=-1)

    class _StubService:
        def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id="fnd_stub_v2",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[item.evidence_id for item in job.evidence_items],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.INSUFFICIENT_EVIDENCE,
                    observation="No evidence supplied.",
                    prompt_version=job.prompt_version,
                ),
                error_code=None,
                retryable=False,
                latency_ms=0,
            )

    svc: MultiRuleVisionService = _StubService()
    stub_res = svc.analyze_job(
        AnalysisJobInput(
            job_id="job_stub",
            audit_id="aud_1",
            submission_id="sub_1",
            submission_version=1,
            rule_id="rule_1",
            rule_version="1.0.0",
            rule_category="store_operations",
            rule_criterion="Criterion.",
            required_view="View.",
        )
    )
    assert stub_res.finding.proposed_outcome == ProposedOutcome.INSUFFICIENT_EVIDENCE
