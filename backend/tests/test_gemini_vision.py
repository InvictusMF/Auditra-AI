"""Offline unit tests for the Gemini vision adapter and local CLI runner."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from google.genai import errors as genai_errors
from google.genai import _interactions_errors as interactions_errors
from google.genai._gaos import errors as gaos_errors
from google.genai._gaos.types.interactions.error import Error as GaosErrorDetail
import httpx
import httpx2
import pytest

from auditra.config import Settings
from auditra.vision.cli import main as cli_main
from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
    VisionAnalyzer,
)
from auditra.vision.gemini import GeminiVisionAnalyzer, MAX_OBSERVATION_LENGTH


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "environment": "test",
        "gemini_api_key": "test-dummy-key-never-used",
        "gemini_model": "gemini-4-hydrogen",
        "gemini_timeout_seconds": 15,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _make_request(**overrides: Any) -> AnalysisRequest:
    defaults: dict[str, Any] = {
        "audit_id": "aud_2026_12_voltra_s17",
        "rule_id": "rule_counter_unobstructed",
        "rule_criterion": (
            "Counter surface and direct customer approach path must remain clear."
        ),
        "required_view": "Full checkout counter and customer approach in one frame.",
        "evidence_id": "ev_20261211_s17_counter_01",
        "image_bytes": b"\xff\xd8\xff\xe0mock-jpeg-bytes",
        "media_type": "image/jpeg",
    }
    defaults.update(overrides)
    return AnalysisRequest(**defaults)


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


def _make_httpx_response(status_code: int, payload: dict[str, Any]) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        json=payload,
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1/interactions"),
    )


def test_gemini_adapter_satisfies_vision_analyzer_protocol() -> None:
    analyzer: VisionAnalyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(
            lambda _kw: SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "proposed_outcome": "pass",
                        "observation": "Counter and approach are clear.",
                    }
                ),
            )
        ),
    )
    assert isinstance(analyzer, GeminiVisionAnalyzer)


@pytest.mark.parametrize(
    ("outcome", "observation"),
    [
        (ProposedOutcome.PASS, "Counter surface and customer approach are clear."),
        (ProposedOutcome.FAIL, "Stacked cardboard boxes block the customer approach."),
        (
            ProposedOutcome.INSUFFICIENT_EVIDENCE,
            "Photo is cropped above floor level and hides the customer approach.",
        ),
        (
            ProposedOutcome.NEEDS_REVIEW,
            "Glare across the lower aisle obscures whether a cable crosses the path.",
        ),
    ],
)
def test_analyze_supports_all_four_proposed_outcomes(
    outcome: ProposedOutcome, observation: str
) -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": outcome.value,
                    "observation": observation,
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    request = _make_request()

    finding = analyzer.analyze(request)

    assert isinstance(finding, ProposedFinding)
    assert finding.processing_status == ProcessingStatus.COMPLETED
    assert finding.proposed_outcome == outcome
    assert finding.observation == observation
    assert finding.audit_id == request.audit_id
    assert finding.rule_id == request.rule_id
    assert finding.evidence_id == request.evidence_id
    assert finding.advisory_only is True
    assert finding.finding_id.startswith("fnd_")


def test_analyze_sends_criterion_required_view_and_encoded_image() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Full counter and approach visible and clear.",
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    request = _make_request(
        media_type="image/png",
        image_bytes=b"\x89PNG\r\n\x1a\nfake-png",
    )

    analyzer.analyze(request)

    assert len(fake_client.interactions.calls) == 1
    call = fake_client.interactions.calls[0]
    assert call["model"] == "gemini-4-hydrogen"
    assert call["store"] is False
    assert request.rule_criterion in call["input"][0]["text"]
    assert request.required_view in call["input"][0]["text"]
    assert call["input"][1] == {
        "type": "image",
        "data": base64.b64encode(request.image_bytes).decode("ascii"),
        "mime_type": "image/png",
    }
    assert call["response_format"]["type"] == "text"
    assert call["response_format"]["mime_type"] == "application/json"
    assert call["timeout"] == 15.0


def test_analyze_generates_unique_finding_ids_and_preserves_identifiers() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Clear counter.",
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    req_one = _make_request(
        audit_id="aud_custom_1",
        rule_id="rule_custom_1",
        evidence_id="ev_custom_1",
    )
    req_two = _make_request(
        audit_id="aud_custom_2",
        rule_id="rule_custom_2",
        evidence_id="ev_custom_2",
    )

    first = analyzer.analyze(req_one)
    second = analyzer.analyze(req_two)

    assert first.finding_id != second.finding_id
    assert first.audit_id == "aud_custom_1"
    assert first.rule_id == "rule_custom_1"
    assert first.evidence_id == "ev_custom_1"
    assert second.audit_id == "aud_custom_2"
    assert second.rule_id == "rule_custom_2"
    assert second.evidence_id == "ev_custom_2"


def test_analyze_truncates_observations_exceeding_500_chars() -> None:
    long_observation = "A" * 650
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "needs_review",
                    "observation": long_observation,
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.COMPLETED
    assert finding.proposed_outcome == ProposedOutcome.NEEDS_REVIEW
    assert 1 <= len(finding.observation) <= MAX_OBSERVATION_LENGTH
    assert finding.observation.endswith("...")


def test_analyze_handles_markdown_fenced_json_response() -> None:
    fenced = (
        "```json\n"
        '{"proposed_outcome": "fail", "observation": "Display stand blocks aisle."}\n'
        "```"
    )
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(status="completed", output_text=fenced)
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.COMPLETED
    assert finding.proposed_outcome == ProposedOutcome.FAIL
    assert finding.observation == "Display stand blocks aisle."


@pytest.mark.parametrize("api_key", [None, "", "   "])
def test_missing_api_key_returns_provider_unavailable(api_key: str | None) -> None:
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(gemini_api_key=api_key))
    request = _make_request()

    finding = analyzer.analyze(request)

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert finding.advisory_only is True
    assert finding.audit_id == request.audit_id
    assert finding.rule_id == request.rule_id
    assert finding.evidence_id == request.evidence_id
    assert 1 <= len(finding.observation) <= MAX_OBSERVATION_LENGTH


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError("timed out"),
        httpx2.ReadTimeout("read timed out"),
        httpx.ReadTimeout("read timed out"),
    ],
)
def test_provider_timeout_returns_provider_unavailable(exc: Exception) -> None:
    def _raise(_kw: dict[str, Any]) -> Any:
        raise exc

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert "timed out" in finding.observation.lower()


@pytest.mark.parametrize(
    "exc",
    [
        ConnectionError("connection reset"),
        httpx2.ConnectError("dns lookup failed"),
        gaos_errors.NoResponseError("no response received"),
    ],
)
def test_network_error_returns_provider_unavailable(exc: Exception) -> None:
    def _raise(_kw: dict[str, Any]) -> Any:
        raise exc

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert finding.advisory_only is True


def test_quota_exhaustion_429_returns_provider_unavailable() -> None:
    raw_res = _make_httpx_response(
        429, {"error": {"code": 429, "message": "Resource exhausted", "status": "RESOURCE_EXHAUSTED"}}
    )
    err_data = gaos_errors.CreateInteractionClientErrorData(
        error=GaosErrorDetail(code="429", message="Quota exceeded")
    )

    def _raise(_kw: dict[str, Any]) -> Any:
        raise gaos_errors.CreateInteractionClientError(err_data, raw_res)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert "quota" in finding.observation.lower()


def test_legacy_api_error_429_returns_provider_unavailable() -> None:
    def _raise(_kw: dict[str, Any]) -> Any:
        raise genai_errors.APIError(
            429,
            {"error": {"message": "Rate limit exceeded"}},
            response=None,
        )

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None


def test_server_error_503_returns_provider_unavailable() -> None:
    raw_res = _make_httpx_response(
        503, {"error": {"code": 503, "message": "Service unavailable"}}
    )
    err_data = gaos_errors.CreateInteractionServerErrorData(
        error=GaosErrorDetail(code="503", message="Service unavailable")
    )

    def _raise(_kw: dict[str, Any]) -> Any:
        raise gaos_errors.CreateInteractionServerError(err_data, raw_res)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None


def test_bad_request_400_returns_failed() -> None:
    raw_res = _make_httpx_response(
        400, {"error": {"code": 400, "message": "Invalid image bytes"}}
    )
    err_data = gaos_errors.CreateInteractionClientErrorData(
        error=GaosErrorDetail(code="400", message="Invalid image bytes")
    )

    def _raise(_kw: dict[str, Any]) -> Any:
        raise gaos_errors.CreateInteractionClientError(err_data, raw_res)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.FAILED
    assert finding.proposed_outcome is None


def test_interactions_timeout_and_connection_errors_return_provider_unavailable() -> None:
    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1/interactions")
    for exc in (
        interactions_errors.APITimeoutError(request=req),
        interactions_errors.APIConnectionError(message="network reset", request=req),
    ):
        analyzer = GeminiVisionAnalyzer(
            settings=_make_settings(),
            client=_FakeClient(lambda _kw, err=exc: (_ for _ in ()).throw(err)),
        )
        finding = analyzer.analyze(_make_request())
        assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
        assert finding.proposed_outcome is None


@pytest.mark.parametrize(
    ("status_code", "exc_cls", "expected_status"),
    [
        (429, interactions_errors.RateLimitError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (401, interactions_errors.AuthenticationError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (403, interactions_errors.PermissionDeniedError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (503, interactions_errors.InternalServerError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (400, interactions_errors.BadRequestError, ProcessingStatus.FAILED),
    ],
)
def test_interactions_status_errors_map_correctly(
    status_code: int,
    exc_cls: type[interactions_errors.APIStatusError],
    expected_status: ProcessingStatus,
) -> None:
    raw_res = _make_httpx_response(
        status_code,
        {"error": {"code": status_code, "message": f"HTTP {status_code}"}},
    )
    exc = exc_cls(f"Error code: {status_code}", response=raw_res, body=None)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )
    request = _make_request()
    finding = analyzer.analyze(request)

    assert finding.processing_status == expected_status
    assert finding.proposed_outcome is None


def test_interactions_response_validation_error_returns_failed() -> None:
    raw_res = _make_httpx_response(200, {"unexpected": "shape"})
    exc = interactions_errors.APIResponseValidationError(
        response=raw_res,
        body={"unexpected": "shape"},
    )
    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )

    finding = analyzer.analyze(_make_request())
    assert finding.processing_status == ProcessingStatus.FAILED
    assert finding.proposed_outcome is None


def test_continuation_interrupted_error_returns_provider_unavailable() -> None:
    exc = genai_errors.ContinuationInterruptedError(
        "Timed out during continuation",
        interaction_id="ix_1",
        continuation_token="tok_1",
    )
    exc.__cause__ = TimeoutError("deadline exceeded")

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )
    request = _make_request()
    finding = analyzer.analyze(request)

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None


@pytest.mark.parametrize(
    "raw_output",
    [
        "",
        "   ",
        "not json at all",
        '["unexpected", "array"]',
        '{"proposed_outcome": "approved", "observation": "Unknown label."}',
        '{"proposed_outcome": "pass", "observation": "   "}',
        '{"proposed_outcome": "pass"}',
    ],
)
def test_malformed_model_output_returns_failed(raw_output: str) -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(status="completed", output_text=raw_output)
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    request = _make_request()

    finding = analyzer.analyze(request)

    assert finding.processing_status == ProcessingStatus.FAILED
    assert finding.proposed_outcome is None


def test_interactions_timeout_and_connection_errors_return_provider_unavailable() -> None:
    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1/interactions")
    for exc in (
        interactions_errors.APITimeoutError(request=req),
        interactions_errors.APIConnectionError(message="network reset", request=req),
    ):
        analyzer = GeminiVisionAnalyzer(
            settings=_make_settings(),
            client=_FakeClient(lambda _kw, err=exc: (_ for _ in ()).throw(err)),
        )
        finding = analyzer.analyze(_make_request())
        assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
        assert finding.proposed_outcome is None


@pytest.mark.parametrize(
    ("status_code", "exc_cls", "expected_status"),
    [
        (429, interactions_errors.RateLimitError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (401, interactions_errors.AuthenticationError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (403, interactions_errors.PermissionDeniedError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (503, interactions_errors.InternalServerError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (400, interactions_errors.BadRequestError, ProcessingStatus.FAILED),
    ],
)
def test_interactions_status_errors_map_correctly(
    status_code: int,
    exc_cls: type[interactions_errors.APIStatusError],
    expected_status: ProcessingStatus,
) -> None:
    raw_res = _make_httpx_response(
        status_code,
        {"error": {"code": status_code, "message": f"HTTP {status_code}"}},
    )
    exc = exc_cls(f"Error code: {status_code}", response=raw_res, body=None)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )
    request = _make_request()
    finding = analyzer.analyze(request)

    assert finding.processing_status == expected_status
    assert finding.proposed_outcome is None


def test_interactions_response_validation_error_returns_failed() -> None:
    raw_res = _make_httpx_response(200, {"unexpected": "shape"})
    exc = interactions_errors.APIResponseValidationError(
        response=raw_res,
        body={"unexpected": "shape"},
    )
    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )

    finding = analyzer.analyze(_make_request())
    assert finding.processing_status == ProcessingStatus.FAILED
    assert finding.proposed_outcome is None


def test_continuation_interrupted_error_returns_provider_unavailable() -> None:
    exc = genai_errors.ContinuationInterruptedError(
        "Timed out during continuation",
        interaction_id="ix_1",
        continuation_token="tok_1",
    )
    exc.__cause__ = TimeoutError("deadline exceeded")

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )
    request = _make_request()
    finding = analyzer.analyze(request)

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert finding.audit_id == request.audit_id
    assert finding.rule_id == request.rule_id
    assert finding.evidence_id == request.evidence_id
    assert finding.advisory_only is True
    assert 1 <= len(finding.observation) <= MAX_OBSERVATION_LENGTH


def test_failed_interaction_status_returns_provider_unavailable() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(status="failed", output_text=None)
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None


def test_cli_runner_outputs_validated_finding_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    image_file = tmp_path / "counter_clear.jpg"
    image_file.write_bytes(b"\xff\xd8\xff\xe0local-test-image")

    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Checkout counter and approach are clear.",
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    exit_code = cli_main([str(image_file)], analyzer=analyzer)
    captured = capsys.readouterr()

    assert exit_code == 0
    parsed = ProposedFinding.model_validate_json(captured.out)
    assert parsed.processing_status == ProcessingStatus.COMPLETED
    assert parsed.proposed_outcome == ProposedOutcome.PASS
    assert parsed.evidence_id == "ev_local_counter_clear"


def test_cli_runner_rejects_unsupported_extension(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_file = tmp_path / "notes.txt"
    bad_file.write_text("not an image", encoding="utf-8")

    exit_code = cli_main([str(bad_file)])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "Unsupported image extension" in captured.err


# ---------------------------------------------------------------------------
# Batch 2 multi-rule analysis tests (Issue #11, Phase 3)
# ---------------------------------------------------------------------------

from auditra.vision.contracts import (  # noqa: E402
    AnalysisJobInput,
    AnalysisJobResult,
    EvidenceInput,
    ProposedFindingV2,
    QualityWarning,
    QualityWarningCode,
    ReferenceImageInput,
)
from auditra.vision.prompts import DEFAULT_PROMPT_VERSION  # noqa: E402

_B2_SAMPLE_JPEG = b"\xff\xd8\xff\xe0batch2-jpeg-bytes\xff\xd9"


def _make_b2_job(**overrides: Any) -> AnalysisJobInput:
    payload: dict[str, Any] = {
        "job_id": "job-b2-001",
        "audit_id": "audit-counter-1",
        "submission_id": "sub-100",
        "submission_version": 2,
        "rule_id": "rule_counter_unobstructed",
        "rule_version": "1.0",
        "rule_category": "store_operations",
        "rule_criterion": "The checkout counter and customer approach must be unobstructed.",
        "required_view": "front_counter_wide",
        "na_eligible": False,
        "evidence_items": [
            EvidenceInput(
                evidence_id="ev-b2-1",
                image_bytes=_B2_SAMPLE_JPEG,
                media_type="image/jpeg",
            )
        ],
        "reference_image": None,
        "reference_image_required": False,
        "prompt_version": DEFAULT_PROMPT_VERSION,
        "model_name": None,
    }
    payload.update(overrides)
    return AnalysisJobInput(**payload)


@pytest.mark.parametrize(
    ("outcome", "observation"),
    [
        (ProposedOutcome.PASS, "Counter surface and customer walkway are unobstructed."),
        (ProposedOutcome.FAIL, "Stacked carton blocks the customer side of the counter."),
        (
            ProposedOutcome.INSUFFICIENT_EVIDENCE,
            "Cropped framing hides the customer approach area.",
        ),
        (
            ProposedOutcome.NEEDS_REVIEW,
            "Heavy reflection prevents confirming whether the lane is clear.",
        ),
    ],
)
def test_multirule_supports_all_four_outcomes(
    outcome: ProposedOutcome, observation: str
) -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": outcome.value,
                    "observation": observation,
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [],
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    job = _make_b2_job()

    result = analyzer.analyze_multirule(job)

    assert isinstance(result, AnalysisJobResult)
    finding = result.finding
    assert isinstance(finding, ProposedFindingV2)
    assert finding.processing_status == ProcessingStatus.COMPLETED
    assert finding.proposed_outcome == outcome
    assert finding.observation == observation
    assert finding.evidence_ids == ["ev-b2-1"]
    assert finding.job_id == job.job_id
    assert finding.audit_id == job.audit_id
    assert finding.rule_id == job.rule_id
    assert finding.submission_id == job.submission_id
    assert finding.submission_version == job.submission_version
    assert finding.advisory_only is True
    assert finding.prompt_version == DEFAULT_PROMPT_VERSION
    assert finding.model_name == "gemini-4-hydrogen"
    assert finding.completed_at is not None
    assert result.error_code is None
    assert result.retryable is False
    assert result.latency_ms is not None and result.latency_ms >= 0


def test_multirule_multiple_evidence_and_reference_comparison() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": "Promotional topper differs from approved reference in ev-2.",
                    "evidence_ids": ["ev-1", "ev-2"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-2",
                            "label": "mismatched_topper",
                            "x_min": 0.15,
                            "y_min": 0.05,
                            "x_max": 0.65,
                            "y_max": 0.45,
                        }
                    ],
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    job = _make_b2_job(
        rule_id="rule_reference_display_match",
        rule_category="visual_merchandising",
        rule_criterion="End-cap arrangement must match approved reference planogram.",
        required_view="display_front",
        evidence_items=[
            EvidenceInput(evidence_id="ev-1", image_bytes=_B2_SAMPLE_JPEG, media_type="image/jpeg"),
            EvidenceInput(evidence_id="ev-2", image_bytes=_B2_SAMPLE_JPEG, media_type="image/jpeg"),
        ],
        reference_image=ReferenceImageInput(
            reference_image_id="ref-plan-1",
            image_bytes=_B2_SAMPLE_JPEG,
            media_type="image/jpeg",
        ),
        reference_image_required=True,
    )
    warning = QualityWarning(
        code=QualityWarningCode.BLURRY,
        severity="warning",
        guidance="Hold the camera steady.",
    )

    result = analyzer.analyze_multirule(job, quality_warnings=[warning])

    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.FAIL
    assert result.finding.evidence_ids == ["ev-1", "ev-2"]
    assert len(result.finding.bounding_regions) == 1
    assert result.finding.bounding_regions[0].evidence_id == "ev-2"
    assert result.finding.quality_warnings == [warning]

    sent_call = fake_client.interactions.calls[0]
    sent_images = [part for part in sent_call["input"] if part.get("type") == "image"]
    assert len(sent_images) == 3  # 2 evidence images + 1 approved reference image


def test_multirule_missing_required_reference_fails_without_provider_call() -> None:
    fake_client = _FakeClient(lambda _kw: pytest.fail("Provider should not be called"))
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    job = _make_b2_job(
        rule_id="rule_reference_display_match",
        rule_category="visual_merchandising",
        reference_image=None,
        reference_image_required=True,
    )

    result = analyzer.analyze_multirule(job)

    assert result.finding.processing_status == ProcessingStatus.FAILED
    assert result.finding.proposed_outcome is None
    assert result.error_code == "missing_reference_image"
    assert result.retryable is False
    assert fake_client.interactions.calls == []


def test_multirule_empty_evidence_returns_insufficient_evidence_without_provider_call() -> None:
    fake_client = _FakeClient(lambda _kw: pytest.fail("Provider should not be called"))
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    job = _make_b2_job(evidence_items=[])

    result = analyzer.analyze_multirule(job)

    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.INSUFFICIENT_EVIDENCE
    assert result.finding.evidence_ids == []
    assert result.error_code is None
    assert result.retryable is False
    assert fake_client.interactions.calls == []


def test_multirule_accepts_dynamic_custom_rule_outside_pilot_catalog() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Fire extinguisher seal and clearance look intact.",
                    "evidence_ids": ["ev-custom-1"],
                    "bounding_regions": [],
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    job = _make_b2_job(
        rule_id="rule_custom_fire_extinguisher",
        rule_category="safety_compliance",
        rule_criterion="Fire extinguisher must be mounted and unobstructed.",
        required_view="safety_corner",
        evidence_items=[
            EvidenceInput(
                evidence_id="ev-custom-1",
                image_bytes=_B2_SAMPLE_JPEG,
                media_type="image/jpeg",
            )
        ],
    )

    result = analyzer.analyze_multirule(job)

    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.PASS
    assert result.finding.rule_id == "rule_custom_fire_extinguisher"


def test_multirule_rejects_unauthorized_evidence_id() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": "Blocked aisle seen.",
                    "evidence_ids": ["ev-hallucinated-999"],
                    "bounding_regions": [],
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    result = analyzer.analyze_multirule(_make_b2_job())

    assert result.finding.processing_status == ProcessingStatus.FAILED
    assert result.finding.proposed_outcome is None
    assert result.error_code == "invalid_evidence_ref"
    assert result.retryable is False


def test_multirule_rejects_unauthorized_evidence_id_in_bounding_region() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": "Obstruction near register.",
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-other-dealer-photo",
                            "label": "obstruction",
                            "x_min": 0.1,
                            "y_min": 0.1,
                            "x_max": 0.4,
                            "y_max": 0.4,
                        }
                    ],
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    result = analyzer.analyze_multirule(_make_b2_job())

    assert result.finding.processing_status == ProcessingStatus.FAILED
    assert result.finding.proposed_outcome is None
    assert result.error_code == "invalid_evidence_ref"
    assert result.retryable is False


def test_multirule_suppresses_invalid_bounding_region_geometry_but_keeps_valid_boxes() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": "Cardboard box obstructs the counter approach.",
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-b2-1",
                            "label": "bad_zero_area",
                            "x_min": 0.5,
                            "y_min": 0.5,
                            "x_max": 0.5,
                            "y_max": 0.8,
                        },
                        {
                            "evidence_id": "ev-b2-1",
                            "label": "out_of_bounds",
                            "x_min": -0.2,
                            "y_min": 0.1,
                            "x_max": 1.3,
                            "y_max": 0.9,
                        },
                        {
                            "evidence_id": "ev-b2-1",
                            "label": "cardboard_box",
                            "x_min": 0.2,
                            "y_min": 0.3,
                            "x_max": 0.6,
                            "y_max": 0.8,
                        },
                    ],
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    result = analyzer.analyze_multirule(_make_b2_job())

    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.FAIL
    assert len(result.finding.bounding_regions) == 1
    assert result.finding.bounding_regions[0].label == "cardboard_box"


@pytest.mark.parametrize(
    ("raw_output", "expected_error_code"),
    [
        ("", "empty_output"),
        ("   \n\t", "empty_output"),
        ("{not valid json", "malformed_json"),
        ('{"proposed_outcome": "approve", "observation": "ok"}', "schema_validation_failed"),
        ('{"proposed_outcome": "pass"}', "schema_validation_failed"),
        ('["not", "an", "object"]', "malformed_json"),
    ],
)
def test_multirule_invalid_model_outputs_fail_non_retryably(
    raw_output: str, expected_error_code: str
) -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(status="completed", output_text=raw_output)
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    result = analyzer.analyze_multirule(_make_b2_job())

    assert result.finding.processing_status == ProcessingStatus.FAILED
    assert result.finding.proposed_outcome is None
    assert result.error_code == expected_error_code
    assert result.retryable is False
    assert len(fake_client.interactions.calls) == 1


def test_multirule_unsupported_prompt_version_fails_explicitly() -> None:
    fake_client = _FakeClient(lambda _kw: pytest.fail("Provider should not be called"))
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    result = analyzer.analyze_multirule(_make_b2_job(prompt_version="b2-v999"))

    assert result.finding.processing_status == ProcessingStatus.FAILED
    assert result.finding.proposed_outcome is None
    assert result.error_code == "unsupported_prompt_version"
    assert result.retryable is False
    assert fake_client.interactions.calls == []


def test_multirule_missing_credentials_non_retryable() -> None:
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(gemini_api_key=""))

    result = analyzer.analyze_multirule(_make_b2_job())

    assert result.finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert result.finding.proposed_outcome is None
    assert result.error_code == "missing_credentials"
    assert result.retryable is False


@pytest.mark.parametrize(
    ("exc", "expected_error_code", "expected_retryable"),
    [
        (TimeoutError("request timed out"), "timeout", True),
        (httpx.ReadTimeout("read timed out"), "timeout", True),
        (ConnectionError("socket closed"), "network_error", True),
        (httpx2.ConnectError("dns failed"), "network_error", True),
        (
            genai_errors.APIError(
                429, {"error": {"message": "Rate limit exceeded, retry shortly"}}, response=None
            ),
            "rate_limited",
            True,
        ),
        (
            genai_errors.APIError(
                503, {"error": {"message": "Service temporarily unavailable"}}, response=None
            ),
            "service_unavailable",
            True,
        ),
        (
            genai_errors.APIError(
                429,
                {"error": {"message": "Quota exceeded for billing project"}},
                response=None,
            ),
            "quota_exhausted",
            False,
        ),
        (
            genai_errors.APIError(
                401, {"error": {"message": "API key not valid"}}, response=None
            ),
            "auth_error",
            False,
        ),
        (
            genai_errors.APIError(
                404, {"error": {"message": "Model gemini-unknown not found"}}, response=None
            ),
            "unsupported_model",
            False,
        ),
    ],
)
def test_multirule_error_taxonomy_and_zero_internal_retries(
    exc: Exception, expected_error_code: str, expected_retryable: bool
) -> None:
    def _raise(_kw: dict[str, Any]) -> Any:
        raise exc

    fake_client = _FakeClient(_raise)
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    result = analyzer.analyze_multirule(_make_b2_job())

    assert result.finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert result.finding.proposed_outcome is None
    assert result.error_code == expected_error_code
    assert result.retryable is expected_retryable
    assert len(fake_client.interactions.calls) == 1


# ---------------------------------------------------------------------------
# Missing-object & non-visible bounding region filtering tests (Issue #11 fix)
# ---------------------------------------------------------------------------

_SIX_RULE_BOUNDING_CASES = [
    (
        "rule_counter_unobstructed",
        "store_operations",
        False,
        "Countertop promotional standee is completely absent from the customer approach.",
        "promotional_standee",
        "Stacked cardboard boxes obstruct the customer approach path.",
        "cardboard_boxes",
    ),
    (
        "rule_promo_signage_visible",
        "brand_merchandising",
        False,
        "Required promotional signage is completely absent from the display wall.",
        "promotional_signage",
        "Promotional banner is visibly torn and hanging crookedly on the wall.",
        "torn_promotional_banner",
    ),
    (
        "rule_product_display_organized",
        "merchandising_display",
        False,
        "Product demo display table is completely missing from the inspection bay.",
        "product_display_table",
        "Demo phones have tangled security cables across the display shelf.",
        "tangled_security_cables",
    ),
    (
        "rule_promotional_material_present",
        "brand_merchandising",
        False,
        "No brochure holder or promotional standee is visible in the designated zone.",
        "brochure_holder",
        "Promotional tent-card is visibly crushed and tipped over on the counter.",
        "crushed_tent_card",
    ),
    (
        "rule_inspection_area_clean",
        "store_hygiene",
        False,
        "Designated floor mat is absent and not present in the service bay.",
        "floor_mat",
        "Liquid spill and paper trash clutter the customer floor beside the counter.",
        "liquid_spill",
    ),
    (
        "rule_reference_display_match",
        "visual_merchandising",
        True,
        "Approved end-cap display unit is completely missing compared with the reference.",
        "end_cap_display",
        "Header banner on the end-cap display does not match the approved reference.",
        "mismatched_header_banner",
    ),
]


def _make_six_rule_job(rule_id: str, category: str, needs_ref: bool) -> AnalysisJobInput:
    ref = (
        ReferenceImageInput(
            reference_image_id="ref-six-1",
            image_bytes=_B2_SAMPLE_JPEG,
            media_type="image/jpeg",
        )
        if needs_ref
        else None
    )
    return _make_b2_job(
        rule_id=rule_id,
        rule_category=category,
        reference_image=ref,
        reference_image_required=needs_ref,
    )


@pytest.mark.parametrize(
    (
        "rule_id",
        "category",
        "needs_ref",
        "absent_obs",
        "absent_label",
        "visible_obs",
        "visible_label",
    ),
    _SIX_RULE_BOUNDING_CASES,
)
def test_multirule_suppresses_absent_regions_and_preserves_visible_defects_for_all_six_rules(
    rule_id: str,
    category: str,
    needs_ref: bool,
    absent_obs: str,
    absent_label: str,
    visible_obs: str,
    visible_label: str,
) -> None:
    job = _make_six_rule_job(rule_id, category, needs_ref)

    # 1a. Absent target object without structured flags (unstructured fallback catches it)
    absent_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": absent_obs,
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-b2-1",
                            "label": absent_label,
                            "x_min": 0.1,
                            "y_min": 0.1,
                            "x_max": 0.6,
                            "y_max": 0.7,
                        }
                    ],
                }
            ),
        )
    )
    absent_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=absent_client
    ).analyze_multirule(job)
    assert absent_res.finding.processing_status == ProcessingStatus.COMPLETED
    assert absent_res.finding.proposed_outcome == ProposedOutcome.FAIL
    assert absent_res.finding.observation == absent_obs
    assert absent_res.finding.bounding_regions == []

    # 1b. Absent target object with explicit structured flags (object_present=False / absent)
    structured_absent_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "target_visibility": "absent",
                    "observation": absent_obs,
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-b2-1",
                            "label": absent_label,
                            "x_min": 0.2,
                            "y_min": 0.2,
                            "x_max": 0.5,
                            "y_max": 0.5,
                            "object_present": False,
                            "visibility": "absent",
                        }
                    ],
                }
            ),
        )
    )
    struct_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=structured_absent_client
    ).analyze_multirule(job)
    assert struct_res.finding.observation == absent_obs
    assert struct_res.finding.bounding_regions == []

    # 2. Visible non-compliant object: valid bounding box is preserved
    visible_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "target_visibility": "visible_violation",
                    "observation": visible_obs,
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-b2-1",
                            "label": visible_label,
                            "x_min": 0.15,
                            "y_min": 0.2,
                            "x_max": 0.75,
                            "y_max": 0.85,
                            "object_present": True,
                            "visibility": "visible",
                        }
                    ],
                }
            ),
        )
    )
    visible_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=visible_client
    ).analyze_multirule(job)
    assert visible_res.finding.processing_status == ProcessingStatus.COMPLETED
    assert visible_res.finding.proposed_outcome == ProposedOutcome.FAIL
    assert visible_res.finding.observation == visible_obs
    assert len(visible_res.finding.bounding_regions) == 1
    assert visible_res.finding.bounding_regions[0].label == visible_label

    # 3. Invalid coordinates on visible violation drop invalid box cleanly without dropping observation
    invalid_coord_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "target_visibility": "visible_violation",
                    "observation": visible_obs,
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-b2-1",
                            "label": visible_label,
                            "x_min": 0.9,
                            "y_min": 0.2,
                            "x_max": 0.3,
                            "y_max": 0.8,
                        }
                    ],
                }
            ),
        )
    )
    invalid_coord_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=invalid_coord_client
    ).analyze_multirule(job)
    assert invalid_coord_res.finding.processing_status == ProcessingStatus.COMPLETED
    assert invalid_coord_res.finding.observation == visible_obs
    assert invalid_coord_res.finding.bounding_regions == []


def test_multirule_mixed_absent_and_visible_regions_drops_only_absent() -> None:
    obs = "Promotional signage is missing from the back wall, while stacked boxes block the counter."
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": obs,
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-b2-1",
                            "label": "promotional_signage",
                            "x_min": 0.1,
                            "y_min": 0.1,
                            "x_max": 0.4,
                            "y_max": 0.4,
                        },
                        {
                            "evidence_id": "ev-b2-1",
                            "label": "stacked_boxes",
                            "x_min": 0.5,
                            "y_min": 0.4,
                            "x_max": 0.9,
                            "y_max": 0.9,
                        },
                    ],
                }
            ),
        )
    )
    res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=fake_client
    ).analyze_multirule(_make_b2_job(rule_id="rule_promo_signage_visible"))

    assert res.finding.processing_status == ProcessingStatus.COMPLETED
    assert res.finding.proposed_outcome == ProposedOutcome.FAIL
    assert res.finding.observation == obs
    assert [r.label for r in res.finding.bounding_regions] == ["stacked_boxes"]


def test_multirule_insufficient_and_ambiguous_unverified_regions_are_suppressed() -> None:
    cropped_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "insufficient_evidence",
                    "target_visibility": "insufficient_evidence",
                    "observation": "Customer floor approach is cropped out of the frame.",
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-b2-1",
                            "label": "customer_approach",
                            "x_min": 0.1,
                            "y_min": 0.6,
                            "x_max": 0.9,
                            "y_max": 0.95,
                        }
                    ],
                }
            ),
        )
    )
    cropped_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=cropped_client
    ).analyze_multirule(_make_b2_job())
    assert cropped_res.finding.proposed_outcome == ProposedOutcome.INSUFFICIENT_EVIDENCE
    assert cropped_res.finding.bounding_regions == []
    assert "cropped out" in cropped_res.finding.observation.lower()

    ambiguous_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "needs_review",
                    "observation": "Signage visibility is ambiguous due to harsh glare.",
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-b2-1",
                            "label": "ambiguous_signage",
                            "x_min": 0.2,
                            "y_min": 0.2,
                            "x_max": 0.7,
                            "y_max": 0.6,
                            "visibility": "ambiguous",
                        }
                    ],
                }
            ),
        )
    )
    ambiguous_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=ambiguous_client
    ).analyze_multirule(_make_b2_job(rule_id="rule_promo_signage_visible"))
    assert ambiguous_res.finding.proposed_outcome == ProposedOutcome.NEEDS_REVIEW
    assert ambiguous_res.finding.bounding_regions == []
    assert "ambiguous" in ambiguous_res.finding.observation.lower()


def test_multirule_extracts_complete_partial_absent_and_invalid_sdk_usage() -> None:
    from auditra.vision.contracts import TokenUsage

    valid_json = json.dumps(
        {
            "proposed_outcome": "pass",
            "observation": "Counter surface and customer approach are clear.",
            "evidence_ids": ["ev-b2-1"],
            "bounding_regions": [],
        }
    )

    # 1. Complete Interactions API Usage object
    complete_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=valid_json,
            usage=SimpleNamespace(
                total_input_tokens=410,
                total_output_tokens=62,
                total_tokens=472,
            ),
        )
    )
    complete_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=complete_client
    ).analyze_multirule(_make_b2_job())
    assert complete_res.token_usage == TokenUsage(
        input_token_count=410,
        output_token_count=62,
        total_token_count=472,
        cost_usd=None,
    )

    # 2. Partially populated usage metadata preserves None without fabricating zeros
    partial_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=valid_json,
            usage=SimpleNamespace(
                total_input_tokens=325,
                total_output_tokens=None,
                total_tokens=None,
            ),
        )
    )
    partial_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=partial_client
    ).analyze_multirule(_make_b2_job())
    assert partial_res.token_usage is not None
    assert partial_res.token_usage.input_token_count == 325
    assert partial_res.token_usage.output_token_count is None
    assert partial_res.token_usage.total_token_count is None

    # 3. Missing usage metadata -> None
    absent_client = _FakeClient(
        lambda _kw: SimpleNamespace(status="completed", output_text=valid_json)
    )
    absent_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=absent_client
    ).analyze_multirule(_make_b2_job())
    assert absent_res.token_usage is None

    # 4. Invalid / inconsistent usage metadata must never fail a valid finding
    for bad_usage in (
        "unexpected-string-usage",
        SimpleNamespace(total_input_tokens=-10, total_output_tokens="bad", total_tokens=True),
        SimpleNamespace(total_input_tokens=200, total_output_tokens=80, total_tokens=100),
    ):
        bad_client = _FakeClient(
            lambda _kw, u=bad_usage: SimpleNamespace(
                status="completed", output_text=valid_json, usage=u
            )
        )
        res = GeminiVisionAnalyzer(
            settings=_make_settings(), client=bad_client
        ).analyze_multirule(_make_b2_job())
        assert res.finding.processing_status == ProcessingStatus.COMPLETED
        assert res.finding.proposed_outcome == ProposedOutcome.PASS
        assert res.token_usage is None

    # 5. GenerateContent-style usage_metadata fallback
    fallback_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=valid_json,
            usage=None,
            usage_metadata=SimpleNamespace(
                prompt_token_count=250,
                candidates_token_count=40,
                total_token_count=290,
            ),
        )
    )
    fallback_res = GeminiVisionAnalyzer(
        settings=_make_settings(), client=fallback_client
    ).analyze_multirule(_make_b2_job())
    assert fallback_res.token_usage == TokenUsage(
        input_token_count=250,
        output_token_count=40,
        total_token_count=290,
        cost_usd=None,
    )


def test_multirule_suppresses_missing_sign_label_and_retains_visible_defect_in_mixed_scene() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": "Promotional banner is absent while loose cables clutter the counter.",
                    "evidence_ids": ["ev-b2-1"],
                    "bounding_regions": [
                        {
                            "evidence_id": "ev-b2-1",
                            "label": "Missing sign",
                            "x_min": 0.15,
                            "y_min": 0.12,
                            "x_max": 0.55,
                            "y_max": 0.48,
                        },
                        {
                            "evidence_id": "ev-b2-1",
                            "label": "cluttered_cables",
                            "x_min": 0.4,
                            "y_min": 0.55,
                            "x_max": 0.85,
                            "y_max": 0.9,
                            "object_present": True,
                            "visibility": "visible",
                        },
                    ],
                }
            ),
        )
    )
    result = GeminiVisionAnalyzer(
        settings=_make_settings(), client=fake_client
    ).analyze_multirule(_make_b2_job(rule_id="rule_promo_signage_visible"))

    assert result.finding.processing_status == ProcessingStatus.COMPLETED
    assert result.finding.proposed_outcome == ProposedOutcome.FAIL
    assert [region.label for region in result.finding.bounding_regions] == ["cluttered_cables"]
