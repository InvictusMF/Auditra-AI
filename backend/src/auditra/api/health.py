"""Liveness and PostgreSQL readiness endpoints."""

from typing import Literal

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from auditra.api.dependencies import get_request_settings
from auditra.config import Settings
from auditra.db import check_database_ready

router = APIRouter(prefix="/health", tags=["health"])


class LivenessResponse(BaseModel):
    """Typed response confirming the API process is running."""

    status: Literal["live"]
    service: str
    version: str


class ReadinessResponse(BaseModel):
    """Typed response reporting bounded PostgreSQL connectivity."""

    status: Literal["ready", "unavailable"]
    service: str
    database: Literal["connected", "unavailable"]
    detail: str | None = None


def verify_database_connectivity(
    request: Request,
    settings: Settings = Depends(get_request_settings),
) -> bool:
    """Check whether the application's configured database accepts queries."""
    engine = request.app.state.engine
    return check_database_ready(engine, timeout_ms=settings.db_check_timeout_ms)


@router.get("/live", response_model=LivenessResponse)
def health_live(settings: Settings = Depends(get_request_settings)) -> LivenessResponse:
    """Confirm the API process is alive without touching PostgreSQL."""
    return LivenessResponse(
        status="live",
        service="auditra-api",
        version=settings.app_version,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "Database connectivity check failed.",
        }
    },
)
def health_ready(
    is_ready: bool = Depends(verify_database_connectivity),
) -> ReadinessResponse | JSONResponse:
    """Run a bounded PostgreSQL connectivity check."""
    if is_ready:
        return ReadinessResponse(
            status="ready",
            service="auditra-api",
            database="connected",
        )

    payload = ReadinessResponse(
        status="unavailable",
        service="auditra-api",
        database="unavailable",
        detail="Database connectivity check failed.",
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload.model_dump(),
    )
