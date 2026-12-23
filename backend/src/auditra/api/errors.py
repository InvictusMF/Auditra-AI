"""Shared API error types and FastAPI exception handlers."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

_DEFAULT_CODE_BY_STATUS: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    410: "TOKEN_EXPIRED",
    412: "PRECONDITION_FAILED",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    503: "SERVICE_UNAVAILABLE",
}


class ApiError(Exception):
    """Domain error serialized with the canonical dual-compatible error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: list[dict[str, Any]] | dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def new_request_id() -> str:
    """Return an opaque per-error request correlation identifier."""
    return f"req_{uuid4().hex[:12]}"


def build_error_payload(
    *,
    code: str,
    message: str,
    details: list[dict[str, Any]] | dict[str, Any] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Construct the canonical dual-compatible error response body."""
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details,
            "request_id": request_id or new_request_id(),
        },
        "detail": message,
    }


def register_exception_handlers(app: FastAPI) -> None:
    """Install canonical error handlers on the FastAPI application."""

    @app.exception_handler(ApiError)
    async def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                code=exc.code,
                message=exc.message,
                details=exc.details,
            ),
            headers=exc.headers,
        )

    @app.exception_handler(HTTPException)
    async def _handle_http_exception(_request: Request, exc: HTTPException) -> JSONResponse:
        message = (
            exc.detail
            if isinstance(exc.detail, str) and exc.detail.strip()
            else "Request could not be completed."
        )
        code = _DEFAULT_CODE_BY_STATUS.get(exc.status_code, "API_ERROR")
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(code=code, message=message),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        sanitized_details: list[dict[str, Any]] = []
        messages: list[str] = []
        for err in exc.errors():
            loc = [str(part) for part in err.get("loc", ())]
            msg = str(err.get("msg", "Invalid input."))
            err_type = str(err.get("type", "value_error"))
            sanitized_details.append({"loc": loc, "msg": msg, "type": err_type})
            messages.append(msg)
        summary = "; ".join(messages) if messages else "Request validation failed."
        if len(summary) > 240:
            summary = summary[:237].rstrip() + "..."
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=build_error_payload(
                code="VALIDATION_ERROR",
                message=summary,
                details=sanitized_details or None,
            ),
        )
