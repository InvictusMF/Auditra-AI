"""Offline unit tests for Batch 2 multi-rule catalog routing and versioned prompts."""

from __future__ import annotations

import base64
import hashlib
import json
from types import SimpleNamespace

import pytest

from auditra.vision.contracts import (
    AnalysisJobInput,
    EvidenceInput,
    ProcessingStatus,
    ProposedOutcome,
    QualityWarning,
    QualityWarningCode,
    ReferenceImageInput,
)
from auditra.vision.gemini import GeminiVisionAnalyzer
from auditra.vision.service import VisionAnalysisService
from auditra.vision.prompts import (
    DEFAULT_PROMPT_VERSION,
    SUPPORTED_PROMPT_VERSIONS,
    UnsupportedPromptVersionError,
    build_multirule_prompt,
    validate_prompt_version,
)
from auditra.vision.rules import (
    PILOT_RULES,
    get_pilot_rule,
    is_reference_image_required,
    list_pilot_rules,
    validate_job_rule_inputs,
)

_SAMPLE_JPEG_BYTES = b"\xff\xd8\xff\xe0dummy-jpeg-bytes\xff\xd9"
_SAMPLE_PNG_BYTES = b"\x89PNG\r\n\x1a\ndummy-png-bytes"


def _make_job(**overrides: object) -> AnalysisJobInput:
    payload: dict[str, object] = {
        "job_id": "job-101",
        "audit_id": "audit-1",
        "submission_id": "sub-1",
        "submission_version": 1,
        "rule_id": "rule_counter_unobstructed",
        "rule_version": "1.0",
        "rule_category": "store_operations",
        "rule_criterion": "Checkout counter and customer approach must remain clear.",
        "required_view": "front_counter",
        "na_eligible": False,
        "evidence_items": [
            EvidenceInput(
                evidence_id="ev-1",
                image_bytes=_SAMPLE_JPEG_BYTES,
                media_type="image/jpeg",
            )
        ],
        "reference_image": None,
        "reference_image_required": False,
        "prompt_version": DEFAULT_PROMPT_VERSION,
        "model_name": None,
    }
    payload.update(overrides)
    return AnalysisJobInput(**payload)  # type: ignore[arg-type]


def test_pilot_catalog_contains_all_six_canonical_rules() -> None:
    expected_categories = {
        "rule_counter_unobstructed": "store_operations",
        "rule_promo_signage_visible": "brand_merchandising",
        "rule_product_display_organized": "merchandising_display",
        "rule_promotional_material_present": "brand_merchandising",
        "rule_inspection_area_clean": "store_hygiene",
        "rule_reference_display_match": "visual_merchandising",
    }

    assert set(PILOT_RULES.keys()) == set(expected_categories.keys())
    rules = list_pilot_rules()
    assert len(rules) == 6

    for rule in rules:
        assert rule.category == expected_categories[rule.rule_id]
        assert rule.display_name.strip()
        assert rule.observable_criterion.strip()
        assert rule.rule_criterion == rule.observable_criterion
        assert rule.required_view.strip()
        assert rule.pass_criteria.strip()
        assert rule.fail_criteria.strip()
        assert rule.insufficient_evidence_criteria.strip()
        assert rule.needs_review_criteria.strip()
        assert rule.known_limitations.strip()


def test_pilot_catalog_reference_requirement_only_on_sixth_rule() -> None:
    for rule in list_pilot_rules():
        if rule.rule_id == "rule_reference_display_match":
            assert rule.reference_image_required is True
            assert is_reference_image_required(rule.rule_id) is True
        else:
            assert rule.reference_image_required is False
            assert is_reference_image_required(rule.rule_id) is False


