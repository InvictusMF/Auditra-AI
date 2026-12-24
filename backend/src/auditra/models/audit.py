"""Relational models for companies, outlets, checklists, audits, and rule assignments."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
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

if TYPE_CHECKING:
    from auditra.models.evidence import Evidence


class Company(Base):
    """Retail or dealership organization owning audited outlets."""

    __tablename__ = "companies"

    company_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    outlets: Mapped[list[Outlet]] = relationship(back_populates="company")
    audits: Mapped[list[Audit]] = relationship(back_populates="company")


class Outlet(Base):
    """Physical dealership or retail store subject to compliance audits."""

    __tablename__ = "outlets"
    __table_args__ = (
        UniqueConstraint("outlet_id", "company_id", name="uq_outlets_outlet_company"),
        UniqueConstraint("code", name="uq_outlets_code"),
        CheckConstraint(
            "status IN ('active', 'archived')",
            name="ck_outlets_status",
        ),
        CheckConstraint(
            "code = upper(code)",
            name="ck_outlets_code_uppercase",
        ),
    )

    outlet_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("companies.company_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    city: Mapped[str] = mapped_column(String(128), nullable=False)
    region: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        server_default="active",
        index=True,
    )
    assigned_dealer_user_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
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

    company: Mapped[Company] = relationship(
        back_populates="outlets",
        overlaps="audits",
    )
    audits: Mapped[list[Audit]] = relationship(
        back_populates="outlet",
        overlaps="audits,company",
    )


class Checklist(Base):
    """Versioned compliance checklist definition."""

    __tablename__ = "checklists"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'published')",
            name="ck_checklists_status",
        ),
        CheckConstraint(
            "source_kind IN ('manual', 'imported', 'cloned')",
            name="ck_checklists_source_kind",
        ),
        CheckConstraint(
            "revision >= 1",
            name="ck_checklists_revision_positive",
        ),
    )

    checklist_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
        server_default="draft",
    )
    source_kind: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="manual",
        server_default="manual",
    )
    source_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_by: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    rules: Mapped[list[ChecklistRule]] = relationship(back_populates="checklist")
    audits: Mapped[list[Audit]] = relationship(back_populates="checklist")


class ChecklistRule(Base):
    """Single compliance rule belonging to a specific checklist version."""

    __tablename__ = "checklist_rules"
    __table_args__ = (
        ForeignKeyConstraint(
            ["checklist_id", "version"],
            ["checklists.checklist_id", "checklists.version"],
            ondelete="RESTRICT",
            name="fk_checklist_rules_checklist_version",
        ),
        ForeignKeyConstraint(
            ["checklist_id", "version", "focus_area_id"],
            ["focus_areas.checklist_id", "focus_areas.checklist_version", "focus_areas.focus_area_id"],
            ondelete="SET NULL",
            use_alter=True,
            name="fk_checklist_rules_focus_area",
        ),
        CheckConstraint(
            "display_order >= 1",
            name="ck_checklist_rules_display_order_positive",
        ),
        CheckConstraint(
            "weight >= 1",
            name="ck_checklist_rules_weight_positive",
        ),
        CheckConstraint(
            "severity IN ('critical', 'major', 'minor')",
            name="ck_checklist_rules_severity",
        ),
        CheckConstraint(
            "verification_mode IN ('visual_only', 'mixed', 'manual_only')",
            name="ck_checklist_rules_verification_mode",
        ),
        CheckConstraint(
            "answer_type_status IN ('confirmed', 'needs_human_confirmation')",
            name="ck_checklist_rules_answer_type_status",
        ),
    )

    checklist_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[str] = mapped_column(String(32), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="store_operations",
        server_default="store_operations",
    )
    criterion: Mapped[str] = mapped_column(Text, nullable=False)
    required_view: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_required: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )
    weight: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    severity: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="major",
        server_default="major",
    )
    na_eligible: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    reference_image_required: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    reference_image_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("reference_images.reference_image_id", ondelete="SET NULL"),
        nullable=True,
    )
    display_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
    )
    focus_area_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_focus_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_question_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stable_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verification_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="visual_only", server_default="visual_only"
    )
    coverage_rule: Mapped[str] = mapped_column(
        String(32), nullable=False, default="all_required_views", server_default="all_required_views"
    )
    subject_linkage: Mapped[str | None] = mapped_column(String(128), nullable=True)
    retake_guidance: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_type_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="confirmed", server_default="confirmed"
    )
    allowed_evidence_types: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: ["image/jpeg", "image/png"],
        server_default=text("""'["image/jpeg", "image/png"]'::jsonb"""),
    )
    reference_approved_by: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("accounts.user_id", ondelete="SET NULL"), nullable=True
    )
    reference_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rule_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)

    checklist: Mapped[Checklist] = relationship(back_populates="rules")


class Audit(Base):
    """Assigned compliance audit for an outlet and versioned checklist."""

    __tablename__ = "audits"
    __table_args__ = (
        ForeignKeyConstraint(
            ["outlet_id", "company_id"],
            ["outlets.outlet_id", "outlets.company_id"],
            ondelete="RESTRICT",
            name="fk_audits_outlet_company",
        ),
        ForeignKeyConstraint(
            ["checklist_id", "checklist_version"],
            ["checklists.checklist_id", "checklists.version"],
            ondelete="RESTRICT",
            name="fk_audits_checklist_version",
        ),
        UniqueConstraint(
            "audit_id",
            "checklist_id",
            "checklist_version",
            name="uq_audits_audit_checklist_version",
        ),
        UniqueConstraint(
            "audit_id",
            "company_id",
            name="uq_audits_audit_company",
        ),
        CheckConstraint(
            "status IN ('assigned', 'in_progress', 'submitted', 'in_review', 'retake_requested', 'resubmitted', 'review_completed', 'correction_open', 'closed', 'superseded')",
            name="ck_audits_status",
        ),
        CheckConstraint(
            "lifecycle_version IN ('v2', 'v3')",
            name="ck_audits_lifecycle_version",
        ),
        CheckConstraint(
            "revision >= 1",
            name="ck_audits_revision_positive",
        ),
        CheckConstraint(
            "deadline_revision >= 1",
            name="ck_audits_deadline_revision_positive",
        ),
    )

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("companies.company_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    outlet_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    checklist_id: Mapped[str] = mapped_column(String(64), nullable=False)
    checklist_version: Mapped[str] = mapped_column(String(32), nullable=False)
    assigned_auditor_user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("accounts.user_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assigned_auditor_display_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="assigned",
        index=True,
    )
    lifecycle_version: Mapped[str] = mapped_column(
        String(8), nullable=False, default="v2", server_default="v2"
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    deadline_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    superseded_by_audit_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("audits.audit_id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    supersedes_audit_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("audits.audit_id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    supersede_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    active_retake_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    unscorable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    company: Mapped[Company] = relationship(
        back_populates="audits",
        overlaps="audits,outlet",
    )
    outlet: Mapped[Outlet] = relationship(
        back_populates="audits",
        overlaps="audits,company",
    )
    checklist: Mapped[Checklist] = relationship(back_populates="audits")
    audit_rules: Mapped[list[AuditRule]] = relationship(
        back_populates="audit",
        cascade="all, delete-orphan",
    )


class AuditRule(Base):
    """Per-audit frozen rule snapshot enforcing checklist membership and latest evidence."""

    __tablename__ = "audit_rules"
    __table_args__ = (
        ForeignKeyConstraint(
            ["audit_id", "checklist_id", "checklist_version"],
            ["audits.audit_id", "audits.checklist_id", "audits.checklist_version"],
            ondelete="CASCADE",
            name="fk_audit_rules_audit_checklist",
        ),
        ForeignKeyConstraint(
            ["checklist_id", "checklist_version", "rule_id"],
            ["checklist_rules.checklist_id", "checklist_rules.version", "checklist_rules.rule_id"],
            ondelete="RESTRICT",
            name="fk_audit_rules_checklist_rule",
        ),
        ForeignKeyConstraint(
            ["latest_evidence_id", "audit_id", "rule_id"],
            ["evidence.evidence_id", "evidence.audit_id", "evidence.rule_id"],
            ondelete="RESTRICT",
            use_alter=True,
            name="fk_audit_rules_latest_evidence",
        ),
        CheckConstraint(
            "last_upload_sequence >= 0",
            name="ck_audit_rules_last_upload_sequence_nonnegative",
        ),
        CheckConstraint(
            "weight_snapshot >= 1",
            name="ck_audit_rules_weight_snapshot_positive",
        ),
        CheckConstraint(
            "severity_snapshot IN ('critical', 'major', 'minor')",
            name="ck_audit_rules_severity_snapshot",
        ),
        CheckConstraint(
            "display_order_snapshot >= 1",
            name="ck_audit_rules_display_order_snapshot_positive",
        ),
        CheckConstraint(
            "verification_mode_snapshot IN ('visual_only', 'mixed', 'manual_only')",
            name="ck_audit_rules_verification_mode_snapshot",
        ),
    )

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    checklist_id: Mapped[str] = mapped_column(String(64), nullable=False)
    checklist_version: Mapped[str] = mapped_column(String(32), nullable=False)
    title_snapshot: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
    )
    category_snapshot: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="store_operations",
        server_default="store_operations",
    )
    criterion_snapshot: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
    )
    required_view_snapshot: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
    )
    evidence_required_snapshot: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )
    weight_snapshot: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    severity_snapshot: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="major",
        server_default="major",
    )
    na_eligible_snapshot: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    reference_image_required_snapshot: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    reference_image_id_snapshot: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("reference_images.reference_image_id", ondelete="SET NULL"),
        nullable=True,
    )
    display_order_snapshot: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    focus_area_title_snapshot: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_question_id_snapshot: Mapped[str | None] = mapped_column(String(64), nullable=True)
    verification_mode_snapshot: Mapped[str] = mapped_column(
        String(24), nullable=False, default="visual_only", server_default="visual_only"
    )
    reference_sha256_snapshot: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rule_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    suppressed_region_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    latest_evidence_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_upload_sequence: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    audit: Mapped[Audit] = relationship(back_populates="audit_rules")
    checklist_rule: Mapped[ChecklistRule] = relationship(overlaps="audit_rules,audit")
    evidence_items: Mapped[list[Evidence]] = relationship(
        back_populates="audit_rule",
        foreign_keys="[Evidence.audit_id, Evidence.rule_id]",
    )
