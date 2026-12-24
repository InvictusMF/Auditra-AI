"""Standalone PostgreSQL-backed analysis worker (`python -m auditra.worker`)."""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import time

from sqlalchemy.orm import Session, sessionmaker

from auditra.config import Settings, get_settings
from auditra.db import build_engine, build_session_factory
from auditra.services.jobs import process_one_job
from auditra.services.notifications import sweep_overdue_notifications
from auditra.services.storage import StorageBackend, build_storage_backend
from auditra.services.vision_boundary import (
    MultiRuleJobAnalyzerProtocol,
    build_default_vision_service,
)

logger = logging.getLogger(__name__)


class AnalysisWorker:
    """Standalone polling worker executing `analysis_jobs` and periodic overdue alert sweeps."""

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
        self._last_overdue_sweep: float | None = None

    def stop(self) -> None:
        """Signal the worker loop to exit cleanly."""
        self._stop_event.set()

    def run_overdue_sweep(self) -> int:
        """Run the idempotent overdue notification sweep in its own short transaction."""
        with self.session_factory() as session:
            try:
                count = sweep_overdue_notifications(session)
                session.commit()
                if count > 0:
                    logger.info("Overdue notification sweep emitted %d alert(s).", count)
                return count
            except Exception:
                session.rollback()
                logger.exception("Overdue notification sweep failed; rolled back cleanly.")
                return 0

    def _maybe_run_overdue_sweep(self, *, force: bool = False) -> None:
        interval = getattr(self.settings, "worker_overdue_sweep_interval_seconds", 60.0)
        now_mono = time.monotonic()
        if (
            force
            or self._last_overdue_sweep is None
            or (now_mono - self._last_overdue_sweep) >= interval
        ):
            self._last_overdue_sweep = now_mono
            self.run_overdue_sweep()

    def run_once(self) -> str | None:
        """Claim and execute at most one pending or lease-expired job."""
        return process_one_job(
            self.session_factory,
            storage=self.storage,
            analyzer=self.analyzer,
            settings=self.settings,
        )

    def run(self, *, max_iterations: int | None = None) -> int:
        """Poll `analysis_jobs` and run periodic overdue sweeps until stopped or idle cycles complete."""
        processed = 0
        iterations = 0
        self._maybe_run_overdue_sweep(force=True)
        while not self._stop_event.is_set():
            outcome = self.run_once()
            if outcome is not None:
                processed += 1
                self._maybe_run_overdue_sweep(force=False)
                continue
            self._maybe_run_overdue_sweep(force=False)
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
        help="Drain currently eligible jobs, run one overdue notification sweep, and exit cleanly.",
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
            "Starting Auditra analysis worker (storage=%s, poll=%.2fs, lease=%ds, overdue_sweep=%.1fs).",
            settings.storage_backend,
            settings.worker_poll_interval_seconds,
            settings.worker_lease_seconds,
            settings.worker_overdue_sweep_interval_seconds,
        )
        processed = worker.run(max_iterations=1 if args.once else None)
        logger.info("Auditra analysis worker exited cleanly (processed=%d).", processed)
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