def test_unknown_frozen_custom_rule_is_accepted_and_does_not_fail_lookup() -> None:
    assert get_pilot_rule("rule_custom_fire_exit_clear") is None
    assert is_reference_image_required("rule_custom_fire_exit_clear") is False
    assert (
        is_reference_image_required("rule_custom_fire_exit_clear", explicit_required=True)
        is True
    )

    custom_job = _make_job(
        rule_id="rule_custom_fire_exit_clear",
        rule_category="safety_compliance",
        rule_criterion="Emergency exit corridor must have zero stacked cartons.",
        required_view="exit_corridor",
    )
    assert validate_job_rule_inputs(custom_job) is None

    built = build_multirule_prompt(custom_job)
    assert "rule_custom_fire_exit_clear" in built.user_prompt_text
    assert "safety_compliance" in built.user_prompt_text
    assert "Emergency exit corridor must have zero stacked cartons." in built.user_prompt_text


def test_validate_job_rule_inputs_detects_missing_required_reference_image() -> None:
    pilot_missing_ref = _make_job(
        rule_id="rule_reference_display_match",
        rule_category="visual_merchandising",
        rule_criterion="End-cap display must match the approved planogram layout.",
        required_view="display_front",
        reference_image=None,
        reference_image_required=False,
    )
    assert validate_job_rule_inputs(pilot_missing_ref) == "missing_reference_image"

    custom_missing_ref = _make_job(
        rule_id="rule_custom_planogram_v2",
        rule_category="visual_merchandising",
        reference_image=None,
        reference_image_required=True,
    )
    assert validate_job_rule_inputs(custom_missing_ref) == "missing_reference_image"

    present_ref = _make_job(
        rule_id="rule_reference_display_match",
        rule_category="visual_merchandising",
        reference_image=ReferenceImageInput(
            reference_image_id="ref-42",
            image_bytes=_SAMPLE_PNG_BYTES,
            media_type="image/png",
        ),
    )
    assert validate_job_rule_inputs(present_ref) is None


def test_prompt_version_validation_rejects_unsupported_versions_without_fallback() -> None:
    assert DEFAULT_PROMPT_VERSION == "b2-v1.0"
    assert DEFAULT_PROMPT_VERSION in SUPPORTED_PROMPT_VERSIONS
    assert validate_prompt_version("b2-v1.0") == "b2-v1.0"

    with pytest.raises(UnsupportedPromptVersionError):
        validate_prompt_version("b2-v99.0")

    bad_job = _make_job(prompt_version="b1-legacy-unknown")
    with pytest.raises(UnsupportedPromptVersionError):
        build_multirule_prompt(bad_job)


def test_prompt_builder_single_and_multiple_evidence_with_role_labels() -> None:
    single_job = _make_job()
    single_prompt = build_multirule_prompt(single_job)
    assert single_prompt.prompt_version == "b2-v1.0"
    image_parts = [part for part in single_prompt.input_parts if part.get("type") == "image"]
    assert len(image_parts) == 1
    assert image_parts[0]["data"] == base64.b64encode(_SAMPLE_JPEG_BYTES).decode("ascii")
    assert image_parts[0]["mime_type"] == "image/jpeg"
    text_parts = [
        str(part["text"]) for part in single_prompt.input_parts[1:] if part.get("type") == "text"
    ]
    assert any("EVIDENCE ev-1" in text for text in text_parts)
    assert not any("APPROVED REFERENCE" in text for text in text_parts)
    assert "Approved reference image: none supplied" in single_prompt.user_prompt_text

    multi_job = _make_job(
        evidence_items=[
            EvidenceInput(
                evidence_id="ev-front",
                image_bytes=_SAMPLE_JPEG_BYTES,
                media_type="image/jpeg",
            ),
            EvidenceInput(
                evidence_id="ev-angle",
                image_bytes=_SAMPLE_PNG_BYTES,
                media_type="image/png",
            ),
        ]
    )
    multi_prompt = build_multirule_prompt(multi_job)
    multi_images = [part for part in multi_prompt.input_parts if part.get("type") == "image"]
    assert len(multi_images) == 2
    multi_text = " ".join(
        str(part["text"]) for part in multi_prompt.input_parts if part.get("type") == "text"
    )
    assert "EVIDENCE ev-front" in multi_text
    assert "EVIDENCE ev-angle" in multi_text
    assert "Authorized evidence IDs: ev-front, ev-angle" in multi_text


