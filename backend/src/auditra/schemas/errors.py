"""Dual-compatible API error envelope schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ApiErrorDetailItem(BaseModel):
    """Sanitized validation error detail entry."""

    loc: list[str] | None = None
    msg: str
    type: str | None = None


class ApiErrorBody(BaseModel):
    """Structured error object embedded in all Batch 2 error responses."""

    code: str
    message: str
    details: list[ApiErrorDetailItem] | dict[str, Any] | None = None
    request_id: str | None = None


class ApiErrorEnvelope(BaseModel):
    """Dual-compatible error response preserving top-level `detail` alongside `error`."""

    error: ApiErrorBody
    detail: str
