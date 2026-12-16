"""Standalone PostgreSQL-backed Batch 2 analysis worker (`python -m auditra.worker`)."""

from __future__ import annotations

import argparse
import logging
import signal
import threading

from sqlalchemy.orm import Session, sessionmaker

from auditra.config import Settings, get_settings
from auditra.db import build_engine, build_session_factory
from auditra.services.jobs import process_one_job
from auditra.services.storage import StorageBackend, build_storage_backend
from auditra.services.vision_boundary import (
    MultiRuleJobAnalyzerProtocol,
    build_default_vision_service,
)

logger = logging.getLogger(__name__)


class AnalysisWorker:
    """Standalone polling worker executing `analysis_jobs` without FastAPI."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        storage: StorageBackend,
        analyzer: MultiRuleJobAnalyzerProtocol | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.session_factory = session_factory
        self.storage = storage
        self.analyzer = analyzer or build_default_vision_service(
            self.settings,
            reuse_client=True,
        )
        self._stop_event = threading.Event()

    def stop(self) -> None:
        """Signal the worker loop to exit cleanly."""
        self._stop_event.set()

    def run_once(self) -> str | None:
        """Claim and execute at most one pending or lease-expired job."""
        return process_one_job(
            self.session_factory,
            storage=self.storage,
            analyzer=self.analyzer,
            settings=self.settings,
        )

    def run(self, *, max_iterations: int | None = None) -> int:
        """Poll `analysis_jobs` until stopped or `max_iterations` idle cycles complete."""
        processed = 0
        iterations = 0
        while not self._stop_event.is_set():
            outcome = self.run_once()
            if outcome is not None:
                processed += 1
                continue
            iterations += 1
            if max_iterations is not None and iterations >= max_iterations:
                break
            self._stop_event.wait(self.settings.worker_poll_interval_seconds)
        return processed


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `uv run python -m auditra.worker`."""
    parser = argparse.ArgumentParser(
        description="Run the Auditra AI standalone PostgreSQL analysis worker.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Drain currently eligible jobs and exit cleanly.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    settings = get_settings()
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    storage = build_storage_backend(settings)
    worker = AnalysisWorker(
        session_factory=session_factory,
        storage=storage,
        settings=settings,
    )

    def _handle_signal(_signum: int, _frame: object) -> None:
        logger.info("Shutdown signal received; stopping worker loop.")
        worker.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    try:
        logger.info(
            "Starting Auditra analysis worker (storage=%s, poll=%.2fs, lease=%ds).",
            settings.storage_backend,
            settings.worker_poll_interval_seconds,
            settings.worker_lease_seconds,
        )
        processed = worker.run(max_iterations=1 if args.once else None)
        logger.info("Auditra analysis worker exited cleanly (processed=%d).", processed)
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