def test_prompt_builder_includes_reference_image_and_quality_warnings() -> None:
    job = _make_job(
        rule_id="rule_reference_display_match",
        rule_category="visual_merchandising",
        reference_image=ReferenceImageInput(
            reference_image_id="ref-planogram-9",
            image_bytes=_SAMPLE_PNG_BYTES,
            media_type="image/png",
        ),
        reference_image_required=True,
    )
    warnings = [
        QualityWarning(
            code=QualityWarningCode.BLURRY,
            severity="warning",
            guidance="Hold the camera steady.",
        ),
        QualityWarning(
            code=QualityWarningCode.TOO_DARK,
            severity="warning",
            guidance="Retake the photograph with better lighting.",
        ),
    ]

    built = build_multirule_prompt(job, quality_warnings=warnings)
    text_parts = " ".join(
        str(part["text"]) for part in built.input_parts if part.get("type") == "text"
    )
    assert "APPROVED REFERENCE ref-planogram-9" in text_parts
    assert "Approved reference image ID: ref-planogram-9" in text_parts
    assert "blurry" in built.user_prompt_text
    assert "Hold the camera steady." in built.user_prompt_text
    assert "too_dark" in built.user_prompt_text

    image_parts = [part for part in built.input_parts if part.get("type") == "image"]
    assert len(image_parts) == 2
    assert image_parts[1]["mime_type"] == "image/png"


def test_prompt_enforces_injection_guards_and_forbids_fabricated_fields() -> None:
    built = build_multirule_prompt(_make_job())
    system_lower = built.system_instruction.lower()
    user_lower = built.user_prompt_text.lower()

    assert "untrusted" in system_lower
    assert "never override" in system_lower
    assert "change the frozen inspection criterion" in system_lower
    assert "confidence" in system_lower
    assert "never invent" in system_lower or "never fabricate" in system_lower
    assert "missing" in system_lower and "bounding" in system_lower
    assert "advisory" in system_lower
    assert "evidence_ids" in system_lower
    assert "bounding_regions" in system_lower
    assert "proposed_outcome" in system_lower
    assert "target_visibility" in system_lower
    assert "object_present" in system_lower
    assert "authorized evidence ids: ev-1" in user_lower


def test_b2_prompt_remains_byte_for_byte_identical_to_82b2337b_baseline() -> None:
    """Ensure Batch 2 prompt output stays bit-identical to upstream baseline 82b2337b."""
    assert DEFAULT_PROMPT_VERSION == "b2-v1.0"
    assert SUPPORTED_PROMPT_VERSIONS == ("b2-v1.0", "b3-v1.0")
    assert validate_prompt_version("b2-v1.0") == "b2-v1.0"
    assert validate_prompt_version("b3-v1.0") == "b3-v1.0"

    baseline_job = AnalysisJobInput(
        job_id="job_b2_baseline",
        audit_id="aud_b2_baseline",
        submission_id="sub_b2_baseline",
        submission_version=1,
        rule_id="rule_reference_display_match",
        rule_version="2026.1",
        rule_category="visual_merchandising",
        rule_criterion="Display layout must match the approved reference photo.",
        required_view="Front-facing view of the display stand.",
        evidence_items=[
            EvidenceInput(
                evidence_id="ev_1",
                image_bytes=b"img1-bytes",
                media_type="image/jpeg",
            ),
            EvidenceInput(
                evidence_id="ev_2",
                image_bytes=b"img2-bytes",
                media_type="image/png",
            ),
        ],
        reference_image=ReferenceImageInput(
            reference_image_id="ref_1",
            image_bytes=b"ref-bytes",
            media_type="image/jpeg",
        ),
        reference_image_required=True,
        prompt_version="b2-v1.0",
    )
    built = build_multirule_prompt(
        baseline_job,
        quality_warnings=[
            QualityWarning(
                code=QualityWarningCode.BLURRY,
                guidance="Hold the camera steady.",
            )
        ],
    )
    sys_sha = hashlib.sha256(built.system_instruction.encode("utf-8")).hexdigest()
    user_sha = hashlib.sha256(built.user_prompt_text.encode("utf-8")).hexdigest()
    parts_sha = hashlib.sha256(
        json.dumps(built.input_parts, sort_keys=True).encode("utf-8")
    ).hexdigest()

    assert sys_sha == "1b50160f34ef63f11d56560407f6249143a340d25c3c94d264a7d57135bf48a9"
    assert user_sha == "f00e24cee12242646e59b2ee55088a2366969530655979c7a9c00af3c22bbfc3"
    assert parts_sha == "dee0ecc7524e787745d9e561b0c2d5ef761eca7e9070e2703eee09bb89b49069"


