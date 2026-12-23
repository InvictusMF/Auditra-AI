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
    JobPurpose,
    MultiRuleVisionService,
    ProcessingStatus,
    ProposedFinding,
    ProposedFindingV2,
    ProposedOutcome,
    QualityWarning,
    QualityWarningCode,
    ReferenceImageInput,
    VerificationMode,
    VisionAnalyzer,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = REPO_ROOT / "contracts" / "batch-1" / "examples"
BATCH2_CONTRACTS_DIR = REPO_ROOT / "contracts" / "batch-2"
BATCH2_SCHEMAS_DIR = BATCH2_CONTRACTS_DIR / "schemas"
BATCH2_EXAMPLES_DIR = BATCH2_CONTRACTS_DIR / "examples"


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
    assert stub_res.token_usage is None


def test_token_usage_contract_validation_and_total_consistency() -> None:
    from auditra.vision.contracts import TokenUsage

    # Missing fields stay None without fabricated zeros
    empty_usage = TokenUsage()
    assert empty_usage.input_token_count is None
    assert empty_usage.output_token_count is None
    assert empty_usage.total_token_count is None
    assert empty_usage.cost_usd is None

    # Complete & thinking-augmented totals are valid
    valid_usage = TokenUsage(
        input_token_count=400,
        output_token_count=75,
        total_token_count=510,
        cost_usd=None,
    )
    assert valid_usage.total_token_count == 510

    # Booleans, negatives, and inconsistent total (< input + output) fail validation
    with pytest.raises(ValidationError):
        TokenUsage(input_token_count=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        TokenUsage(output_token_count=-1)
    with pytest.raises(ValidationError):
        TokenUsage(cost_usd=-0.01)
    with pytest.raises(ValidationError):
        TokenUsage(input_token_count=100, output_token_count=50, total_token_count=120)


def test_batch2_json_schemas_match_live_pydantic_models_and_error_taxonomy() -> None:
    from pydantic import TypeAdapter

    from auditra.vision import service
    from auditra.vision.contracts import TokenUsage

    model_expectations = [
        ("analysis-job-input.schema.json", AnalysisJobInput, "in-process-python"),
        (
            "analysis-job-result.schema.json",
            AnalysisJobResult,
            "in-process-python-and-json-transport",
        ),
        (
            "proposed-finding-v2.schema.json",
            ProposedFindingV2,
            "in-process-python-and-json-transport",
        ),
        (
            "quality-warning.schema.json",
            QualityWarning,
            "in-process-python-and-json-transport",
        ),
        (
            "bounding-region.schema.json",
            BoundingRegion,
            "in-process-python-and-json-transport",
        ),
        ("evidence-input.schema.json", EvidenceInput, "in-process-python"),
        ("reference-image-input.schema.json", ReferenceImageInput, "in-process-python"),
        ("token-usage.schema.json", TokenUsage, "in-process-python-and-json-transport"),
    ]

    extended_b3_properties: dict[str, set[str]] = {
        "analysis-job-input.schema.json": {
            "job_purpose",
            "verification_mode",
            "proof_id",
            "approved_instruction",
            "original_evidence_items",
        },
        "proposed-finding-v2.schema.json": {
            "job_purpose",
            "proof_id",
        },
    }

    for filename, model_cls, expected_boundary in model_expectations:
        schema_path = BATCH2_SCHEMAS_DIR / filename
        assert schema_path.is_file(), f"Missing Batch 2 schema: {schema_path}"
        doc = json.loads(schema_path.read_text(encoding="utf-8"))
        assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert doc["x-contract-version"] == "b2-v1"
        assert doc["x-contract-boundary"] == expected_boundary
        stripped = {
            k: v
            for k, v in doc.items()
            if k not in {"$schema", "$id", "x-contract-version", "x-contract-boundary", "x-notes"}
        }
        live_schema = model_cls.model_json_schema()
        if filename in extended_b3_properties or filename == "analysis-job-result.schema.json":
            expected_extra = extended_b3_properties.get(filename, set())
            b2_props = stripped.get("properties", {})
            live_props = live_schema.get("properties", {})
            for prop_name, prop_schema in b2_props.items():
                assert live_props.get(prop_name) == prop_schema, (
                    f"Backward-incompatible property drift in {filename}:{prop_name}"
                )
            assert set(live_props.keys()) - set(b2_props.keys()) == expected_extra
            assert live_schema.get("required") == stripped.get("required")
            b2_defs = stripped.get("$defs", {})
            live_defs = live_schema.get("$defs", {})
            for def_name, def_schema in b2_defs.items():
                if def_name == "ProposedFindingV2":
                    for f_prop, f_schema in def_schema["properties"].items():
                        assert live_defs[def_name]["properties"].get(f_prop) == f_schema
                    assert set(live_defs[def_name]["properties"].keys()) - set(
                        def_schema["properties"].keys()
                    ) == extended_b3_properties["proposed-finding-v2.schema.json"]
                    assert live_defs[def_name].get("required") == def_schema.get("required")
                else:
                    assert live_defs.get(def_name) == def_schema
        else:
            assert stripped == live_schema, f"Schema drift detected in {filename}"

    enum_expectations = [
        ("processing-status.schema.json", ProcessingStatus),
        ("proposed-outcome.schema.json", ProposedOutcome),
        ("quality-warning-code.schema.json", QualityWarningCode),
    ]
    for filename, enum_type in enum_expectations:
        schema_path = BATCH2_SCHEMAS_DIR / filename
        assert schema_path.is_file(), f"Missing Batch 2 enum schema: {schema_path}"
        doc = json.loads(schema_path.read_text(encoding="utf-8"))
        assert doc["x-contract-version"] == "b2-v1"
        stripped = {
            k: v
            for k, v in doc.items()
            if k not in {"$schema", "$id", "x-contract-version", "x-contract-boundary", "x-notes"}
        }
        assert stripped == TypeAdapter(enum_type).json_schema()

    taxonomy = json.loads((BATCH2_SCHEMAS_DIR / "error-taxonomy.schema.json").read_text(encoding="utf-8"))
    branches = {branch["title"]: branch["properties"] for branch in taxonomy["oneOf"]}
    assert set(branches["TransientProviderUnavailable"]["error_code"]["enum"]) == set(
        service.TRANSIENT_PROVIDER_ERROR_CODES
    )
    assert branches["TransientProviderUnavailable"]["retryable"]["const"] is True
    assert set(branches["PermanentProviderUnavailable"]["error_code"]["enum"]) == set(
        service.PERMANENT_PROVIDER_ERROR_CODES
    )
    assert branches["PermanentProviderUnavailable"]["retryable"]["const"] is False
    assert set(branches["NonRetryableFailure"]["error_code"]["enum"]) == set(
        service.FAILURE_ERROR_CODES
    )
    assert branches["NonRetryableFailure"]["retryable"]["const"] is False


def test_batch2_example_payloads_validate_against_models_and_error_taxonomy() -> None:
    from auditra.vision import service

    finding_raw = (
        BATCH2_EXAMPLES_DIR / "finding-quality-warnings-and-regions.json"
    ).read_text(encoding="utf-8")
    finding_payload = json.loads(finding_raw)
    finding = ProposedFindingV2.model_validate(finding_payload)
    assert finding.advisory_only is True
    assert len(finding.bounding_regions) == 1
    assert len(finding.quality_warnings) == 2
    assert finding_payload["completed_at"].endswith("Z")

    result_files = [
        "analysis-job-success.json",
        "failure-missing-reference-image.json",
        "failure-provider-retryable.json",
        "failure-provider-non-retryable.json",
        "result-token-usage-unavailable.json",
        "result-token-usage-available.json",
    ]
    parsed_results: dict[str, AnalysisJobResult] = {}
    for filename in result_files:
        raw_text = (BATCH2_EXAMPLES_DIR / filename).read_text(encoding="utf-8")
        raw_data = json.loads(raw_text)
        result = AnalysisJobResult.model_validate(raw_data)
        parsed_results[filename] = result
        assert result.finding.advisory_only is True
        if result.finding.completed_at is not None:
            assert raw_data["finding"]["completed_at"].endswith("Z")

        status = result.finding.processing_status
        if status == ProcessingStatus.COMPLETED:
            assert result.error_code is None
            assert result.retryable is False
        elif status == ProcessingStatus.PROVIDER_UNAVAILABLE:
            if result.retryable:
                assert result.error_code in service.TRANSIENT_PROVIDER_ERROR_CODES
            else:
                assert result.error_code in service.PERMANENT_PROVIDER_ERROR_CODES
        elif status == ProcessingStatus.FAILED:
            assert result.error_code in service.FAILURE_ERROR_CODES
            assert result.retryable is False

    assert parsed_results["analysis-job-success.json"].token_usage is not None
    assert parsed_results["analysis-job-success.json"].token_usage.cost_usd is None
    assert parsed_results["result-token-usage-unavailable.json"].token_usage is None
    avail = parsed_results["result-token-usage-available.json"].token_usage
    assert avail is not None
    assert avail.total_token_count == (avail.input_token_count or 0) + (avail.output_token_count or 0)
    assert avail.cost_usd is None


def test_batch3_job_purpose_and_verification_mode_contract_validation() -> None:
    assert [member.value for member in JobPurpose] == [
        "initial_review",
        "retake_review",
        "correction_comparison",
    ]
    assert [member.value for member in VerificationMode] == [
        "visual_only",
        "mixed",
        "manual_only",
    ]

    sample_evidence = EvidenceInput(
        evidence_id="ev_after_01",
        image_bytes=b"\xff\xd8\xff\xe0",
        media_type="image/jpeg",
    )
    sample_original = EvidenceInput(
        evidence_id="ev_before_01",
        image_bytes=b"\xff\xd8\xff\xe0",
        media_type="image/jpeg",
    )

    default_job = AnalysisJobInput(
        job_id="job_b3_default",
        audit_id="aud_b3",
        submission_id="sub_b3",
        submission_version=1,
        rule_id="rule_counter_unobstructed",
        rule_version="1.0",
        rule_category="store_operations",
        rule_criterion="Keep counter unobstructed.",
        required_view="Full counter view.",
        evidence_items=[sample_evidence],
    )
    assert default_job.job_purpose == JobPurpose.INITIAL_REVIEW
    assert default_job.verification_mode == VerificationMode.VISUAL_ONLY
    assert default_job.proof_id is None
    assert default_job.approved_instruction is None
    assert default_job.original_evidence_items == []

    # Correction comparison validates cleanly when required fields are supplied.
    correction_job = AnalysisJobInput(
        job_id="job_b3_corr",
        audit_id="aud_b3",
        submission_id="sub_b3",
        submission_version=2,
        rule_id="rule_counter_unobstructed",
        rule_version="1.0",
        rule_category="store_operations",
        rule_criterion="Keep counter unobstructed.",
        required_view="Full counter view.",
        job_purpose=JobPurpose.CORRECTION_COMPARISON,
        verification_mode=VerificationMode.VISUAL_ONLY,
        proof_id="proof_01",
        approved_instruction="Remove cartons from the customer counter.",
        original_evidence_items=[sample_original],
        evidence_items=[sample_evidence],
    )
    assert correction_job.job_purpose == JobPurpose.CORRECTION_COMPARISON
    assert correction_job.proof_id == "proof_01"

    # Missing proof_id / approved_instruction / original_evidence_items rejected for correction_comparison.
    with pytest.raises(ValidationError):
        AnalysisJobInput(
            job_id="job_b3_missing_proof",
            audit_id="aud_b3",
            submission_id="sub_b3",
            submission_version=2,
            rule_id="rule_counter_unobstructed",
            rule_version="1.0",
            rule_category="store_operations",
            rule_criterion="Keep counter unobstructed.",
            required_view="Full counter view.",
            job_purpose=JobPurpose.CORRECTION_COMPARISON,
            approved_instruction="Remove cartons.",
            original_evidence_items=[sample_original],
            evidence_items=[sample_evidence],
        )

    # Disallow correction-only fields on initial_review / retake_review.
    with pytest.raises(ValidationError):
        AnalysisJobInput(
            job_id="job_b3_unexpected_proof",
            audit_id="aud_b3",
            submission_id="sub_b3",
            submission_version=1,
            rule_id="rule_counter_unobstructed",
            rule_version="1.0",
            rule_category="store_operations",
            rule_criterion="Keep counter unobstructed.",
            required_view="Full counter view.",
            job_purpose=JobPurpose.RETAKE_REVIEW,
            proof_id="proof_unexpected",
            evidence_items=[sample_evidence],
        )

    # Disallow overlapping IDs between original_evidence_items and evidence_items.
    with pytest.raises(ValidationError):
        AnalysisJobInput(
            job_id="job_b3_overlap",
            audit_id="aud_b3",
            submission_id="sub_b3",
            submission_version=2,
            rule_id="rule_counter_unobstructed",
            rule_version="1.0",
            rule_category="store_operations",
            rule_criterion="Keep counter unobstructed.",
            required_view="Full counter view.",
            job_purpose=JobPurpose.CORRECTION_COMPARISON,
            proof_id="proof_01",
            approved_instruction="Remove cartons.",
            original_evidence_items=[sample_evidence],
            evidence_items=[sample_evidence],
        )

    # Reject empty/whitespace proof_id on ProposedFindingV2.
    with pytest.raises(ValidationError):
        ProposedFindingV2(
            finding_id="fnd_b3_bad_proof",
            job_id="job_b3",
            audit_id="aud_b3",
            rule_id="rule_counter_unobstructed",
            submission_id="sub_b3",
            submission_version=2,
            job_purpose=JobPurpose.CORRECTION_COMPARISON,
            proof_id="   ",
            evidence_ids=["ev_after_01"],
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=ProposedOutcome.PASS,
            observation="Counter cleared.",
            completed_at=datetime.now(timezone.utc),
        )
