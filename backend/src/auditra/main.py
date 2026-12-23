"""FastAPI application entrypoint for Auditra AI."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import re

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from auditra.api.admin_accounts import router as admin_accounts_router
from auditra.api.admin_checklists import (
    admin_checklists_router,
    reference_images_router,
)
from auditra.api.admin_outlets import router as admin_outlets_router
from auditra.api.analytics import analytics_router
from auditra.api.audits import router as audits_router
from auditra.api.audits_b3 import audits_b3_router
from auditra.api.auth import router as auth_router
from auditra.api.errors import build_error_payload, register_exception_handlers
from auditra.api.evidence import router as evidence_router
from auditra.api.health import router as health_router
from auditra.api.notifications_b3 import jobs_b3_router, notifications_router
from auditra.api.reports import reports_router
from auditra.api.reviews import router as reviews_router
from auditra.api.tasks import audits_scoring_router, tasks_router
from auditra.config import Settings, get_settings
from auditra.db import build_engine, build_session_factory
from auditra.services.analysis import AnalysisDispatcher, AnalyzerFactory
from auditra.services.storage import (
    LocalEvidenceStorage,
    StorageBackend,
    build_storage_backend,
)
from auditra.services.vision_boundary import (
    QualityAssessorProtocol,
    build_default_quality_assessor,
)
from auditra.vision.contracts import VisionAnalyzer
from auditra.vision.gemini import GeminiVisionAnalyzer

_EVIDENCE_UPLOAD_PATH_RE = re.compile(
    r"^/api/v1/(?:"
    r"audits/[^/]+/rules/[^/]+/evidence"
    r"|audits/[^/]+/evidence"
    r"|audits/[^/]+/upload-intents/[^/]+/finalize"
    r"|tasks/[^/]+/proof-evidence"
    r"|admin/checklists/[^/]+/versions/[^/]+/rules/[^/]+/reference-image"
    r")$"
)
_MULTIPART_OVERHEAD_BYTES = 64 * 1024


class _PayloadTooLargeError(Exception):
    """Raised internally when a streamed upload exceeds the ASGI body limit."""


class UploadBodyLimitMiddleware:
    """Pure ASGI middleware bounding upload request bodies prior to multipart parsing."""

    def __init__(self, app: ASGIApp, *, max_upload_bytes: int) -> None:
        self.app = app
        self.max_upload_bytes = max_upload_bytes
        self.max_body_bytes = max_upload_bytes + _MULTIPART_OVERHEAD_BYTES

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if not _EVIDENCE_UPLOAD_PATH_RE.fullmatch(path):
            await self.app(scope, receive, send)
            return

        limit_msg = f"Uploaded image exceeds the {self.max_upload_bytes} byte limit."

        for header_name, header_val in scope.get("headers", ()):
            if header_name.lower() == b"content-length":
                try:
                    content_length = int(header_val.decode("ascii"))
                except (UnicodeDecodeError, ValueError):
                    content_length = None
                if content_length is not None and content_length > self.max_body_bytes:
                    response = JSONResponse(
                        status_code=413,
                        content=build_error_payload(
                            code="PAYLOAD_TOO_LARGE",
                            message=limit_msg,
                        ),
                    )
                    await response(scope, receive, send)
                    return
                break

        total_received = 0
        payload_too_large = False
        response_started = False

        async def _limited_receive() -> Message:
            nonlocal total_received, payload_too_large
            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                total_received += len(body)
                if total_received > self.max_body_bytes:
                    payload_too_large = True
                    raise _PayloadTooLargeError()
            return message

        async def _tracking_send(message: Message) -> None:
            nonlocal response_started
            if payload_too_large:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, _limited_receive, _tracking_send)
        except _PayloadTooLargeError:
            if response_started:
                raise
            response = JSONResponse(
                status_code=413,
                content=build_error_payload(
                    code="PAYLOAD_TOO_LARGE",
                    message=limit_msg,
                ),
            )
            await response(scope, receive, send)
            return

        if payload_too_large and not response_started:
            response = JSONResponse(
                status_code=413,
                content=build_error_payload(
                    code="PAYLOAD_TOO_LARGE",
                    message=limit_msg,
                ),
            )
            await response(scope, receive, send)


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
    dispatcher: AnalysisDispatcher = application.state.analysis_dispatcher
    if dispatcher.auto_start:
        dispatcher.start()
    try:
        yield
    finally:
        dispatcher.stop()
        engine = getattr(application.state, "engine", None)
        if engine is not None:
            engine.dispose()


def create_app(
    settings: Settings | None = None,
    *,
    analyzer: VisionAnalyzer | None = None,
    analyzer_factory: AnalyzerFactory | None = None,
    storage_backend: StorageBackend | None = None,
    quality_assessor: QualityAssessorProtocol | None = None,
) -> FastAPI:
    """Construct and configure the Auditra AI FastAPI application."""
    resolved = settings or get_settings()
    if analyzer_factory is not None:
        resolved_factory = analyzer_factory
    elif analyzer is not None:
        resolved_factory = lambda: analyzer
    else:
        resolved_factory = lambda: GeminiVisionAnalyzer(settings=resolved)

    engine = build_engine(resolved)
    session_factory = build_session_factory(engine)
    local_storage = LocalEvidenceStorage(resolved.resolve_evidence_storage_dir())
    resolved_storage = (
        storage_backend
        if storage_backend is not None
        else (
            build_storage_backend(resolved)
            if resolved.storage_backend == "s3"
            else local_storage
        )
    )
    dispatcher = AnalysisDispatcher(
        session_factory=session_factory,
        storage=local_storage,
        analyzer_factory=resolved_factory,
        worker_count=resolved.analysis_worker_count,
        poll_interval_seconds=resolved.analysis_poll_interval_seconds,
        lease_seconds=resolved.analysis_lease_seconds,
        auto_start=resolved.analysis_auto_dispatch,
    )

    application = FastAPI(
        title=resolved.app_name,
        version=resolved.app_version,
        lifespan=_lifespan,
    )
    application.state.settings = resolved
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.analyzer_factory = resolved_factory
    application.state.analysis_dispatcher = dispatcher
    application.state.storage_backend = resolved_storage
    application.state.quality_assessor = (
        quality_assessor or build_default_quality_assessor(resolved)
    )

    register_exception_handlers(application)

    application.add_middleware(
        UploadBodyLimitMiddleware,
        max_upload_bytes=resolved.max_upload_bytes,
    )
    allow_creds = "*" not in resolved.cors_origins
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origins,
        allow_credentials=allow_creds,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(admin_accounts_router)
    application.include_router(admin_outlets_router)
    application.include_router(admin_checklists_router)
    application.include_router(reference_images_router)
    application.include_router(audits_router)
    application.include_router(audits_b3_router)
    application.include_router(audits_scoring_router)
    application.include_router(tasks_router)
    application.include_router(reviews_router)
    application.include_router(evidence_router)
    application.include_router(notifications_router)
    application.include_router(jobs_b3_router)
    application.include_router(analytics_router)
    application.include_router(reports_router)
    return application


app = create_app()
