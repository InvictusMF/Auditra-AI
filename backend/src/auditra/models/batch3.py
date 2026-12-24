"""SQLAlchemy 2 ORM models for Batch 3 checklist hierarchy, staged uploads, privacy, scoring, corrections, alerts, reports, and idempotency."""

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
from sqlalchemy.orm import Mapped, mapped_column

from auditra.db import Base


class ChecklistGroup(Base):
    """Top-level section group within a versioned compliance checklist."""

    __tablename__ = "checklist_groups"
    __table_args__ = (
        ForeignKeyConstraint(
            ["checklist_id", "checklist_version"],
            ["checklists.checklist_id", "checklists.version"],
            ondelete="CASCADE",
            name="fk_checklist_groups_checklist",
        ),
        UniqueConstraint(
            "checklist_id",
            "checklist_version",
            "group_id",
            name="uq_checklist_groups_key",
        ),
        CheckConstraint("display_order >= 1", name="ck_checklist_groups_order_positive"),
    )

    group_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    checklist_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    checklist_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class FocusArea(Base):
    """Second-level focus area nested inside a checklist group."""

    __tablename__ = "focus_areas"
    __table_args__ = (
        ForeignKeyConstraint(
            ["checklist_id", "checklist_version", "group_id"],
            [
                "checklist_groups.checklist_id",
                "checklist_groups.checklist_version",
                "checklist_groups.group_id",
            ],
            ondelete="CASCADE",
            name="fk_focus_areas_group",
        ),
        UniqueConstraint(
            "checklist_id",
            "checklist_version",
            "focus_area_id",
            name="uq_focus_areas_key",
        ),
        CheckConstraint("display_order >= 1", name="ck_focus_areas_order_positive"),
    )

    focus_area_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    checklist_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    checklist_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    group_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_focus_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RequiredViewSlot(Base):
    """Explicit photographic angle/slot definition attached to a checklist rule."""

    __tablename__ = "required_view_slots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["checklist_id", "checklist_version", "rule_id"],
            ["checklist_rules.checklist_id", "checklist_rules.version", "checklist_rules.rule_id"],
            ondelete="CASCADE",
            name="fk_view_slots_checklist_rule",
        ),
        UniqueConstraint(
            "view_slot_id",
            "checklist_id",
            "checklist_version",
            name="uq_view_slots_id_checklist",
        ),
        CheckConstraint("required_count >= 1", name="ck_view_slots_required_count_positive"),
        CheckConstraint("display_order >= 1", name="ck_view_slots_order_positive"),
    )

    view_slot_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    checklist_id: Mapped[str] = mapped_column(String(64), nullable=False)
    checklist_version: Mapped[str] = mapped_column(String(32), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    slot_label: Mapped[str] = mapped_column(String(255), nullable=False)
    required_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    reuse_group: Mapped[str | None] = mapped_column(String(64), nullable=True)


class UploadBatch(Base):
    """Bounded upload container (max 20 unique photos/batch) under one logical v3 audit submission."""

    __tablename__ = "upload_batches"
    __table_args__ = (
        ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            ondelete="CASCADE",
            name="fk_upload_batches_submission",
        ),
        UniqueConstraint("batch_id", "audit_id", name="uq_upload_batches_id_audit"),
        CheckConstraint("submission_type IN ('initial', 'retake')", name="ck_upload_batches_type"),
        CheckConstraint("status IN ('open', 'sealed', 'expired')", name="ck_upload_batches_status"),
        CheckConstraint("revision >= 1", name="ck_upload_batches_revision_positive"),
        CheckConstraint("max_images = 20", name="ck_upload_batches_max_20"),
    )

    batch_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("audits.audit_id", ondelete="CASCADE"), nullable=False, index=True
    )
    submission_id: Mapped[str] = mapped_column(String(64), nullable=False)
    submission_type: Mapped[str] = mapped_column(String(16), nullable=False, default="initial")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open", server_default="open")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    max_images: Mapped[int] = mapped_column(Integer, nullable=False, default=20, server_default="20")
    created_by: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UploadIntent(Base):
    """Short-lived authenticated private upload grant supporting local multipart and S3 direct PUT."""

    __tablename__ = "upload_intents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["batch_id", "audit_id"],
            ["upload_batches.batch_id", "upload_batches.audit_id"],
            ondelete="CASCADE",
            name="fk_upload_intents_batch",
        ),
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="CASCADE",
            name="fk_upload_intents_audit_rule",
        ),
        ForeignKeyConstraint(
            ["audit_id", "company_id"],
            ["audits.audit_id", "audits.company_id"],
            ondelete="CASCADE",
            name="fk_upload_intents_audit_company",
        ),
        CheckConstraint(
            "upload_mode IN ('direct_put', 'local_multipart')",
            name="ck_upload_intents_mode",
        ),
        CheckConstraint(
            "declared_media_type IN ('image/jpeg', 'image/png')",
            name="ck_upload_intents_media_type",
        ),
        CheckConstraint(
            "declared_byte_size >= 1 AND declared_byte_size <= 10485760",
            name="ck_upload_intents_byte_size",
        ),
        CheckConstraint(
            "status IN ('issued', 'finalized', 'expired', 'failed')",
            name="ck_upload_intents_status",
        ),
        Index("ix_upload_intents_status_expires", "status", "expires_at"),
        Index(
            "ux_upload_intents_supersedes",
            "supersedes_intent_id",
            unique=True,
            postgresql_where=text("supersedes_intent_id IS NOT NULL AND status IN ('issued', 'finalized')"),
        ),
    )

    intent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    view_slot_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("required_view_slots.view_slot_id", ondelete="SET NULL"), nullable=True
    )
    company_id: Mapped[str] = mapped_column(String(64), nullable=False)
    uploaded_by: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    upload_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    declared_media_type: Mapped[str] = mapped_column(String(32), nullable=False)
    declared_byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    declared_sha256_hex: Mapped[str] = mapped_column(String(64), nullable=False)
    staging_storage_key: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="issued", server_default="issued")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    supersedes_intent_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("upload_intents.intent_id", ondelete="SET NULL"), nullable=True
    )
    finalized_evidence_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("evidence.evidence_id", ondelete="SET NULL"), nullable=True, unique=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SubmissionEvidenceLink(Base):
    """Explicit view-slot linkage enabling controlled same-audit compatible photo reuse."""

    __tablename__ = "submission_evidence_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            ondelete="CASCADE",
            name="fk_sub_ev_links_submission",
        ),
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="CASCADE",
            name="fk_sub_ev_links_audit_rule",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "audit_id"],
            ["evidence.evidence_id", "evidence.audit_id"],
            ondelete="RESTRICT",
            name="fk_sub_ev_links_evidence_audit",
        ),
        UniqueConstraint(
            "submission_id",
            "rule_id",
            "view_slot_id",
            "evidence_id",
            name="uq_sub_ev_links_slot",
        ),
    )

    link_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    submission_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    view_slot_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("required_view_slots.view_slot_id", ondelete="CASCADE"), nullable=False
    )
    evidence_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ReuseCandidate(Base):
    """SHA-256 or perceptual dHash reuse signal requiring human auditor disposition."""

    __tablename__ = "reuse_candidates"
    __table_args__ = (
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="CASCADE",
            name="fk_reuse_candidates_audit_rule",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "audit_id"],
            ["evidence.evidence_id", "evidence.audit_id"],
            ondelete="CASCADE",
            name="fk_reuse_candidates_evidence_audit",
        ),
        UniqueConstraint(
            "audit_id",
            "rule_id",
            "evidence_id",
            "matched_evidence_id",
            name="uq_reuse_candidates_pair",
        ),
        CheckConstraint("method IN ('sha256', 'dhash_64')", name="ck_reuse_candidates_method"),
        CheckConstraint("hamming_distance >= 0", name="ck_reuse_candidates_distance_nonnegative"),
        CheckConstraint(
            "disposition IN ('pending_review', 'valid_shared_view', 'valid_coincidental_similarity', 'flag_reused_invalid')",
            name="ck_reuse_candidates_disposition",
        ),
    )

    candidate_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_id: Mapped[str] = mapped_column(String(64), nullable=False)
    matched_evidence_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("evidence.evidence_id", ondelete="CASCADE"), nullable=False
    )
    same_outlet: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    hamming_distance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    disposition: Mapped[str] = mapped_column(
        String(36), nullable=False, default="pending_review", server_default="pending_review"
    )
    reviewed_by: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="SET NULL"), nullable=True
    )
    disposition_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PrivacyConsent(Base):
    """Per-audit external processing opt-in and withdrawal record."""

    __tablename__ = "privacy_consents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["audit_id", "company_id"],
            ["audits.audit_id", "audits.company_id"],
            ondelete="CASCADE",
            name="fk_privacy_consents_audit_company",
        ),
    )

    consent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_id: Mapped[str] = mapped_column(String(64), nullable=False)
    granted_by: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    external_processing_consented: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    retention_policy_acknowledged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    training_export_permitted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EvidenceDerivation(Base):
    """Audit trail for EXIF stripping, minimized derivatives, local masking, and worker fallback."""

    __tablename__ = "evidence_derivations"
    __table_args__ = (
        CheckConstraint(
            "privacy_disposition IN ('cleared', 'blocked_consent_absent', 'blocked_consent_withdrawn', 'blocked_uncertain_masking', 'blocked_insufficient_clearance')",
            name="ck_evidence_derivations_disposition",
        ),
        CheckConstraint(
            "clearance_decision IS NULL OR clearance_decision IN ('clear_no_mask', 'clear_with_masks', 'withhold_manual', 'system_blocked')",
            name="ck_evidence_derivations_decision",
        ),
        CheckConstraint(
            "clearance_scope IS NULL OR clearance_scope IN ('evidence', 'correction_proof', 'reference_image')",
            name="ck_evidence_derivations_scope",
        ),
    )

    derivation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    evidence_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("evidence.evidence_id", ondelete="CASCADE"), nullable=True, index=True
    )
    reference_image_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("reference_images.reference_image_id", ondelete="CASCADE"), nullable=True
    )
    storage_key: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    sha256_hex: Mapped[str | None] = mapped_column(String(64), nullable=True)
    exif_stripped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    normalized_orientation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    masked_regions: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    privacy_disposition: Mapped[str] = mapped_column(String(48), nullable=False)
    manual_fallback_triggered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    fallback_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    consent_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("privacy_consents.consent_id", ondelete="SET NULL"), nullable=True
    )
    cleared_by_user_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="SET NULL"), nullable=True
    )
    reviewer_role: Mapped[str | None] = mapped_column(String(16), nullable=True)
    clearance_scope: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_sha256_hex: Mapped[str | None] = mapped_column(String(64), nullable=True)
    clearance_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    clearance_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TrainingExportExclusion(Base):
    """Explicit training-export withdrawal/exclusion record."""

    __tablename__ = "training_export_exclusions"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ('company', 'outlet', 'audit', 'evidence')",
            name="ck_training_exclusions_scope",
        ),
        UniqueConstraint("scope_type", "scope_id", name="uq_training_exclusions_scope_id"),
    )

    exclusion_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    scope_type: Mapped[str] = mapped_column(String(24), nullable=False)
    scope_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    excluded_by: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AuditBaseline(Base):
    """Immutable baseline score snapshot created once upon v3 audit approval."""

    __tablename__ = "audit_baselines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["audit_id", "company_id"],
            ["audits.audit_id", "audits.company_id"],
            ondelete="RESTRICT",
            name="fk_audit_baselines_audit_company",
        ),
        UniqueConstraint("audit_id", name="uq_audit_baselines_audit_id"),
        CheckConstraint("total_scorable_weight_t >= 1", name="ck_audit_baselines_t_positive"),
        CheckConstraint("passed_weight_p >= 0", name="ck_audit_baselines_p_nonneg"),
        CheckConstraint("failed_weight_f >= 0", name="ck_audit_baselines_f_nonneg"),
        CheckConstraint("exempt_weight >= 0", name="ck_audit_baselines_exempt_nonneg"),
        CheckConstraint("original_score_den >= 1", name="ck_audit_baselines_den_positive"),
        CheckConstraint("unresolved_critical_count >= 0", name="ck_audit_baselines_crit_nonneg"),
    )

    baseline_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("audits.audit_id", ondelete="RESTRICT"), nullable=False
    )
    company_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    outlet_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("outlets.outlet_id", ondelete="RESTRICT"), nullable=False, index=True
    )
    approved_by: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    audit_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    total_scorable_weight_t: Mapped[int] = mapped_column(Integer, nullable=False)
    passed_weight_p: Mapped[int] = mapped_column(Integer, nullable=False)
    failed_weight_f: Mapped[int] = mapped_column(Integer, nullable=False)
    exempt_weight: Mapped[int] = mapped_column(Integer, nullable=False)
    coverage_numerator: Mapped[int] = mapped_column(Integer, nullable=False)
    original_score_num: Mapped[int] = mapped_column(Integer, nullable=False)
    original_score_den: Mapped[int] = mapped_column(Integer, nullable=False)
    original_score_display: Mapped[str] = mapped_column(String(10), nullable=False)
    original_grade: Mapped[str] = mapped_column(String(32), nullable=False)
    unresolved_critical_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class AuditBaselineItem(Base):
    """Per-rule immutable line item recorded within a baseline approval."""

    __tablename__ = "audit_baseline_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="RESTRICT",
            name="fk_baseline_items_audit_rule",
        ),
        UniqueConstraint("baseline_id", "rule_id", name="uq_baseline_items_baseline_rule"),
        CheckConstraint("weight_snapshot >= 1", name="ck_baseline_items_weight_positive"),
        CheckConstraint(
            "final_outcome IN ('pass', 'fail', 'not_applicable')",
            name="ck_baseline_items_outcome",
        ),
    )

    item_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    baseline_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("audit_baselines.baseline_id", ondelete="RESTRICT"), nullable=False, index=True
    )
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    weight_snapshot: Mapped[int] = mapped_column(Integer, nullable=False)
    severity_snapshot: Mapped[str] = mapped_column(String(16), nullable=False)
    rule_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    final_outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    is_repeat_failure: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class CorrectiveTask(Base):
    """Single actionable corrective task per confirmed baseline rule failure."""

    __tablename__ = "corrective_tasks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["audit_id", "company_id"],
            ["audits.audit_id", "audits.company_id"],
            ondelete="RESTRICT",
            name="fk_tasks_audit_company",
        ),
        ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            ondelete="RESTRICT",
            name="fk_tasks_audit_rule",
        ),
        UniqueConstraint("baseline_id", "rule_id", name="uq_tasks_baseline_rule"),
        UniqueConstraint("task_id", "audit_id", name="uq_tasks_id_audit"),
        CheckConstraint("revision >= 1", name="ck_tasks_revision_positive"),
        CheckConstraint("deadline_revision >= 1", name="ck_tasks_deadline_revision_positive"),
        CheckConstraint(
            "status IN ('open', 'in_progress', 'awaiting_verification', 'resolved')",
            name="ck_tasks_status",
        ),
        CheckConstraint("weight_snapshot >= 1", name="ck_tasks_weight_positive"),
        CheckConstraint("severity IN ('critical', 'major', 'minor')", name="ck_tasks_severity"),
        CheckConstraint(
            "(verified_credit_granted = true AND status = 'resolved') OR "
            "(verified_credit_granted = false AND status <> 'resolved')",
            name="ck_tasks_credit_status_invariant",
        ),
        Index("ix_tasks_audit_status", "audit_id", "status"),
        Index("ix_tasks_outlet_status", "outlet_id", "status"),
    )

    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    baseline_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("audit_baselines.baseline_id", ondelete="RESTRICT"), nullable=False
    )
    company_id: Mapped[str] = mapped_column(String(64), nullable=False)
    outlet_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("outlets.outlet_id", ondelete="RESTRICT"), nullable=False
    )
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    owner_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    issued_by: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    deadline_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open", server_default="open")
    weight_snapshot: Mapped[int] = mapped_column(Integer, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    instruction: Mapped[str] = mapped_column(Text, nullable=False)
    proof_requirement: Mapped[str] = mapped_column(Text, nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_credit_granted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    resolved_by: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CorrectionProofAttempt(Base):
    """Immutable dealer proof submission targeting one corrective task."""

    __tablename__ = "correction_proof_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["task_id", "audit_id"],
            ["corrective_tasks.task_id", "corrective_tasks.audit_id"],
            ondelete="RESTRICT",
            name="fk_proof_attempts_task_audit",
        ),
        UniqueConstraint("task_id", "attempt_number", name="uq_proof_attempts_task_num"),
        UniqueConstraint("proof_id", "audit_id", name="uq_proof_attempts_id_audit"),
        CheckConstraint("attempt_number >= 1", name="ck_proof_attempts_num_positive"),
        CheckConstraint(
            "status IN ('pending_verification', 'accepted', 'rejected', 'superseded')",
            name="ck_proof_attempts_status",
        ),
        Index(
            "ux_proof_attempts_pending_per_task",
            "task_id",
            unique=True,
            postgresql_where=text("status = 'pending_verification'"),
        ),
    )

    proof_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    submitted_by: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending_verification", server_default="pending_verification"
    )
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProofVerificationDecision(Base):
    """Single immutable auditor acceptance or rejection per proof attempt."""

    __tablename__ = "proof_verification_decisions"
    __table_args__ = (
        UniqueConstraint("proof_id", name="uq_proof_decisions_proof_id"),
        CheckConstraint("decision IN ('accept', 'reject')", name="ck_proof_decisions_decision"),
    )

    decision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    proof_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("correction_proof_attempts.proof_id", ondelete="RESTRICT"), nullable=False
    )
    task_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("corrective_tasks.task_id", ondelete="RESTRICT"), nullable=False
    )
    auditor_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OutletRuleStreak(Base):
    """Tracks consecutive baseline failures per (outlet_id, rule_fingerprint) for repeat alerts."""

    __tablename__ = "outlet_rule_streaks"
    __table_args__ = (
        CheckConstraint("consecutive_fail_count >= 0", name="ck_outlet_rule_streaks_nonneg"),
    )

    outlet_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("outlets.outlet_id", ondelete="CASCADE"), primary_key=True
    )
    rule_fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    consecutive_fail_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_audit_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("audits.audit_id", ondelete="SET NULL"), nullable=True
    )
    last_baseline_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("audit_baselines.baseline_id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Notification(Base):
    """Durable deduplicated in-app notification record per recipient and event revision."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("recipient_user_id", "dedupe_key", name="uq_notifications_recipient_dedupe"),
        Index("ix_notifications_recipient_created", "recipient_user_id", "read_at", "created_at"),
    )

    notification_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("companies.company_id", ondelete="CASCADE"), nullable=False
    )
    recipient_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="CASCADE"), nullable=False
    )
    audit_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("audits.audit_id", ondelete="CASCADE"), nullable=True
    )
    task_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("corrective_tasks.task_id", ondelete="CASCADE"), nullable=True
    )
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    deep_link: Mapped[str] = mapped_column(String(255), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ReportSnapshot(Base):
    """Deterministically cached private PDF snapshot by snapshot reference and audience."""

    __tablename__ = "report_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["audit_id", "company_id"],
            ["audits.audit_id", "audits.company_id"],
            ondelete="CASCADE",
            name="fk_report_snapshots_audit_company",
        ),
        UniqueConstraint(
            "audit_id",
            "report_type",
            "snapshot_ref",
            "audience",
            "renderer_version",
            name="uq_report_snapshots_cache_key",
        ),
        CheckConstraint("report_type IN ('baseline', 'interim', 'final')", name="ck_report_snapshots_type"),
        CheckConstraint("audience IN ('internal_auditor', 'dealer')", name="ck_report_snapshots_audience"),
        CheckConstraint("status IN ('queued', 'generating', 'ready', 'failed')", name="ck_report_snapshots_status"),
    )

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    audit_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_id: Mapped[str] = mapped_column(String(64), nullable=False)
    report_type: Mapped[str] = mapped_column(String(16), nullable=False)
    snapshot_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    audience: Mapped[str] = mapped_column(String(24), nullable=False)
    renderer_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued", server_default="queued")
    storage_key: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    byte_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sha256_hex: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested_by: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IdempotencyRecord(Base):
    """Tenant-, actor-, endpoint-, and resource-scoped idempotency cache record."""

    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "actor_user_id",
            "endpoint_key",
            "resource_id",
            "idempotency_key",
            name="uq_idempotency_scope",
        ),
        Index("ix_idempotency_expires", "expires_at"),
    )

    record_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("companies.company_id", ondelete="CASCADE"), nullable=False
    )
    actor_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="CASCADE"), nullable=False
    )
    endpoint_key: Mapped[str] = mapped_column(String(128), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
