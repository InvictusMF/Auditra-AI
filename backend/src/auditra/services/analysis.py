"""Persistent analysis lifecycle, work claiming, validation, and bounded background dispatch."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import threading
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import and_, case, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from auditra.models import AnalysisFinding, AuditRule, ChecklistRule, Evidence
from auditra.services.storage import EvidenceStorage, StorageError
from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
    VisionAnalyzer,
)

logger = logging.getLogger(__name__)

PROCESSING_OBSERVATION = "Evidence accepted; vision analysis is in progress."
RECOVERED_PENDING_OBSERVATION = "Evidence accepted; analysis recovery is pending."
_TERMINAL_STATUSES = frozenset(
    {
        ProcessingStatus.COMPLETED,
        ProcessingStatus.PROVIDER_UNAVAILABLE,
        ProcessingStatus.FAILED,
    }
)
_ALLOWED_MEDIA_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})

AnalyzerFactory = Callable[[], VisionAnalyzer]


@dataclass(frozen=True, slots=True)
class ClaimedAnalysisJob:
    """Snapshot of a claimed analysis job with persisted evidence and rule context."""

    finding_id: str
    evidence_id: str
    audit_id: str
    rule_id: str
    claim_token: str
    storage_key: str
    media_type: str
    expected_byte_size: int
    expected_sha256_hex: str
    rule_criterion: str
    required_view: str


@dataclass(frozen=True, slots=True)
class TerminalAnalysisOutcome:
    """Validated terminal result ready for claim-checked database persistence."""

    processing_status: ProcessingStatus
    proposed_outcome: ProposedOutcome | None
    observation: str
    provider_finding_id: str | None = None


def _normalize_observation(text: str, fallback: str) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        cleaned = fallback
    if len(cleaned) <= 500:
        return cleaned
    return f"{cleaned[:497].rstrip()}..."


def _failed_outcome(
    observation: str,
    *,
    provider_finding_id: str | None = None,
) -> TerminalAnalysisOutcome:
    return TerminalAnalysisOutcome(
        processing_status=ProcessingStatus.FAILED,
        proposed_outcome=None,
        observation=_normalize_observation(
            observation,
            "Vision analysis failed due to a processing error.",
        ),
        provider_finding_id=provider_finding_id,
    )


def claim_next_analysis_job(
    session_factory: sessionmaker[Session],
    *,
    lease_seconds: int,
    preferred_evidence_id: str | None = None,
) -> ClaimedAnalysisJob | None:
    """Atomically claim one pending or expired-lease processing analysis job."""
    now = datetime.now(timezone.utc)
    lease_deadline = now + timedelta(seconds=lease_seconds)
    claim_token = uuid4().hex

    eligible_filter = or_(
        AnalysisFinding.processing_status == ProcessingStatus.PENDING.value,
        and_(
            AnalysisFinding.processing_status == ProcessingStatus.PROCESSING.value,
            or_(
                AnalysisFinding.lease_expires_at.is_(None),
                AnalysisFinding.lease_expires_at <= now,
            ),
        ),
    )

    order_clauses = []
    if preferred_evidence_id is not None:
        order_clauses.append(
            case(
                (AnalysisFinding.evidence_id == preferred_evidence_id, 0),
                else_=1,
            )
        )
    order_clauses.extend(
        [
            AnalysisFinding.created_at.asc(),
            AnalysisFinding.finding_id.asc(),
        ]
    )

    session = session_factory()
    try:
        finding = (
            session.execute(
                select(AnalysisFinding)
                .where(eligible_filter)
                .order_by(*order_clauses)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            .scalar_one_or_none()
        )
        if finding is None:
            session.rollback()
            return None

        row_context = session.execute(
            select(Evidence, ChecklistRule)
            .join(
                AuditRule,
                and_(
                    AuditRule.audit_id == Evidence.audit_id,
                    AuditRule.rule_id == Evidence.rule_id,
                ),
            )
            .join(
                ChecklistRule,
                and_(
                    ChecklistRule.checklist_id == AuditRule.checklist_id,
                    ChecklistRule.version == AuditRule.checklist_version,
                    ChecklistRule.rule_id == AuditRule.rule_id,
                ),
            )
            .where(Evidence.evidence_id == finding.evidence_id)
        ).one_or_none()

        if row_context is None:
            finding.processing_status = ProcessingStatus.FAILED.value
            finding.proposed_outcome = None
            finding.observation = "Persisted evidence or rule context could not be resolved."
            finding.claim_token = None
            finding.lease_expires_at = None
            finding.completed_at = now
            finding.updated_at = now
            session.commit()
            return None

        evidence, checklist_rule = row_context

        finding.processing_status = ProcessingStatus.PROCESSING.value
        finding.proposed_outcome = None
        finding.observation = PROCESSING_OBSERVATION
        finding.claim_token = claim_token
        finding.attempt_count = finding.attempt_count + 1
        finding.processing_started_at = now
        finding.lease_expires_at = lease_deadline
        finding.completed_at = None
        finding.updated_at = now

        claimed = ClaimedAnalysisJob(
            finding_id=finding.finding_id,
            evidence_id=evidence.evidence_id,
            audit_id=evidence.audit_id,
            rule_id=evidence.rule_id,
            claim_token=claim_token,
            storage_key=evidence.storage_key,
            media_type=evidence.media_type,
            expected_byte_size=evidence.byte_size,
            expected_sha256_hex=evidence.sha256_hex,
            rule_criterion=checklist_rule.criterion,
            required_view=checklist_rule.required_view,
        )
        session.commit()
        return claimed
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def build_analysis_request(
    job: ClaimedAnalysisJob,
    storage: EvidenceStorage,
) -> AnalysisRequest:
    """Load and integrity-verify private evidence bytes and construct AnalysisRequest."""
    if job.media_type not in _ALLOWED_MEDIA_TYPES:
        raise ValueError("Unsupported persisted evidence media type.")

    file_path = storage.get_existing_file_path(job.storage_key)
    try:
        image_bytes = file_path.read_bytes()
    except OSError as exc:
        raise StorageError("Unable to read stored evidence file.") from exc

    if not image_bytes:
        raise ValueError("Stored evidence file is empty.")

    if len(image_bytes) != job.expected_byte_size:
        raise ValueError("Stored evidence file size does not match persisted metadata.")

    actual_sha256 = hashlib.sha256(image_bytes).hexdigest()
    if actual_sha256 != job.expected_sha256_hex:
        raise ValueError("Stored evidence checksum does not match persisted metadata.")

    return AnalysisRequest(
        audit_id=job.audit_id,
        rule_id=job.rule_id,
        rule_criterion=job.rule_criterion,
        required_view=job.required_view,
        evidence_id=job.evidence_id,
        image_bytes=image_bytes,
        media_type=job.media_type,  # type: ignore[arg-type]
    )


def validate_analyzer_result(
    raw_result: object,
    job: ClaimedAnalysisJob,
) -> TerminalAnalysisOutcome:
    """Revalidate analyzer output against ProposedFinding and job correlation."""
    try:
        if isinstance(raw_result, ProposedFinding):
            validated = ProposedFinding.model_validate(raw_result.model_dump())
        elif isinstance(raw_result, dict):
            validated = ProposedFinding.model_validate(raw_result)
        else:
            return _failed_outcome(
                "Vision analyzer returned an unexpected result type."
            )
    except ValidationError:
        return _failed_outcome(
            "Vision analyzer returned a payload that violated the finding contract."
        )

    provider_finding_id = validated.finding_id

    if (
        validated.audit_id != job.audit_id
        or validated.rule_id != job.rule_id
        or validated.evidence_id != job.evidence_id
    ):
        return _failed_outcome(
            "Vision analyzer returned mismatched audit, rule, or evidence identifiers.",
            provider_finding_id=provider_finding_id,
        )

    if validated.processing_status not in _TERMINAL_STATUSES:
        return _failed_outcome(
            "Vision analyzer returned a non-terminal processing status.",
            provider_finding_id=provider_finding_id,
        )

    return TerminalAnalysisOutcome(
        processing_status=validated.processing_status,
        proposed_outcome=validated.proposed_outcome,
        observation=_normalize_observation(
            validated.observation,
            "Vision analysis finished.",
        ),
        provider_finding_id=provider_finding_id,
    )


def execute_claimed_job(
    job: ClaimedAnalysisJob,
    *,
    storage: EvidenceStorage,
    analyzer_factory: AnalyzerFactory,
) -> TerminalAnalysisOutcome:
    """Load private evidence bytes, invoke VisionAnalyzer, and validate output."""
    try:
        request = build_analysis_request(job, storage)
    except (StorageError, ValueError, ValidationError) as exc:
        logger.warning(
            "Evidence preflight failed for evidence_id=%s (%s)",
            job.evidence_id,
            type(exc).__name__,
        )
        return _failed_outcome(
            "Stored evidence file is missing or failed integrity verification."
        )
    except Exception as exc:
        logger.warning(
            "Unexpected error loading evidence_id=%s (%s)",
            job.evidence_id,
            type(exc).__name__,
        )
        return _failed_outcome(
            "Evidence preparation failed before vision analysis could start."
        )

    try:
        analyzer = analyzer_factory()
        raw_result = analyzer.analyze(request)
    except Exception as exc:
        logger.warning(
            "Vision analyzer raised an unexpected exception for evidence_id=%s (%s)",
            job.evidence_id,
            type(exc).__name__,
        )
        return _failed_outcome(
            "Vision analysis failed due to an unexpected processing error."
        )

    return validate_analyzer_result(raw_result, job)


def persist_terminal_outcome(
    session_factory: sessionmaker[Session],
    job: ClaimedAnalysisJob,
    outcome: TerminalAnalysisOutcome,
) -> bool:
    """Persist terminal state only if this worker still owns the active claim."""
    now = datetime.now(timezone.utc)
    session = session_factory()
    try:
        result = session.execute(
            update(AnalysisFinding)
            .where(
                AnalysisFinding.finding_id == job.finding_id,
                AnalysisFinding.processing_status == ProcessingStatus.PROCESSING.value,
                AnalysisFinding.claim_token == job.claim_token,
            )
            .values(
                processing_status=outcome.processing_status.value,
                proposed_outcome=(
                    outcome.proposed_outcome.value
                    if outcome.proposed_outcome is not None
                    else None
                ),
                observation=outcome.observation,
                advisory_only=True,
                provider_finding_id=outcome.provider_finding_id,
                claim_token=None,
                lease_expires_at=None,
                completed_at=now,
                updated_at=now,
            )
        )
        session.commit()
        updated = bool(result.rowcount and result.rowcount > 0)
        if not updated:
            logger.warning(
                "Skipped stale terminal update for finding_id=%s evidence_id=%s",
                job.finding_id,
                job.evidence_id,
            )
        return updated
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def release_claims_to_pending(
    session_factory: sessionmaker[Session],
    claim_tokens: set[str],
) -> int:
    """Return interrupted processing claims owned by this dispatcher back to pending."""
    if not claim_tokens:
        return 0
    now = datetime.now(timezone.utc)
    session = session_factory()
    try:
        result = session.execute(
            update(AnalysisFinding)
            .where(
                AnalysisFinding.processing_status == ProcessingStatus.PROCESSING.value,
                AnalysisFinding.claim_token.in_(list(claim_tokens)),
            )
            .values(
                processing_status=ProcessingStatus.PENDING.value,
                proposed_outcome=None,
                observation=RECOVERED_PENDING_OBSERVATION,
                claim_token=None,
                lease_expires_at=None,
                processing_started_at=None,
                updated_at=now,
            )
        )
        session.commit()
        return int(result.rowcount or 0)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


class AnalysisDispatcher:
    """Bounded database-backed background worker dispatcher for evidence analysis."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        storage: EvidenceStorage,
        analyzer_factory: AnalyzerFactory,
        worker_count: int = 2,
        poll_interval_seconds: float = 0.5,
        lease_seconds: int = 120,
        auto_start: bool = True,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._analyzer_factory = analyzer_factory
        self._worker_count = worker_count
        self._poll_interval_seconds = poll_interval_seconds
        self._lease_seconds = lease_seconds
        self.auto_start = auto_start

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wakeup_event = threading.Event()
        self._slots = threading.Semaphore(worker_count)
        self._executor: ThreadPoolExecutor | None = None
        self._loop_thread: threading.Thread | None = None
        self._active_claims: set[str] = set()
        self._active_futures: set[Future[None]] = set()
        self._hinted_evidence_ids: list[str] = []

    def start(self) -> None:
        """Start the background dispatcher thread and bounded worker pool."""
        with self._lock:
            if self._loop_thread is not None and self._loop_thread.is_alive():
                return
            self._stop_event.clear()
            self._wakeup_event.clear()
            self._slots = threading.Semaphore(self._worker_count)
            self._executor = ThreadPoolExecutor(
                max_workers=self._worker_count,
                thread_name_prefix="auditra-analysis",
            )
            self._loop_thread = threading.Thread(
                target=self._run_loop,
                name="auditra-analysis-dispatcher",
                daemon=True,
            )
            self._loop_thread.start()
        # Trigger an immediate initial scan for pending or expired-lease work.
        self._wakeup_event.set()

    def notify(self, evidence_id: str | None = None) -> None:
        """Wake the dispatcher immediately after a new evidence commit."""
        if evidence_id is not None:
            with self._lock:
                self._hinted_evidence_ids.append(evidence_id)
        self._wakeup_event.set()

    def process_one(self, preferred_evidence_id: str | None = None) -> bool:
        """Synchronously claim and process one eligible job (primarily for deterministic tests)."""
        job = claim_next_analysis_job(
            self._session_factory,
            lease_seconds=self._lease_seconds,
            preferred_evidence_id=preferred_evidence_id,
        )
        if job is None:
            return False
        self._execute_and_persist(job)
        return True

    def stop(self, timeout: float = 5.0) -> None:
        """Stop accepting new work, wait briefly for in-flight jobs, and release interrupted claims."""
        self._stop_event.set()
        self._wakeup_event.set()

        loop_thread: threading.Thread | None
        executor: ThreadPoolExecutor | None
        with self._lock:
            loop_thread = self._loop_thread
            executor = self._executor

        if loop_thread is not None:
            loop_thread.join(timeout=timeout)

        deadline = datetime.now(timezone.utc) + timedelta(seconds=timeout)
        while True:
            with self._lock:
                pending_futures = [f for f in self._active_futures if not f.done()]
            if not pending_futures:
                break
            remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                break
            threading.Event().wait(min(0.05, remaining))

        with self._lock:
            interrupted_tokens = set(self._active_claims)

        if interrupted_tokens:
            try:
                recovered = release_claims_to_pending(
                    self._session_factory,
                    interrupted_tokens,
                )
                logger.info(
                    "Released %d interrupted processing claim(s) back to pending on shutdown.",
                    recovered,
                )
            except SQLAlchemyError as exc:
                logger.warning(
                    "Unable to release interrupted claims during shutdown (%s).",
                    type(exc).__name__,
                )

        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)

        with self._lock:
            self._loop_thread = None
            self._executor = None

    def _pop_hint(self) -> str | None:
        with self._lock:
            if self._hinted_evidence_ids:
                return self._hinted_evidence_ids.pop(0)
            return None

    def _run_loop(self) -> None:
        error_backoff = self._poll_interval_seconds
        while not self._stop_event.is_set():
            if not self._slots.acquire(timeout=0.1):
                continue

            if self._stop_event.is_set():
                self._slots.release()
                break

            hinted_id = self._pop_hint()
            try:
                job = claim_next_analysis_job(
                    self._session_factory,
                    lease_seconds=self._lease_seconds,
                    preferred_evidence_id=hinted_id,
                )
                error_backoff = self._poll_interval_seconds
            except SQLAlchemyError as exc:
                self._slots.release()
                logger.warning(
                    "Analysis dispatcher database poll failed (%s); backing off.",
                    type(exc).__name__,
                )
                self._wakeup_event.wait(timeout=error_backoff)
                self._wakeup_event.clear()
                error_backoff = min(error_backoff * 2, 5.0)
                continue
            except Exception as exc:
                self._slots.release()
                logger.warning(
                    "Unexpected error claiming analysis job (%s).",
                    type(exc).__name__,
                )
                self._wakeup_event.wait(timeout=error_backoff)
                self._wakeup_event.clear()
                continue

            if job is None:
                self._slots.release()
                self._wakeup_event.wait(timeout=self._poll_interval_seconds)
                self._wakeup_event.clear()
                continue

            with self._lock:
                executor = self._executor
                if executor is None or self._stop_event.is_set():
                    self._slots.release()
                    try:
                        release_claims_to_pending(
                            self._session_factory,
                            {job.claim_token},
                        )
                    except SQLAlchemyError:
                        pass
                    break
                self._active_claims.add(job.claim_token)
                future = executor.submit(self._worker_task, job)
                self._active_futures.add(future)
                future.add_done_callback(self._on_future_done)

    def _on_future_done(self, future: Future[None]) -> None:
        with self._lock:
            self._active_futures.discard(future)

    def _worker_task(self, job: ClaimedAnalysisJob) -> None:
        try:
            self._execute_and_persist(job)
        except Exception as exc:
            logger.warning(
                "Unhandled worker error for evidence_id=%s (%s)",
                job.evidence_id,
                type(exc).__name__,
            )
        finally:
            with self._lock:
                self._active_claims.discard(job.claim_token)
            self._slots.release()
            self._wakeup_event.set()

    def _execute_and_persist(self, job: ClaimedAnalysisJob) -> None:
        outcome = execute_claimed_job(
            job,
            storage=self._storage,
            analyzer_factory=self._analyzer_factory,
        )
        try:
            persist_terminal_outcome(self._session_factory, job, outcome)
        except SQLAlchemyError as exc:
            logger.warning(
                "Failed to persist terminal finding for evidence_id=%s (%s)",
                job.evidence_id,
                type(exc).__name__,
            )
