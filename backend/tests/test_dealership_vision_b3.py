"""Offline focused tests for the Batch 3 dealership synthetic fixture pack and adapter."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from google.genai import errors as genai_errors
import pytest

from auditra.config import Settings
from auditra.vision.contracts import (
    AnalysisJobInput,
    AnalysisJobResult,
    AnalysisRequest,
    BoundingRegion,
    EvidenceInput,
    JobPurpose,
    ProcessingStatus,
    ProposedFinding,
    ProposedFindingV2,
    ProposedOutcome,
    ReferenceImageInput,
    VerificationMode,
)
from auditra.vision.gemini import GeminiVisionAnalyzer
from auditra.vision.prompts import DEFAULT_PROMPT_VERSION, build_multirule_prompt
from auditra.vision.service import (
    PERMANENT_PROVIDER_ERROR_CODES,
    TRANSIENT_PROVIDER_ERROR_CODES,
    VisionAnalysisService,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "dealership_vision_b3"
SCENARIOS_DATA = json.loads((FIXTURES_DIR / "scenarios.json").read_text(encoding="utf-8"))
SCENARIOS_BY_ID: dict[str, dict[str, Any]] = {
    item["scenario_id"]: item for item in SCENARIOS_DATA["scenarios"]
}


def _build_job_from_fixture(req: dict[str, Any]) -> AnalysisJobInput:
    original_evidence_items = [
        EvidenceInput(
            evidence_id=item["evidence_id"],
            media_type=item["media_type"],
            image_bytes=(FIXTURES_DIR / item["image_file"]).read_bytes(),
        )
        for item in req.get("original_evidence_items", [])
    ]
    evidence_items = [
        EvidenceInput(
            evidence_id=item["evidence_id"],
            media_type=item["media_type"],
            image_bytes=(FIXTURES_DIR / item["image_file"]).read_bytes(),
        )
        for item in req["evidence_items"]
    ]
    raw_ref = req.get("reference_image")
    ref_input = (
        ReferenceImageInput(
            reference_image_id=raw_ref["reference_image_id"],
            media_type=raw_ref["media_type"],
            image_bytes=(FIXTURES_DIR / raw_ref["image_file"]).read_bytes(),
        )
        if raw_ref is not None
        else None
    )
    return AnalysisJobInput(
        job_id=req["job_id"],
        audit_id=req["audit_id"],
        submission_id=req["submission_id"],
        submission_version=req["submission_version"],
        rule_id=req["rule_id"],
        rule_version=req["rule_version"],
        rule_category=req["rule_category"],
        rule_criterion=req["rule_criterion"],
        required_view=req["required_view"],
        na_eligible=req["na_eligible"],
        job_purpose=JobPurpose(req.get("job_purpose", "initial_review")),
        verification_mode=VerificationMode(req.get("verification_mode", "visual_only")),
        proof_id=req.get("proof_id"),
        approved_instruction=req.get("approved_instruction"),
        original_evidence_items=original_evidence_items,
        evidence_items=evidence_items,
        reference_image=ref_input,
        reference_image_required=req["reference_image_required"],
        prompt_version=req["prompt_version"],
        model_name=req.get("model_name"),
    )


def _make_mock_exception(kind: str) -> Exception:
    if kind == "timeout":
        return TimeoutError("Simulated provider timeout")
    if kind == "service_unavailable_503":
        return genai_errors.APIError(
            503, {"error": {"message": "Service unavailable"}}, response=None
        )
    if kind == "quota_exhausted_429":
        return genai_errors.APIError(
            429,
            {"error": {"message": "Resource exhausted: quota exceeded"}},
            response=None,
        )
    raise AssertionError(f"Unsupported mock exception kind: {kind}")


def test_dealership_fixture_pack_covers_all_five_groups_with_single_reusable_prompt() -> None:
    expected_groups = {
        "exterior_access_and_signage",
        "product_and_merchandising_display",
        "promotional_materials",
        "store_operations_and_hygiene",
        "approved_reference_display_comparison",
    }
    observed_groups = {case["group"] for case in SCENARIOS_DATA["scenarios"]}
    assert observed_groups == expected_groups

    b3_system_instructions: set[str] = set()
    for case in SCENARIOS_DATA["scenarios"]:
        job = _build_job_from_fixture(case["request"])
        built = build_multirule_prompt(job)
        assert built.prompt_version == "b3-v1.0"
        assert job.rule_category in built.user_prompt_text
        assert job.rule_criterion in built.user_prompt_text
        assert job.required_view in built.user_prompt_text
        b3_system_instructions.add(built.system_instruction)

    # All five dealership groups reuse one identical system template.
    assert len(b3_system_instructions) == 1
    assert DEFAULT_PROMPT_VERSION == "b2-v1.0"


@pytest.mark.parametrize("scenario_id", list(SCENARIOS_BY_ID.keys()))
def test_dealership_fixture_scenarios_execute_end_to_end_with_mocked_provider(
    scenario_id: str,
) -> None:
    case = SCENARIOS_BY_ID[scenario_id]
    job = _build_job_from_fixture(case["request"])
    mock_spec = case["mock_provider"]
    expected = case["expected"]

    calls: list[dict[str, Any]] = []

    class _FakeInteractions:
        def create(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            if mock_spec["type"] == "none_expected":
                raise AssertionError("Gemini must not be called for this scenario")
            if mock_spec["type"] == "exception":
                raise _make_mock_exception(mock_spec["exception_kind"])
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(mock_spec["payload"]),
                usage=SimpleNamespace(
                    total_input_tokens=210,
                    total_output_tokens=55,
                    total_tokens=265,
                ),
            )

    class _FakeClient:
        def __init__(self) -> None:
            self.interactions = _FakeInteractions()

    settings = Settings(
        environment="test",
        gemini_api_key="dummy-offline-key",
        gemini_model="gemini-4-hydrogen",
    )
    analyzer = GeminiVisionAnalyzer(settings=settings, client=_FakeClient())
    service = VisionAnalysisService(
        settings=settings,
        analyzer=analyzer,
        max_image_pixels=settings.max_image_pixels,
    )

    result = service.analyze_job(job)

    assert len(calls) == expected["provider_calls"]
    finding = result.finding
    assert finding.advisory_only is True
    assert finding.job_id == job.job_id
    assert finding.audit_id == job.audit_id
    assert finding.rule_id == job.rule_id
    assert finding.submission_id == job.submission_id
    assert finding.submission_version == job.submission_version
    assert finding.job_purpose == job.job_purpose
    assert finding.proof_id == job.proof_id
    assert finding.prompt_version == "b3-v1.0"
    if "model_name" in expected:
        assert finding.model_name == expected["model_name"]
    if expected["provider_calls"] == 0 and expected["proposed_outcome"] == "needs_review":
        assert result.token_usage is None

    assert finding.processing_status.value == expected["processing_status"]
    actual_outcome = finding.proposed_outcome.value if finding.proposed_outcome else None
    assert actual_outcome == expected["proposed_outcome"]
    assert result.error_code == expected["error_code"]
    assert result.retryable is expected["retryable"]

    warning_codes = [w.code.value for w in finding.quality_warnings]
    assert warning_codes == expected["quality_warning_codes"]

    assert len(finding.bounding_regions) == expected["bounding_region_count"]
    authorized_ev_ids = {item.evidence_id for item in job.evidence_items}
    original_ev_ids = {item.evidence_id for item in job.original_evidence_items}
    if expected["processing_status"] == "completed":
        assert set(finding.evidence_ids).issubset(authorized_ev_ids)
        assert not original_ev_ids.intersection(finding.evidence_ids)
    if job.reference_image is not None:
        assert job.reference_image.reference_image_id not in finding.evidence_ids
    for region in finding.bounding_regions:
        assert region.evidence_id in authorized_ev_ids
        assert region.evidence_id not in original_ev_ids
        assert 0.0 <= region.x_min < region.x_max <= 1.0
        assert 0.0 <= region.y_min < region.y_max <= 1.0

    if "bounding_region_labels" in expected:
        assert [r.label for r in finding.bounding_regions] == expected["bounding_region_labels"]
    if "observation_contains" in expected:
        assert expected["observation_contains"] in finding.observation.lower()

    if expected["provider_calls"] == 1 and expected["processing_status"] == "completed":
        assert result.token_usage is not None
        assert result.token_usage.total_token_count == 265


def test_sample_request_and_response_examples_validate() -> None:
    sample_pairs = [
        ("sample_request.json", "sample_response.json", ProposedOutcome.FAIL, 1),
        ("sample_correction_request.json", "sample_correction_response.json", ProposedOutcome.PASS, 0),
        (
            "sample_manual_only_request.json",
            "sample_manual_only_response.json",
            ProposedOutcome.NEEDS_REVIEW,
            0,
        ),
    ]
    for req_file, res_file, expected_outcome, expected_boxes in sample_pairs:
        req_raw = json.loads((FIXTURES_DIR / req_file).read_text(encoding="utf-8"))
        sample_job = AnalysisJobInput(
            job_id=req_raw["job_id"],
            audit_id=req_raw["audit_id"],
            submission_id=req_raw["submission_id"],
            submission_version=req_raw["submission_version"],
            rule_id=req_raw["rule_id"],
            rule_version=req_raw["rule_version"],
            rule_category=req_raw["rule_category"],
            rule_criterion=req_raw["rule_criterion"],
            required_view=req_raw["required_view"],
            na_eligible=req_raw["na_eligible"],
            job_purpose=JobPurpose(req_raw["job_purpose"]),
            verification_mode=VerificationMode(req_raw["verification_mode"]),
            proof_id=req_raw["proof_id"],
            approved_instruction=req_raw["approved_instruction"],
            original_evidence_items=[
                EvidenceInput(
                    evidence_id=ev["evidence_id"],
                    media_type=ev["media_type"],
                    image_bytes=(FIXTURES_DIR / ev["image_bytes_source"]).read_bytes(),
                )
                for ev in req_raw["original_evidence_items"]
            ],
            evidence_items=[
                EvidenceInput(
                    evidence_id=ev["evidence_id"],
                    media_type=ev["media_type"],
                    image_bytes=(FIXTURES_DIR / ev["image_bytes_source"]).read_bytes(),
                )
                for ev in req_raw["evidence_items"]
            ],
            reference_image=req_raw["reference_image"],
            reference_image_required=req_raw["reference_image_required"],
            prompt_version=req_raw["prompt_version"],
            model_name=req_raw["model_name"],
        )
        assert sample_job.prompt_version == "b3-v1.0"

        parsed_res = AnalysisJobResult.model_validate_json(
            (FIXTURES_DIR / res_file).read_text(encoding="utf-8")
        )
        assert parsed_res.finding.advisory_only is True
        assert parsed_res.finding.proposed_outcome == expected_outcome
        assert parsed_res.finding.job_purpose == sample_job.job_purpose
        assert parsed_res.finding.proof_id == sample_job.proof_id
        assert len(parsed_res.finding.bounding_regions) == expected_boxes


def test_batch1_and_batch2_contracts_remain_backward_compatible() -> None:
    batch1_bytes = (FIXTURES_DIR / "images/clear_sharp.jpg").read_bytes()

    class _FakeInteractions:
        def create(self, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "proposed_outcome": "pass",
                        "observation": "Counter and approach path are unobstructed.",
                    }
                ),
            )

    class _FakeClient:
        def __init__(self) -> None:
            self.interactions = _FakeInteractions()

    analyzer = GeminiVisionAnalyzer(
        settings=Settings(environment="test", gemini_api_key="dummy-key"),
        client=_FakeClient(),
    )
    b1_req = AnalysisRequest(
        audit_id="aud_b1",
        rule_id="rule_counter_unobstructed",
        rule_criterion="Counter unobstructed.",
        required_view="Front counter.",
        evidence_id="ev_b1",
        image_bytes=batch1_bytes,
        media_type="image/jpeg",
    )
    b1_finding = analyzer.analyze(b1_req)
    assert isinstance(b1_finding, ProposedFinding)
    assert b1_finding.processing_status == ProcessingStatus.COMPLETED
    assert b1_finding.proposed_outcome == ProposedOutcome.PASS
    assert b1_finding.advisory_only is True

    # Batch 2 AnalysisJobInput keeps b2-v1.0 as default prompt_version.
    b2_default_job = AnalysisJobInput(
        job_id="job_b2",
        audit_id="aud_b2",
        submission_id="sub_b2",
        submission_version=1,
        rule_id="rule_counter_unobstructed",
        rule_version="1.0",
        rule_category="store_operations",
        rule_criterion="Counter unobstructed.",
        required_view="Front counter.",
        evidence_items=[
            EvidenceInput(
                evidence_id="ev_b2",
                image_bytes=batch1_bytes,
                media_type="image/jpeg",
            )
        ],
    )
    assert b2_default_job.prompt_version == "b2-v1.0"


def test_manual_only_skips_gemini_in_both_analyzer_and_service() -> None:
    sample_bytes = (FIXTURES_DIR / "images/clear_sharp.jpg").read_bytes()
    provider_calls = 0

    class _ExplodingClient:
        class interactions:
            @staticmethod
            def create(**_kwargs: Any) -> Any:
                nonlocal provider_calls
                provider_calls += 1
                raise AssertionError("Gemini must never be called for manual_only verification")

    settings = Settings(environment="test", gemini_api_key="secret-should-not-leak")
    analyzer = GeminiVisionAnalyzer(settings=settings, client=_ExplodingClient())
    service = VisionAnalysisService(settings=settings, analyzer=analyzer)

    job = AnalysisJobInput(
        job_id="job_manual_01",
        audit_id="aud_manual_01",
        submission_id="sub_manual_01",
        submission_version=1,
        rule_id="rule_manual_ops",
        rule_version="1.0",
        rule_category="store_operations_and_hygiene",
        rule_criterion="Verify manager sign-off sheet in back office.",
        required_view="Counter and logbook.",
        verification_mode=VerificationMode.MANUAL_ONLY,
        evidence_items=[
            EvidenceInput(
                evidence_id="ev_manual_01",
                image_bytes=sample_bytes,
                media_type="image/jpeg",
            )
        ],
        prompt_version="b3-v1.0",
    )

    direct_res = analyzer.analyze_multirule(job)
    svc_res = service.analyze_job(job)

    assert provider_calls == 0
    for res in (direct_res, svc_res):
        assert res.finding.processing_status == ProcessingStatus.COMPLETED
        assert res.finding.proposed_outcome == ProposedOutcome.NEEDS_REVIEW
        assert (
            res.finding.observation
            == "Rule requires manual auditor verification; visual AI skipped."
        )
        assert res.finding.advisory_only is True
        assert res.finding.model_name is None
        assert res.token_usage is None
        assert res.error_code is None
        assert res.retryable is False
        assert res.finding.job_purpose == JobPurpose.INITIAL_REVIEW
        assert res.finding.proof_id is None


def test_correction_comparison_prompt_separates_before_and_after_and_rejects_mismatched_proof_id() -> None:
    clear_bytes = (FIXTURES_DIR / "images/clear_sharp.jpg").read_bytes()
    job = _build_job_from_fixture(SCENARIOS_BY_ID["b3_case_11b_correction_resolved_pass"]["request"])

    built = build_multirule_prompt(job)
    text_parts = [part["text"] for part in built.input_parts if part["type"] == "text"]
    combined_text = "\n".join(text_parts)

    assert "BEFORE / ORIGINAL FAILURE ev_b3_11b_before" in combined_text
    assert "AFTER / CURRENT CORRECTIVE PROOF ev_b3_11b_after" in combined_text
    assert f"Proof ID: {job.proof_id}" in built.user_prompt_text
    assert f"Approved instruction: {job.approved_instruction}" in built.user_prompt_text
    assert "BEFORE / ORIGINAL FAILURE" in built.system_instruction
    assert "AFTER / CURRENT CORRECTIVE PROOF" in built.system_instruction

    # Service rejects an injected analyzer that mutates proof_id or omits job_purpose on correction_comparison.
    class _MismatchedProofAnalyzer:
        def analyze_multirule(self, job_input: AnalysisJobInput, *, quality_warnings: Any = ()) -> AnalysisJobResult:
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id="fnd_bad_proof",
                    job_id=job_input.job_id,
                    audit_id=job_input.audit_id,
                    rule_id=job_input.rule_id,
                    submission_id=job_input.submission_id,
                    submission_version=job_input.submission_version,
                    job_purpose=job_input.job_purpose,
                    proof_id="wrong_proof_id",
                    evidence_ids=[ev.evidence_id for ev in job_input.evidence_items],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="Resolved.",
                    advisory_only=True,
                ),
            )

    service = VisionAnalysisService(
        settings=Settings(environment="test"),
        analyzer=_MismatchedProofAnalyzer(),  # type: ignore[arg-type]
    )
    bad_proof_res = service.analyze_job(job)
    assert bad_proof_res.finding.processing_status == ProcessingStatus.FAILED
    assert bad_proof_res.finding.proposed_outcome is None
    assert bad_proof_res.error_code == "schema_validation_failed"
    assert bad_proof_res.retryable is False

    # Corrupt BEFORE evidence bytes fail deterministically with invalid_image and 0 Gemini calls.
    bad_before_job = job.model_copy(
        update={
            "original_evidence_items": [
                EvidenceInput(
                    evidence_id="ev_corrupt_before",
                    image_bytes=b"not-a-jpeg",
                    media_type="image/jpeg",
                )
            ],
            "evidence_items": [
                EvidenceInput(
                    evidence_id="ev_after_ok",
                    image_bytes=clear_bytes,
                    media_type="image/jpeg",
                )
            ],
        }
    )
    corrupt_res = service.analyze_job(bad_before_job)
    assert corrupt_res.finding.processing_status == ProcessingStatus.FAILED
    assert corrupt_res.error_code == "invalid_image"
    assert corrupt_res.retryable is False


def test_correction_comparison_rejects_unauthorized_bounding_region_and_reference_id() -> None:
    case = SCENARIOS_BY_ID["b3_case_11f_correction_reference_only_rejected"]
    job = _build_job_from_fixture(case["request"]).model_copy(
        update={
            "evidence_items": [
                EvidenceInput(
                    evidence_id="ev_b3_11f_after",
                    media_type="image/jpeg",
                    image_bytes=(FIXTURES_DIR / "images/clear_sharp.jpg").read_bytes(),
                )
            ]
        }
    )

    class _FakeInteractions:
        def create(self, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "proposed_outcome": "fail",
                        "target_visibility": "visible_violation",
                        "observation": "Misaligned shelf still present.",
                        "evidence_ids": ["ev_b3_11f_after"],
                        "bounding_regions": [
                            {
                                "evidence_id": "ev_b3_11f_before",
                                "label": "Leaked BEFORE id",
                                "x_min": 0.1,
                                "y_min": 0.1,
                                "x_max": 0.5,
                                "y_max": 0.5,
                                "object_present": True,
                                "visibility": "visible",
                            }
                        ],
                    }
                ),
            )

    class _FakeClient:
        def __init__(self) -> None:
            self.interactions = _FakeInteractions()

    settings = Settings(environment="test", gemini_api_key="dummy-key")
    service = VisionAnalysisService(
        settings=settings,
        analyzer=GeminiVisionAnalyzer(settings=settings, client=_FakeClient()),
    )
    res = service.analyze_job(job)
    assert res.finding.processing_status == ProcessingStatus.FAILED
    assert res.finding.proposed_outcome is None
    assert res.error_code == "invalid_evidence_ref"
    assert res.retryable is False


def test_sanitized_logs_and_errors_never_leak_api_keys_or_image_bytes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_key = "SUPER_SECRET_GEMINI_API_KEY_DO_NOT_LOG"
    clear_bytes = (FIXTURES_DIR / "images/clear_sharp.jpg").read_bytes()
    job = AnalysisJobInput(
        job_id="job_sanitize_01",
        audit_id="aud_sanitize",
        submission_id="sub_sanitize",
        submission_version=1,
        rule_id="rule_demo_ops",
        rule_version="1.0",
        rule_category="store_operations_and_hygiene",
        rule_criterion="Keep bay clear.",
        required_view="Bay view.",
        evidence_items=[
            EvidenceInput(
                evidence_id="ev_sanitize",
                image_bytes=clear_bytes,
                media_type="image/jpeg",
            )
        ],
        prompt_version="b3-v1.0",
    )

    class _LeakyErrorClient:
        class interactions:
            @staticmethod
            def create(**_kwargs: Any) -> Any:
                raise RuntimeError(f"auth failed for key {secret_key}")

    settings = Settings(environment="test", gemini_api_key=secret_key)
    service = VisionAnalysisService(
        settings=settings,
        analyzer=GeminiVisionAnalyzer(settings=settings, client=_LeakyErrorClient()),
    )
    with caplog.at_level("WARNING"):
        res = service.analyze_job(job)

    assert res.finding.processing_status == ProcessingStatus.FAILED
    assert res.error_code == "internal_error"
    assert res.retryable is False
    assert secret_key not in res.finding.observation
    assert "base64" not in caplog.text.lower()
    assert secret_key not in caplog.text
    assert TRANSIENT_PROVIDER_ERROR_CODES.isdisjoint(PERMANENT_PROVIDER_ERROR_CODES)
