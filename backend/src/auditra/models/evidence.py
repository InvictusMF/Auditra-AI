"""Relational models for private evidence uploads and advisory analysis findings."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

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
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from auditra.db import Base

if TYPE_CHECKING:
    from auditra.models.audit import AuditRule


class Evidence(Base):
    """Persisted metadata for an accepted photographic evidence upload."""

    __tablename__ = "evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="RESTRICT",
            name="fk_evidence_audit_rule",
        ),
        UniqueConstraint(
            "evidence_id",
            "audit_id",
            "rule_id",
            name="uq_evidence_id_audit_rule",
        ),
        UniqueConstraint(
            "evidence_id",
            "audit_id",
            name="uq_evidence_id_audit",
        ),
        UniqueConstraint(
            "audit_id",
            "rule_id",
            "upload_sequence",
            name="uq_evidence_audit_rule_seq",
        ),
        CheckConstraint("byte_size > 0", name="ck_evidence_byte_size_positive"),
        CheckConstraint(
            "upload_sequence >= 1",
            name="ck_evidence_upload_sequence_positive",
        ),
        CheckConstraint(
            "media_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name="ck_evidence_media_type",
        ),
        CheckConstraint(
            "evidence_purpose IN ('submission', 'correction_proof')",
            name="ck_evidence_purpose",
        ),
        Index("ix_evidence_audit_rule_seq", "audit_id", "rule_id", "upload_sequence"),
    )

    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    uploaded_by: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    media_type: Mapped[str] = mapped_column(String(32), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    sha256_hex: Mapped[str] = mapped_column(String(64), nullable=False)
    upload_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    evidence_purpose: Mapped[str] = mapped_column(
        String(24), nullable=False, default="submission", server_default="submission"
    )
    batch_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("upload_batches.batch_id", ondelete="SET NULL", use_alter=True), nullable=True
    )
    intent_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("upload_intents.intent_id", ondelete="SET NULL", use_alter=True), nullable=True
    )
    perceptual_hash_hex: Mapped[str | None] = mapped_column(String(16), nullable=True)
    exif_orientation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    derived_privacy_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    privacy_redacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    training_excluded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    quality_warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    audit_rule: Mapped[AuditRule] = relationship(
        back_populates="evidence_items",
        foreign_keys="[Evidence.audit_id, Evidence.rule_id]",
    )
    finding: Mapped[AnalysisFinding | None] = relationship(
        back_populates="evidence",
        uselist=False,
        cascade="all, delete-orphan",
        foreign_keys="[AnalysisFinding.evidence_id, AnalysisFinding.audit_id, AnalysisFinding.rule_id]",
    )


class AnalysisFinding(Base):
    """Persistent advisory vision analysis record tied to evidence or an analysis job."""

    __tablename__ = "analysis_findings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["evidence_id", "audit_id", "rule_id"],
            ["evidence.evidence_id", "evidence.audit_id", "evidence.rule_id"],
            ondelete="CASCADE",
            name="fk_findings_evidence_audit_rule",
        ),
        CheckConstraint(
            "processing_status IN ('pending', 'processing', 'completed', 'provider_unavailable', 'failed')",
            name="ck_findings_processing_status",
        ),
        CheckConstraint(
            "proposed_outcome IS NULL OR proposed_outcome IN ('pass', 'fail', 'insufficient_evidence', 'needs_review')",
            name="ck_findings_proposed_outcome_values",
        ),
        CheckConstraint(
            "(processing_status = 'completed' AND proposed_outcome IS NOT NULL) "
            "OR (processing_status <> 'completed' AND proposed_outcome IS NULL)",
            name="ck_findings_status_outcome_invariant",
        ),
        CheckConstraint("advisory_only = true", name="ck_findings_advisory_only"),
        CheckConstraint(
            "length(observation) >= 1 AND length(observation) <= 500",
            name="ck_findings_observation_length",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="ck_findings_attempt_count_nonnegative",
        ),
        Index("ix_findings_audit_rule", "audit_id", "rule_id"),
        Index("ix_findings_status_lease", "processing_status", "lease_expires_at"),
        Index("ix_findings_submission_rule", "submission_id", "rule_id"),
    )

    finding_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    evidence_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        unique=True,
    )
    job_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("analysis_jobs.job_id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
    )
    submission_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("submissions.submission_id", ondelete="SET NULL"),
        nullable=True,
    )
    submission_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    processing_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
    )
    proposed_outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    observation: Mapped[str] = mapped_column(String(500), nullable=False)
    bounding_regions: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    quality_warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    advisory_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_finding_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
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
    completed_at: Mapped[datetime | None] = mapped_column(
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

    evidence: Mapped[Evidence | None] = relationship(
        back_populates="finding",
        foreign_keys="[AnalysisFinding.evidence_id, AnalysisFinding.audit_id, AnalysisFinding.rule_id]",
    )