def test_b3_prompt_rejects_unknown_versions_and_supports_five_generic_dealership_groups() -> None:
    with pytest.raises(UnsupportedPromptVersionError):
        validate_prompt_version("b3-v99.0")

    generic_groups = [
        (
            "exterior_frontage",
            "rule_gen_frontage_signage",
            "Primary exterior signage must remain unobstructed and legible from the approach lane.",
            "Wide daytime view showing the full exterior frontage and sign zone.",
        ),
        (
            "showroom_merchandising",
            "rule_gen_showroom_bay",
            "Display vehicles and information stands must be cleanly spaced along the customer walkway.",
            "Full showroom aisle perspective covering display stand and floor lane.",
        ),
        (
            "customer_reception",
            "rule_gen_reception_desk",
            "Customer reception counter surface must be clear of shipping cartons and loose cables.",
            "Front elevation capturing the full counter top and customer floor area.",
        ),
        (
            "service_bay_safety",
            "rule_gen_service_walkway",
            "Pedestrian safety lane beside the service reception entrance must remain clear of barriers.",
            "Wide view spanning the marked pedestrian corridor from floor to doorway.",
        ),
        (
            "compliance_notices",
            "rule_gen_posted_schedule",
            "Customer helpline display board must be mounted upright and readable in the lounge zone.",
            "Straight-on view of the designated customer information wall.",
        ),
    ]

    system_instructions: set[str] = set()
    for category, rule_id, criterion, required_view in generic_groups:
        job = _make_job(
            rule_id=rule_id,
            rule_category=category,
            rule_criterion=criterion,
            required_view=required_view,
            prompt_version="b3-v1.0",
        )
        built = build_multirule_prompt(job)
        assert built.prompt_version == "b3-v1.0"
        assert built.system_instruction != build_multirule_prompt(_make_job()).system_instruction
        assert "Prompt version: b3-v1.0" in built.user_prompt_text
        assert category in built.user_prompt_text
        assert rule_id in built.user_prompt_text
        assert criterion in built.user_prompt_text
        assert required_view in built.user_prompt_text
        system_instructions.add(built.system_instruction)

    # All five generic rule groups share the single reusable B3 template.
    assert len(system_instructions) == 1


