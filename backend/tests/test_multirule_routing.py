"""Offline unit tests for Batch 2 multi-rule catalog routing and versioned prompts."""

from __future__ import annotations

import base64

import pytest

from auditra.vision.contracts import (
    AnalysisJobInput,
    EvidenceInput,
    QualityWarning,
    QualityWarningCode,
    ReferenceImageInput,
)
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
