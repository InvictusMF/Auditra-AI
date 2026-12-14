"""Gemini-backed implementation of the Batch 1 VisionAnalyzer contract."""

from __future__ import annotations

import base64
import json
from typing import Any, Protocol
from uuid import uuid4

from google import genai
from google.genai import _interactions_errors as interactions_errors
from google.genai import errors as genai_errors
from google.genai._gaos import errors as gaos_errors
import httpx
import httpx2
from pydantic import BaseModel, Field, ValidationError

from auditra.config import Settings, get_settings
from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
)

MAX_OBSERVATION_LENGTH = 500

_SYSTEM_INSTRUCTION = """You are an advisory visual compliance inspector for retail dealership audits.
Evaluate the provided photograph strictly against the supplied rule_criterion and required_view.
Never fabricate a pass or fail when required areas are obscured, cropped, or unreadable.

Return JSON matching the requested schema with:
- proposed_outcome:
  - "pass": The counter surface and customer approach path are clearly visible and unobstructed.
  - "fail": A visible obstruction (boxes, promotional standees, loose cables, clutter, or barriers) blocks the counter or customer approach path.
  - "insufficient_evidence": The image is readable as a photo, but required visual proof is missing, cropped out (for example, cropped above floor level hiding the customer approach), or too dark/blurry to verify the rule.
  - "needs_review": The required view is framed, but the scene is genuinely ambiguous and requires human auditor inspection.
- observation: One concise, factual sentence (1 to 500 characters) explaining what is visible in the frame and why it supports the proposed_outcome.
"""


class _GeminiVisionPayload(BaseModel):
    """Structured JSON payload expected from Gemini."""

    proposed_outcome: ProposedOutcome
    observation: str = Field(min_length=1, max_length=MAX_OBSERVATION_LENGTH)


class InteractionsResourceProtocol(Protocol):
    """Minimal subset of `client.interactions` required by GeminiVisionAnalyzer."""

    def create(self, **kwargs: Any) -> Any:
        """Create a model interaction synchronously."""
        ...


class GenAIClientProtocol(Protocol):
    """Minimal protocol satisfied by `google.genai.Client` and test doubles."""

    interactions: InteractionsResourceProtocol


def _new_finding_id() -> str:
    return f"fnd_{uuid4().hex[:16]}"


def _normalize_observation(text: str, fallback: str) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        cleaned = fallback
    if len(cleaned) <= MAX_OBSERVATION_LENGTH:
        return cleaned
    return f"{cleaned[: MAX_OBSERVATION_LENGTH - 3].rstrip()}..."


def _strip_markdown_fences(raw_text: str) -> str:
    stripped = raw_text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return stripped


def _build_user_prompt(request: AnalysisRequest) -> str:
    return (
        f"Audit rule ID: {request.rule_id}\n"
        f"Rule criterion: {request.rule_criterion}\n"
        f"Required view: {request.required_view}\n"
        "Inspect the attached photograph and return a JSON object with "
        "`proposed_outcome` and a concise `observation` (1-500 characters)."
    )


def _extract_status_code(exc: Exception) -> int | None:
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        return code
    return None


