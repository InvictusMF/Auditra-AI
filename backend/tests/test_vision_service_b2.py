"""Offline unit tests for Batch 2 worker-ready VisionAnalysisService."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from io import BytesIO
import json
from types import SimpleNamespace
from typing import Any

from PIL import Image, ImageDraw
from pydantic import ValidationError
import pytest
from google.genai import errors as genai_errors

from auditra.config import Settings
from auditra.vision.contracts import (
    AnalysisJobInput,
    AnalysisJobResult,
    BoundingRegion,
    EvidenceInput,
    MultiRuleVisionService,
    ProcessingStatus,
    ProposedFindingV2,
    ProposedOutcome,
    QualityWarning,
    QualityWarningCode,
    ReferenceImageInput,
)
from auditra.vision.gemini import GeminiVisionAnalyzer
from auditra.vision.prompts import DEFAULT_PROMPT_VERSION
from auditra.vision.service import VisionAnalysisService


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "gemini_api_key": "test-dummy-key-never-used",
        "gemini_model": "gemini-4-hydrogen",
        "gemini_timeout_seconds": 15,
    }
    base.update(overrides)
    return Settings(**base)


class _FakeInteractions:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self._handler(kwargs)


class _FakeClient:
    def __init__(self, handler: Any) -> None:
        self.interactions = _FakeInteractions(handler)


def _make_sharp_image_bytes(
    *,
    fmt: str = "JPEG",
    size: tuple[int, int] = (800, 600),
    background: tuple[int, int, int] = (140, 145, 150),
    stripe_color: tuple[int, int, int] = (30, 35, 40),
) -> bytes:
    """Create a high-contrast geometric image that passes local quality thresholds."""
    img = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(img)
    for x in range(20, size[0] - 20, 40):
        draw.rectangle([x, 40, x + 16, size[1] - 40], fill=stripe_color)
    buf = BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_dark_low_res_image_bytes() -> bytes:
    """Create a small, dark image that triggers low_resolution and too_dark warnings."""
    img = Image.new("RGB", (320, 240), (12, 12, 12))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 120, 120], fill=(18, 18, 18))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _make_job(
    *,
    evidence_items: list[EvidenceInput] | None = None,
    **overrides: Any,
) -> AnalysisJobInput:
    sharp_jpeg = _make_sharp_image_bytes(fmt="JPEG")
    payload: dict[str, Any] = {
        "job_id": "job-svc-001",
        "audit_id": "audit-svc-1",
        "submission_id": "sub-svc-1",
        "submission_version": 3,
        "rule_id": "rule_counter_unobstructed",
        "rule_version": "1.0",
        "rule_category": "store_operations",
        "rule_criterion": "Checkout counter and customer approach path must remain clear.",
        "required_view": "front_counter_wide",
        "na_eligible": False,
        "evidence_items": (
            evidence_items
            if evidence_items is not None
            else [
                EvidenceInput(
                    evidence_id="ev-svc-1",
                    image_bytes=sharp_jpeg,
                    media_type="image/jpeg",
                )
            ]
        ),
        "reference_image": None,
        "reference_image_required": False,
        "prompt_version": DEFAULT_PROMPT_VERSION,
        "model_name": None,
    }
    payload.update(overrides)
    return AnalysisJobInput(**payload)


def test_vision_analysis_service_satisfies_protocol() -> None:
    service: MultiRuleVisionService = VisionAnalysisService(settings=_make_settings())
    assert hasattr(service, "analyze_job")


def test_service_valid_single_and_multiple_evidence_preserves_identifiers_and_latency() -> None:
    sharp_jpeg = _make_sharp_image_bytes(fmt="JPEG")
    sharp_png = _make_sharp_image_bytes(fmt="PNG")

    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": "Stacked cartons obstruct the customer approach in ev-2.",
                    "evidence_ids": ["ev-1", "ev-2"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-2",
                            "label": "stacked_cartons",
                            "x_min": 0.1,
                            "y_min": 0.25,
                            "x_max": 0.55,
                            "y_max": 0.85,
                        }
                    ],
                }
            ),
        )
    )
    service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer_factory=lambda: GeminiVisionAnalyzer(
            settings=_make_settings(), client=fake_client
        ),
    )

    job = _make_job(
        evidence_items=[
            EvidenceInput(evidence_id="ev-1", image_bytes=sharp_jpeg, media_type="image/jpeg"),
            EvidenceInput(evidence_id="ev-2", image_bytes=sharp_png, media_type="image/png"),
        ]
    )
    result = service.analyze_job(job)

    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.FAIL
    assert result.finding.finding_id.strip()
    assert result.finding.job_id == job.job_id
    assert result.finding.audit_id == job.audit_id
    assert result.finding.rule_id == job.rule_id
    assert result.finding.submission_id == job.submission_id
    assert result.finding.submission_version == job.submission_version
    assert result.finding.evidence_ids == ["ev-1", "ev-2"]
    assert len(result.finding.bounding_regions) == 1
    assert result.finding.bounding_regions[0].label == "stacked_cartons"
    assert result.finding.quality_warnings == []
    assert result.finding.advisory_only is True
    assert result.finding.model_name == "gemini-4-hydrogen"
    assert result.finding.prompt_version == DEFAULT_PROMPT_VERSION
    assert result.finding.completed_at is not None
    assert result.error_code is None
    assert result.retryable is False
    assert result.latency_ms is not None and result.latency_ms >= 0
    assert len(fake_client.interactions.calls) == 1


def test_service_aggregates_and_deduplicates_quality_warnings_without_failing_compliance() -> None:
    dark_low_res = _make_dark_low_res_image_bytes()
    original_copy = bytes(dark_low_res)

    captured_warnings: list[QualityWarning] = []

    class _RecordingAnalyzer:
        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: Sequence[QualityWarning] = (),
        ) -> AnalysisJobResult:
            captured_warnings.extend(quality_warnings)
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id="fnd_rec_1",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[item.evidence_id for item in job.evidence_items],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="Counter surface appears clear despite dim lighting.",
                    quality_warnings=list(quality_warnings),
                    model_name="gemini-4-hydrogen",
                    prompt_version=job.prompt_version,
                    completed_at=datetime.now(timezone.utc),
                ),
                error_code=None,
                retryable=False,
                latency_ms=1,
            )

    service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer=_RecordingAnalyzer(),
    )
    job = _make_job(
        evidence_items=[
            EvidenceInput(evidence_id="ev-dark-1", image_bytes=dark_low_res, media_type="image/jpeg"),
            EvidenceInput(evidence_id="ev-dark-2", image_bytes=dark_low_res, media_type="image/jpeg"),
        ]
    )

    result = service.analyze_job(job)

    assert dark_low_res == original_copy
    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.PASS
    codes = [w.code for w in result.finding.quality_warnings]
    assert QualityWarningCode.LOW_RESOLUTION in codes
    assert QualityWarningCode.TOO_DARK in codes
    assert len(codes) == len(set(codes))
    assert all(w.severity == "warning" and w.guidance.strip() for w in result.finding.quality_warnings)
    assert captured_warnings == result.finding.quality_warnings


def test_service_supports_custom_dynamic_rule_and_optional_or_required_reference_image() -> None:
    sharp_jpeg = _make_sharp_image_bytes(fmt="JPEG")
    sharp_png = _make_sharp_image_bytes(fmt="PNG")

    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Display arrangement matches approved planogram reference.",
                    "evidence_ids": ["ev-ref-1"],
                    "bounding_regions": [],
                }
            ),
        )
    )
    service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer=GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client),
    )

    # Required reference rule with valid reference
    required_job = _make_job(
        rule_id="rule_reference_display_match",
        rule_category="visual_merchandising",
        rule_criterion="Display must match approved planogram.",
        required_view="display_front",
        evidence_items=[EvidenceInput(evidence_id="ev-ref-1", image_bytes=sharp_jpeg, media_type="image/jpeg")],
        reference_image=ReferenceImageInput(
            reference_image_id="ref-approved-1",
            image_bytes=sharp_png,
            media_type="image/png",
        ),
        reference_image_required=True,
    )
    req_result = service.analyze_job(required_job)
    assert req_result.finding.processing_status == ProcessingStatus.COMPLETED
    assert req_result.finding.proposed_outcome == ProposedOutcome.PASS

    # Dynamic custom rule outside the 6-rule catalog with optional reference image
    custom_job = _make_job(
        rule_id="rule_custom_cable_tray",
        rule_category="safety_compliance",
        rule_criterion="Under-desk cable tray cover must match standard photo.",
        required_view="under_counter",
        evidence_items=[EvidenceInput(evidence_id="ev-ref-1", image_bytes=sharp_jpeg, media_type="image/jpeg")],
        reference_image=ReferenceImageInput(
            reference_image_id="ref-opt-2",
            image_bytes=sharp_png,
            media_type="image/png",
        ),
        reference_image_required=False,
    )
    custom_result = service.analyze_job(custom_job)
    assert custom_result.finding.processing_status == ProcessingStatus.COMPLETED
    assert custom_result.finding.rule_id == "rule_custom_cable_tray"
    assert len(fake_client.interactions.calls) == 2


def test_service_empty_evidence_returns_insufficient_evidence_without_calling_gemini() -> None:
    called = False

    class _NeverCalledAnalyzer:
        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: Sequence[QualityWarning] = (),
        ) -> AnalysisJobResult:
            nonlocal called
            called = True
            raise AssertionError("Analyzer must not be called when evidence is empty")

    service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer=_NeverCalledAnalyzer(),
    )
    result = service.analyze_job(_make_job(evidence_items=[]))

    assert called is False
    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.INSUFFICIENT_EVIDENCE
    assert result.finding.evidence_ids == []
    assert result.finding.bounding_regions == []
    assert result.finding.advisory_only is True
    assert result.finding.completed_at is not None
    assert result.error_code is None
    assert result.retryable is False
    assert result.latency_ms is not None and result.latency_ms >= 0


def test_service_missing_required_reference_fails_without_calling_gemini() -> None:
    class _NeverCalledAnalyzer:
        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: Sequence[QualityWarning] = (),
        ) -> AnalysisJobResult:
            raise AssertionError("Analyzer must not be called without required reference image")

    service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer=_NeverCalledAnalyzer(),
    )
    for job in (
        _make_job(rule_id="rule_reference_display_match", reference_image=None),
        _make_job(
            rule_id="rule_custom_reference_check",
            reference_image=None,
            reference_image_required=True,
        ),
    ):
        result = service.analyze_job(job)
        assert result.finding.processing_status == ProcessingStatus.FAILED
        assert result.finding.proposed_outcome is None
        assert result.error_code == "missing_reference_image"
        assert result.retryable is False
        assert result.latency_ms is not None and result.latency_ms >= 0


def test_service_rejects_duplicate_evidence_ids_and_unsupported_media_types() -> None:
    sharp_jpeg = _make_sharp_image_bytes(fmt="JPEG")
    sharp_png = _make_sharp_image_bytes(fmt="PNG")

    with pytest.raises(ValidationError):
        _make_job(
            evidence_items=[
                EvidenceInput(evidence_id="ev-dup", image_bytes=sharp_jpeg, media_type="image/jpeg"),
                EvidenceInput(evidence_id="ev-dup", image_bytes=sharp_jpeg, media_type="image/jpeg"),
            ]
        )

    with pytest.raises(ValidationError):
        _make_job(
            evidence_items=[
                EvidenceInput(evidence_id="ev-gif", image_bytes=sharp_jpeg, media_type="image/gif")  # type: ignore[arg-type]
            ]
        )

    class _NeverCalledAnalyzer:
        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: Sequence[QualityWarning] = (),
        ) -> AnalysisJobResult:
            raise AssertionError("Analyzer must not be called for invalid inputs")

    service = VisionAnalysisService(settings=_make_settings(), analyzer=_NeverCalledAnalyzer())

    # Even if Validation was bypassed with model_construct, service rejects duplicate IDs.
    constructed_dup_job = AnalysisJobInput.model_construct(
        job_id="job-dup",
        audit_id="audit-dup",
        submission_id="sub-dup",
        submission_version=1,
        rule_id="rule_counter_unobstructed",
        rule_version="1.0",
        rule_category="store_operations",
        rule_criterion="Counter clear",
        required_view="front",
        na_eligible=False,
        evidence_items=[
            EvidenceInput.model_construct(
                evidence_id="ev-dup", image_bytes=sharp_jpeg, media_type="image/jpeg"
            ),
            EvidenceInput.model_construct(
                evidence_id="ev-dup", image_bytes=sharp_jpeg, media_type="image/jpeg"
            ),
        ],
        reference_image=None,
        reference_image_required=False,
        prompt_version=DEFAULT_PROMPT_VERSION,
        model_name=None,
    )
    with pytest.raises(ValidationError):
        service.analyze_job(constructed_dup_job)

    # Corrupt bytes and spoofed media type both map cleanly to invalid_image without calling Gemini.
    for bad_bytes in (b"corrupt-non-image-payload", sharp_png):
        bad_job = _make_job(
            evidence_items=[
                EvidenceInput(evidence_id="ev-bad", image_bytes=bad_bytes, media_type="image/jpeg")
            ]
        )
        result = service.analyze_job(bad_job)
        assert result.finding.processing_status == ProcessingStatus.FAILED
        assert result.finding.proposed_outcome is None
        assert result.error_code == "invalid_image"
        assert result.retryable is False


def test_service_blocks_unauthorized_evidence_ids_and_bounding_regions() -> None:
    class _BadEvidenceIdAnalyzer:
        def __init__(self, *, in_region: bool) -> None:
            self._in_region = in_region

        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: Sequence[QualityWarning] = (),
        ) -> AnalysisJobResult:
            finding = ProposedFindingV2.model_construct(
                finding_id="fnd_unauth",
                job_id=job.job_id,
                audit_id=job.audit_id,
                rule_id=job.rule_id,
                submission_id=job.submission_id,
                submission_version=job.submission_version,
                evidence_ids=["ev-svc-1"] if self._in_region else ["ev-unauthorized-leak"],
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.FAIL,
                observation="Blocked counter.",
                bounding_regions=(
                    [
                        BoundingRegion(
                            evidence_id="ev-unauthorized-leak",
                            label="box",
                            x_min=0.1,
                            y_min=0.1,
                            x_max=0.4,
                            y_max=0.4,
                        )
                    ]
                    if self._in_region
                    else []
                ),
                quality_warnings=list(quality_warnings),
                advisory_only=True,
                model_name="gemini-4-hydrogen",
                prompt_version=job.prompt_version,
                completed_at=datetime.now(timezone.utc),
            )
            return AnalysisJobResult.model_construct(
                finding=finding, error_code=None, retryable=False, latency_ms=1
            )

    job = _make_job()
    for in_region in (False, True):
        service = VisionAnalysisService(
            settings=_make_settings(),
            analyzer=_BadEvidenceIdAnalyzer(in_region=in_region),
        )
        result = service.analyze_job(job)
        assert result.finding.processing_status == ProcessingStatus.FAILED
        assert result.finding.proposed_outcome is None
        assert result.error_code == "invalid_evidence_ref"
        assert result.retryable is False
        assert "ev-unauthorized-leak" not in result.finding.evidence_ids
        assert result.finding.bounding_regions == []


def test_service_suppresses_invalid_bounding_box_without_discarding_valid_finding() -> None:
    class _InvalidGeometryAnalyzer:
        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: Sequence[QualityWarning] = (),
        ) -> AnalysisJobResult:
            finding = ProposedFindingV2.model_construct(
                finding_id="fnd_geom",
                job_id=job.job_id,
                audit_id=job.audit_id,
                rule_id=job.rule_id,
                submission_id=job.submission_id,
                submission_version=job.submission_version,
                evidence_ids=["ev-svc-1"],
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.FAIL,
                observation="Carton rests near the counter corner.",
                bounding_regions=[
                    BoundingRegion.model_construct(
                        evidence_id="ev-svc-1",
                        label="invalid_box",
                        x_min=0.8,
                        y_min=0.2,
                        x_max=0.3,
                        y_max=0.7,
                    ),
                    BoundingRegion(
                        evidence_id="ev-svc-1",
                        label="valid_box",
                        x_min=0.2,
                        y_min=0.2,
                        x_max=0.5,
                        y_max=0.6,
                    ),
                ],
                quality_warnings=list(quality_warnings),
                advisory_only=True,
                model_name="gemini-4-hydrogen",
                prompt_version=job.prompt_version,
                completed_at=datetime.now(timezone.utc),
            )
            return AnalysisJobResult(
                finding=finding, error_code=None, retryable=False, latency_ms=2
            )

    service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer=_InvalidGeometryAnalyzer(),
    )
    result = service.analyze_job(_make_job())

    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.FAIL
    assert result.finding.observation == "Carton rests near the counter corner."
    assert len(result.finding.bounding_regions) == 1
    assert result.finding.bounding_regions[0].label == "valid_box"


@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_code", "expected_retryable"),
    [
        (TimeoutError("timed out"), ProcessingStatus.PROVIDER_UNAVAILABLE, "timeout", True),
        (ConnectionError("network down"), ProcessingStatus.PROVIDER_UNAVAILABLE, "network_error", True),
        (
            genai_errors.APIError(
                429, {"error": {"message": "Rate limit exceeded; retry soon"}}, response=None
            ),
            ProcessingStatus.PROVIDER_UNAVAILABLE,
            "rate_limited",
            True,
        ),
        (
            genai_errors.APIError(
                503, {"error": {"message": "Service unavailable"}}, response=None
            ),
            ProcessingStatus.PROVIDER_UNAVAILABLE,
            "service_unavailable",
            True,
        ),
        (
            genai_errors.APIError(
                429, {"error": {"message": "Quota exceeded for billing account"}}, response=None
            ),
            ProcessingStatus.PROVIDER_UNAVAILABLE,
            "quota_exhausted",
            False,
        ),
        (
            genai_errors.APIError(
                401, {"error": {"message": "Invalid API key"}}, response=None
            ),
            ProcessingStatus.PROVIDER_UNAVAILABLE,
            "auth_error",
            False,
        ),
        (
            genai_errors.APIError(
                404, {"error": {"message": "Model not found"}}, response=None
            ),
            ProcessingStatus.PROVIDER_UNAVAILABLE,
            "unsupported_model",
            False,
        ),
    ],
)
def test_service_error_taxonomy_and_zero_internal_retries(
    exc: Exception,
    expected_status: ProcessingStatus,
    expected_code: str,
    expected_retryable: bool,
) -> None:
    def _raise(_kw: dict[str, Any]) -> Any:
        raise exc

    fake_client = _FakeClient(_raise)
    service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer=GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client),
    )

    result = service.analyze_job(_make_job())

    assert result.finding.processing_status == expected_status
    assert result.finding.proposed_outcome is None
    assert result.error_code == expected_code
    assert result.retryable is expected_retryable
    assert len(fake_client.interactions.calls) == 1


def test_service_handles_missing_credentials_malformed_schema_and_internal_error() -> None:
    # Missing credentials
    missing_cred_service = VisionAnalysisService(
        settings=_make_settings(gemini_api_key=""),
    )
    missing_cred_res = missing_cred_service.analyze_job(_make_job())
    assert missing_cred_res.finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert missing_cred_res.error_code == "missing_credentials"
    assert missing_cred_res.retryable is False

    # Malformed JSON & invalid schema from Gemini
    for bad_text, expected_code in (
        ("{not-json", "malformed_json"),
        ('{"proposed_outcome": "approve", "observation": "ok"}', "schema_validation_failed"),
    ):
        fake_client = _FakeClient(
            lambda _kw, text=bad_text: SimpleNamespace(status="completed", output_text=text)
        )
        service = VisionAnalysisService(
            settings=_make_settings(),
            analyzer=GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client),
        )
        res = service.analyze_job(_make_job())
        assert res.finding.processing_status == ProcessingStatus.FAILED
        assert res.finding.proposed_outcome is None
        assert res.error_code == expected_code
        assert res.retryable is False
        assert len(fake_client.interactions.calls) == 1

    # Unexpected unhandled exception raised by analyzer
    call_count = 0

    class _CrashingAnalyzer:
        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: Sequence[QualityWarning] = (),
        ) -> AnalysisJobResult:
            nonlocal call_count
            call_count += 1
            raise RuntimeError("unexpected crash")

    crash_service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer=_CrashingAnalyzer(),
    )
    crash_res = crash_service.analyze_job(_make_job())
    assert call_count == 1
    assert crash_res.finding.processing_status == ProcessingStatus.FAILED
    assert crash_res.finding.proposed_outcome is None
    assert crash_res.error_code == "internal_error"
    assert crash_res.retryable is False


def test_service_suppresses_absent_object_bounding_regions_while_keeping_observation() -> None:
    obs = "Required promotional signage is completely absent from the display wall."

    class _HallucinatedAbsentBoxAnalyzer:
        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: Sequence[QualityWarning] = (),
        ) -> AnalysisJobResult:
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id="fnd_absent_box",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=["ev-svc-1"],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.FAIL,
                    observation=obs,
                    bounding_regions=[
                        BoundingRegion(
                            evidence_id="ev-svc-1",
                            label="promotional_signage",
                            x_min=0.1,
                            y_min=0.1,
                            x_max=0.6,
                            y_max=0.5,
                        )
                    ],
                    quality_warnings=list(quality_warnings),
                    model_name="gemini-4-hydrogen",
                    prompt_version=job.prompt_version,
                    completed_at=datetime.now(timezone.utc),
                ),
                error_code=None,
                retryable=False,
                latency_ms=3,
            )

    service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer=_HallucinatedAbsentBoxAnalyzer(),
    )
    result = service.analyze_job(_make_job(rule_id="rule_promo_signage_visible"))

    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.FAIL
    assert result.finding.observation == obs
    assert result.finding.bounding_regions == []


def test_service_propagates_token_usage_from_gemini_and_sanitizes_invalid_telemetry() -> None:
    from auditra.vision.contracts import TokenUsage

    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Clear checkout counter.",
                    "evidence_ids": ["ev-svc-1"],
                    "bounding_regions": [],
                }
            ),
            usage=SimpleNamespace(
                total_input_tokens=512,
                total_output_tokens=48,
                total_tokens=560,
            ),
        )
    )
    service = VisionAnalysisService(
        settings=_make_settings(),
        analyzer=GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client),
    )
    res = service.analyze_job(_make_job())
    assert res.finding.processing_status == ProcessingStatus.COMPLETED
    assert res.token_usage == TokenUsage(
        input_token_count=512,
        output_token_count=48,
        total_token_count=560,
        cost_usd=None,
    )

    # Corrupted token_usage emitted by a custom analyzer does not crash or fail the finding
    class _CorruptUsageAnalyzer:
        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: Sequence[QualityWarning] = (),
        ) -> AnalysisJobResult:
            return AnalysisJobResult.model_construct(
                finding=ProposedFindingV2(
                    finding_id="fnd_corrupt_usage",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=["ev-svc-1"],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="Clear counter.",
                    quality_warnings=list(quality_warnings),
                    model_name="gemini-4-hydrogen",
                    prompt_version=job.prompt_version,
                    completed_at=datetime.now(timezone.utc),
                ),
                error_code=None,
                retryable=False,
                latency_ms=2,
                token_usage={"input_token_count": -99},
            )

    safe_res = VisionAnalysisService(
        settings=_make_settings(), analyzer=_CorruptUsageAnalyzer()
    ).analyze_job(_make_job())
    assert safe_res.finding.processing_status == ProcessingStatus.COMPLETED
    assert safe_res.token_usage is None
