"""FastAPI application entrypoint for Auditra AI."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from auditra.api.health import router as health_router
from auditra.config import Settings, get_settings
from auditra.db import build_engine


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the Auditra AI FastAPI application."""
    resolved = settings or get_settings()
    application = FastAPI(
        title=resolved.app_name,
        version=resolved.app_version,
    )
    application.state.settings = resolved
    application.state.engine = build_engine(resolved)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    application.include_router(health_router)
    return application


app = create_app()