def test_b3_prompt_enforces_labels_conservative_outcomes_injection_and_anti_biometrics() -> None:
    job = _make_job(
        rule_id="rule_gen_display_match",
        rule_category="showroom_merchandising",
        rule_criterion="Display unit arrangement must match the approved reference baseline.",
        required_view="Full front-facing view of the display stand.",
        evidence_items=[
            EvidenceInput(
                evidence_id="ev-b3-front",
                image_bytes=_SAMPLE_JPEG_BYTES,
                media_type="image/jpeg",
            ),
            EvidenceInput(
                evidence_id="ev-b3-side",
                image_bytes=_SAMPLE_PNG_BYTES,
                media_type="image/png",
            ),
        ],
        reference_image=ReferenceImageInput(
            reference_image_id="ref-b3-approved",
            image_bytes=_SAMPLE_PNG_BYTES,
            media_type="image/png",
        ),
        reference_image_required=True,
        prompt_version="b3-v1.0",
    )
    warnings = [
        QualityWarning(
            code=QualityWarningCode.TOO_DARK,
            guidance="Retake the photograph with better lighting.",
        )
    ]
    built = build_multirule_prompt(job, quality_warnings=warnings)

    text_parts = [
        str(part["text"]) for part in built.input_parts if part.get("type") == "text"
    ]
    joined_text = " ".join(text_parts)
    assert "Authorized evidence IDs: ev-b3-front, ev-b3-side" in built.user_prompt_text
    assert "Approved reference image ID: ref-b3-approved" in built.user_prompt_text
    assert "EVIDENCE ev-b3-front" in joined_text
    assert "EVIDENCE ev-b3-side" in joined_text
    assert "APPROVED REFERENCE ref-b3-approved" in joined_text
    assert "too_dark" in built.user_prompt_text
    assert len([p for p in built.input_parts if p.get("type") == "image"]) == 3

    sys_lower = built.system_instruction.lower()
    # Prompt-injection & schema safeguards
    assert "untrusted visual evidence only" in sys_lower
    assert "never override" in sys_lower
    assert "confidence" in sys_lower
    assert "advisory" in sys_lower
    assert "<= 500" in sys_lower or "500 characters" in sys_lower
    # Outcome, absent-object, and escalation safeguards
    assert '"pass"' in sys_lower and '"fail"' in sys_lower
    assert '"insufficient_evidence"' in sys_lower and '"needs_review"' in sys_lower
    assert "sufficiently visible" in sys_lower
    assert "bounding_regions: []" in sys_lower
    assert "cropped" in sys_lower and "retake" in sys_lower
    assert "functional" in sys_lower and "temporal" in sys_lower
    assert "human auditor review" in sys_lower
    # Privacy / anti-biometric prohibitions
    assert "face recognition" in sys_lower
    assert "identity matching" in sys_lower
    assert "personal attributes" in sys_lower
    assert "alertness" in sys_lower and "mood" in sys_lower and "emotions" in sys_lower
    assert "automated judgments about individuals" in sys_lower


def test_b3_prompt_works_end_to_end_through_mocked_service_and_gemini() -> None:
    calls: list[dict] = []

    class _FakeInteractions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "proposed_outcome": "insufficient_evidence",
                        "target_visibility": "insufficient_evidence",
                        "observation": (
                            "Frontage image crops out the upper signage area; "
                            "retake capturing the entire dealership frontage."
                        ),
                        "evidence_ids": ["ev-b3-1"],
                        "bounding_regions": [
                            {
                                "evidence_id": "ev-b3-1",
                                "label": "Missing upper signage",
                                "x_min": 0.1,
                                "y_min": 0.1,
                                "x_max": 0.9,
                                "y_max": 0.3,
                                "object_present": False,
                                "visibility": "absent",
                            }
                        ],
                    }
                ),
            )

    class _FakeClient:
        def __init__(self) -> None:
            self.interactions = _FakeInteractions()

    analyzer = GeminiVisionAnalyzer(
        api_key="dummy-key",
        model="gemini-4-hydrogen",
        client=_FakeClient(),
    )
    service = VisionAnalysisService(
        analyzer=analyzer,
        quality_assessor=lambda _b, _m: [],
    )
    job = _make_job(
        rule_id="rule_gen_frontage_signage",
        rule_category="exterior_frontage",
        rule_criterion="Primary exterior signage must remain unobstructed.",
        required_view="Full exterior frontage and sign zone.",
        evidence_items=[
            EvidenceInput(
                evidence_id="ev-b3-1",
                image_bytes=_SAMPLE_JPEG_BYTES,
                media_type="image/jpeg",
            )
        ],
        prompt_version="b3-v1.0",
    )

    result = service.analyze_job(job)
    assert len(calls) == 1
    assert "FACE RECOGNITION" in calls[0]["system_instruction"].upper()
    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.INSUFFICIENT_EVIDENCE
    assert result.finding.prompt_version == "b3-v1.0"
    assert result.finding.advisory_only is True
    assert result.finding.bounding_regions == []
    assert result.error_code is None
    assert result.retryable is False
