"""FastAPI dependencies for settings, database sessions, storage, and identity."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from auditra.config import Settings, get_settings
from auditra.services.analysis import AnalysisDispatcher
from auditra.services.authorization import resolve_development_identity
from auditra.services.storage import EvidenceStorage


def get_request_settings(request: Request) -> Settings:
    """Return the Settings instance attached to the active FastAPI app."""
    app_settings = getattr(request.app.state, "settings", None)
    if isinstance(app_settings, Settings):
        return app_settings
    return get_settings()


def get_db_session(request: Request) -> Iterator[Session]:
    """Provide a per-request SQLAlchemy session with reliable rollback/close."""
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    session = session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_current_user_id(
    request: Request,
    settings: Settings = Depends(get_request_settings),
) -> str:
    """Resolve the authenticated caller identity for protected routes."""
    return resolve_development_identity(request, settings)


def get_evidence_storage(
    settings: Settings = Depends(get_request_settings),
) -> EvidenceStorage:
    """Construct the private evidence storage service for the active settings."""
    return EvidenceStorage(settings.resolve_evidence_storage_dir())


def get_analysis_dispatcher(request: Request) -> AnalysisDispatcher:
    """Return the application's background analysis dispatcher."""
    return request.app.state.analysis_dispatcher