class GeminiVisionAnalyzer:
    """Synchronous Gemini adapter conforming to `auditra.vision.contracts.VisionAnalyzer`."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        client: GenAIClientProtocol | None = None,
    ) -> None:
        resolved_settings = settings or get_settings()
        raw_key = api_key if api_key is not None else resolved_settings.gemini_api_key
        self._api_key = raw_key.strip() if isinstance(raw_key, str) and raw_key.strip() else None
        resolved_model = model if model is not None else resolved_settings.gemini_model
        self._model = resolved_model.strip() or "gemini-4-hydrogen"
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else resolved_settings.gemini_timeout_seconds
        )
        self._client = client

    def _get_client(self) -> GenAIClientProtocol | None:
        if self._client is not None:
            return self._client
        if not self._api_key:
            return None
        self._client = genai.Client(
            api_key=self._api_key,
            http_options={"timeout": int(self._timeout_seconds * 1000)},
        )
        return self._client

    def _build_finding(
        self,
        request: AnalysisRequest,
        *,
        processing_status: ProcessingStatus,
        proposed_outcome: ProposedOutcome | None,
        observation: str,
        fallback_observation: str,
    ) -> ProposedFinding:
        return ProposedFinding(
            finding_id=_new_finding_id(),
            audit_id=request.audit_id,
            rule_id=request.rule_id,
            evidence_id=request.evidence_id,
            processing_status=processing_status,
            proposed_outcome=proposed_outcome,
            observation=_normalize_observation(observation, fallback_observation),
            advisory_only=True,
        )

    def _classify_exception(
        self, request: AnalysisRequest, exc: Exception
    ) -> ProposedFinding:
        if isinstance(exc, genai_errors.ContinuationInterruptedError):
            if isinstance(exc.__cause__, Exception):
                return self._classify_exception(request, exc.__cause__)
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation="Vision provider stream was interrupted before completion; please retry.",
                fallback_observation="Vision provider stream interrupted.",
            )

        if isinstance(
            exc,
            (
                TimeoutError,
                httpx.TimeoutException,
                httpx2.TimeoutException,
                interactions_errors.APITimeoutError,
            ),
        ):
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation="Vision provider request timed out before returning an analysis.",
                fallback_observation="Vision provider request timed out.",
            )

        if isinstance(
            exc,
            (
                ConnectionError,
                OSError,
                httpx.RequestError,
                httpx2.RequestError,
                gaos_errors.NoResponseError,
                interactions_errors.APIConnectionError,
            ),
        ):
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation="Vision provider could not be reached due to a network error.",
                fallback_observation="Vision provider network error.",
            )

        if isinstance(
            exc,
            (
                gaos_errors.ResponseValidationError,
                interactions_errors.APIResponseValidationError,
            ),
        ):
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned an unexpected response structure.",
                fallback_observation="Malformed vision provider response.",
            )

        if isinstance(
            exc,
            (
                genai_errors.APIError,
                gaos_errors.GenAiError,
                interactions_errors.APIError,
                interactions_errors.GeminiNextGenAPIClientError,
            ),
        ):
            status_code = _extract_status_code(exc)
            if status_code == 429:
                return self._build_finding(
                    request,
                    processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                    proposed_outcome=None,
                    observation="Vision provider quota or rate limit was exceeded; try again later.",
                    fallback_observation="Vision provider quota exhausted.",
                )
            if status_code in {401, 403}:
                return self._build_finding(
                    request,
                    processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                    proposed_outcome=None,
                    observation="Vision provider credentials were rejected; check API key configuration.",
                    fallback_observation="Vision provider authentication failed.",
                )
            if status_code == 408 or status_code is None or status_code >= 500:
                return self._build_finding(
                    request,
                    processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                    proposed_outcome=None,
                    observation="Vision provider is temporarily unavailable; please retry analysis.",
                    fallback_observation="Vision provider unavailable.",
                )
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation=f"Vision provider rejected the analysis request (HTTP {status_code}).",
                fallback_observation="Vision analysis request failed.",
            )

        return self._build_finding(
            request,
            processing_status=ProcessingStatus.FAILED,
            proposed_outcome=None,
            observation="Vision analysis failed due to an unexpected processing error.",
            fallback_observation="Vision analysis failed.",
        )

    def _parse_interaction_response(
        self, request: AnalysisRequest, interaction: Any
    ) -> ProposedFinding:
        interaction_status = getattr(interaction, "status", None)
        if interaction_status in {"failed", "cancelled"}:
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation=f"Vision provider interaction ended with status '{interaction_status}'.",
                fallback_observation="Vision provider interaction failed.",
            )

        raw_text = getattr(interaction, "output_text", None)
        if not isinstance(raw_text, str) or not raw_text.strip():
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned an empty response.",
                fallback_observation="Vision provider returned an empty response.",
            )

        cleaned_json = _strip_markdown_fences(raw_text)
        try:
            decoded = json.loads(cleaned_json)
        except json.JSONDecodeError:
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned malformed JSON output.",
                fallback_observation="Malformed JSON output.",
            )

        if not isinstance(decoded, dict):
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned a non-object JSON payload.",
                fallback_observation="Malformed JSON payload.",
            )

        raw_observation = decoded.get("observation")
        if not isinstance(raw_observation, str) or not raw_observation.strip():
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider omitted a valid observation message.",
                fallback_observation="Missing observation message.",
            )

        normalized_payload = {
            "proposed_outcome": decoded.get("proposed_outcome"),
            "observation": _normalize_observation(
                raw_observation,
                "Vision analysis completed.",
            ),
        }

        try:
            validated = _GeminiVisionPayload.model_validate(normalized_payload)
        except ValidationError:
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned an invalid outcome or payload.",
                fallback_observation="Invalid provider payload.",
            )

        return self._build_finding(
            request,
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=validated.proposed_outcome,
            observation=validated.observation,
            fallback_observation="Vision analysis completed.",
        )

    def analyze(self, request: AnalysisRequest) -> ProposedFinding:
        """Analyze an evidence image synchronously using the configured Gemini model."""
        client = self._get_client()
        if client is None:
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation=(
                    "Gemini API credentials are not configured; set "
                    "AUDITRA_GEMINI_API_KEY to run vision analysis."
                ),
                fallback_observation="Gemini API credentials are not configured.",
            )

        encoded_image = base64.b64encode(request.image_bytes).decode("ascii")
        try:
            interaction = client.interactions.create(
                model=self._model,
                system_instruction=_SYSTEM_INSTRUCTION,
                input=[
                    {"type": "text", "text": _build_user_prompt(request)},
                    {
                        "type": "image",
                        "data": encoded_image,
                        "mime_type": request.media_type,
                    },
                ],
                store=False,
                timeout=float(self._timeout_seconds),
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": _GeminiVisionPayload.model_json_schema(),
                },
            )
        except Exception as exc:
            return self._classify_exception(request, exc)

        return self._parse_interaction_response(request, interaction)
