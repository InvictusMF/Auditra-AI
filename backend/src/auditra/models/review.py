"""SQLAlchemy 2 models for Batch 2 submissions, durable jobs, human review, retakes, and audit history."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from auditra.db import Base


class ReferenceImage(Base):
    """Private approved reference photograph linked to checklist rules."""

    __tablename__ = "reference_images"
    __table_args__ = (
        CheckConstraint("byte_size > 0", name="ck_reference_images_byte_size_positive"),
        CheckConstraint(
            "media_type IN ('image/jpeg', 'image/png')",
            name="ck_reference_images_media_type",
        ),
    )

    reference_image_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    media_type: Mapped[str] = mapped_column(String(32), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256_hex: Mapped[str] = mapped_column(String(64), nullable=False)
    uploaded_by: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class Submission(Base):
    """Versioned dealer submission (draft or immutable submitted manifest)."""

    __tablename__ = "submissions"
    __table_args__ = (
        UniqueConstraint(
            "audit_id",
            "submission_version",
            name="uq_submissions_audit_version",
        ),
        UniqueConstraint(
            "audit_id",
            "idempotency_key",
            name="uq_submissions_audit_idempotency",
        ),
        UniqueConstraint(
            "submission_id",
            "audit_id",
            name="uq_submissions_id_audit",
        ),
        CheckConstraint(
            "submission_version >= 1",
            name="ck_submissions_version_positive",
        ),
        CheckConstraint(
            "submission_type IN ('initial', 'retake')",
            name="ck_submissions_type",
        ),
        CheckConstraint(
            "status IN ('draft', 'submitted')",
            name="ck_submissions_status",
        ),
        CheckConstraint("revision >= 1", name="ck_submissions_revision_positive"),
    )

    submission_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("audits.audit_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submission_version: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    submission_type: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="initial",
        server_default="initial",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="draft",
        server_default="draft",
    )
    rule_evidence_map: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    submitted_by: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    evidence_links: Mapped[list[SubmissionEvidence]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
    )
    na_requests: Mapped[list[NaRequest]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
    )
    analysis_jobs: Mapped[list[AnalysisJob]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
    )


class SubmissionEvidence(Base):
    """Frozen manifest associating submitted evidence photos with audit rules."""

    __tablename__ = "submission_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            ondelete="CASCADE",
            name="fk_submission_evidence_submission",
        ),
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="CASCADE",
            name="fk_submission_evidence_audit_rule",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "audit_id"],
            ["evidence.evidence_id", "evidence.audit_id"],
            ondelete="RESTRICT",
            name="fk_submission_evidence_evidence_audit",
        ),
    )

    submission_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    submission: Mapped[Submission] = relationship(
        back_populates="evidence_links",
        foreign_keys=[submission_id, audit_id],
    )


class NaRequest(Base):
    """Dealer N/A justification and auditor resolution record for an eligible rule."""

    __tablename__ = "na_requests"
    __table_args__ = (
        ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            ondelete="CASCADE",
            name="fk_na_requests_submission",
        ),
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="CASCADE",
            name="fk_na_requests_audit_rule",
        ),
        UniqueConstraint(
            "submission_id",
            "rule_id",
            name="uq_na_requests_submission_rule",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected')",
            name="ck_na_requests_status",
        ),
    )

    na_request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    submission_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="pending",
        server_default="pending",
    )
    requested_by: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    decided_by: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    submission: Mapped[Submission] = relationship(
        back_populates="na_requests",
        foreign_keys=[submission_id, audit_id],
    )


class AnalysisJob(Base):
    """Durable PostgreSQL-backed analysis job claimed and retried by standalone workers."""

    __tablename__ = "analysis_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            ondelete="CASCADE",
            name="fk_analysis_jobs_submission",
        ),
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="CASCADE",
            name="fk_analysis_jobs_audit_rule",
        ),
        ForeignKeyConstraint(
            ["proof_id", "audit_id"],
            ["correction_proof_attempts.proof_id", "correction_proof_attempts.audit_id"],
            ondelete="CASCADE",
            use_alter=True,
            name="fk_analysis_jobs_proof_audit",
        ),
        CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'provider_unavailable', 'failed')",
            name="ck_analysis_jobs_status",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="ck_analysis_jobs_attempt_count_nonnegative",
        ),
        CheckConstraint(
            "max_attempts >= 1",
            name="ck_analysis_jobs_max_attempts_positive",
        ),
        CheckConstraint(
            "submission_version >= 1",
            name="ck_analysis_jobs_submission_version_positive",
        ),
        CheckConstraint(
            "job_purpose IN ('initial_review', 'retake_review', 'correction_comparison')",
            name="ck_analysis_jobs_purpose",
        ),
        CheckConstraint(
            "verification_mode IN ('visual_only', 'mixed', 'manual_only')",
            name="ck_analysis_jobs_verification_mode",
        ),
        CheckConstraint(
            "input_version >= 1",
            name="ck_analysis_jobs_input_version_positive",
        ),
        CheckConstraint(
            "(job_purpose = 'correction_comparison' AND proof_id IS NOT NULL) OR "
            "(job_purpose IN ('initial_review', 'retake_review') AND proof_id IS NULL)",
            name="ck_analysis_jobs_purpose_proof_invariant",
        ),
        CheckConstraint(
            "privacy_disposition IS NULL OR privacy_disposition IN "
            "('cleared', 'blocked_consent_absent', 'blocked_consent_withdrawn', "
            "'blocked_uncertain_masking', 'blocked_insufficient_clearance')",
            name="ck_analysis_jobs_privacy_disposition",
        ),
        Index(
            "ux_analysis_jobs_submission_noncorrection",
            "job_purpose",
            "submission_id",
            "rule_id",
            "input_version",
            unique=True,
            postgresql_where=text("proof_id IS NULL"),
        ),
        Index(
            "ux_analysis_jobs_correction_proof",
            "proof_id",
            "rule_id",
            "input_version",
            unique=True,
            postgresql_where=text("job_purpose = 'correction_comparison'"),
        ),
        Index(
            "ix_analysis_jobs_poll",
            "status",
            "next_retry_at",
            "lease_expires_at",
        ),
        Index("ix_analysis_jobs_audit_rule", "audit_id", "rule_id"),
    )

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    submission_id: Mapped[str] = mapped_column(String(64), nullable=False)
    submission_version: Mapped[int] = mapped_column(Integer, nullable=False)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    job_purpose: Mapped[str] = mapped_column(
        String(32), nullable=False, default="initial_review", server_default="initial_review"
    )
    verification_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="visual_only", server_default="visual_only"
    )
    proof_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    privacy_disposition: Mapped[str | None] = mapped_column(String(48), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        server_default="pending",
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=3,
        server_default="3",
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processing_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    retryable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    submission: Mapped[Submission] = relationship(
        back_populates="analysis_jobs",
        foreign_keys=[submission_id, audit_id],
    )


class HumanReviewDecision(Base):
    """Independent human auditor decision preserving complete historical versions."""

    __tablename__ = "human_review_decisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            ondelete="CASCADE",
            name="fk_human_decisions_submission",
        ),
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="CASCADE",
            name="fk_human_decisions_audit_rule",
        ),
        CheckConstraint(
            "decision_type IN ('confirm_ai', 'override_ai', 'manual_decision', 'accept_na', 'reject_na', 'request_retake')",
            name="ck_human_decisions_type",
        ),
        CheckConstraint(
            "final_outcome IS NULL OR final_outcome IN ('pass', 'fail', 'not_applicable')",
            name="ck_human_decisions_outcome",
        ),
        CheckConstraint(
            "submission_version >= 1",
            name="ck_human_decisions_submission_version_positive",
        ),
        Index("ix_human_decisions_audit_rule", "audit_id", "rule_id"),
        Index(
            "ux_human_decisions_current_rule",
            "audit_id",
            "rule_id",
            unique=True,
            postgresql_where=text("is_current = true"),
        ),
    )

    decision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    submission_id: Mapped[str] = mapped_column(String(64), nullable=False)
    submission_version: Mapped[int] = mapped_column(Integer, nullable=False)
    finding_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("analysis_findings.finding_id", ondelete="SET NULL"),
        nullable=True,
    )
    decision_type: Mapped[str] = mapped_column(String(32), nullable=False)
    final_outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    linked_evidence_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    decided_by: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )


class RetakeRequest(Base):
    """Persisted retake request with independent deadline and resolution tracking."""

    __tablename__ = "retake_requests"
    __table_args__ = (
        ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            ondelete="CASCADE",
            name="fk_retakes_submission",
        ),
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="CASCADE",
            name="fk_retakes_audit_rule",
        ),
        CheckConstraint(
            "status IN ('open', 'resubmitted', 'resolved')",
            name="ck_retakes_status",
        ),
        Index("ix_retakes_audit_rule_status", "audit_id", "rule_id", "status"),
    )

    retake_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    submission_id: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_by: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    retake_due_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="open",
        server_default="open",
    )
    resolved_submission_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("submissions.submission_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class AuditEvent(Base):
    """Immutable chronological audit trail event with actor attribution and payload."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_audit_created", "audit_id", "created_at"),
    )

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("audits.audit_id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_user_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
