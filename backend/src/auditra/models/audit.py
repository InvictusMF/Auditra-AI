"""Relational models for companies, outlets, checklists, audits, and rule assignments."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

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
)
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
    )

    outlet_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("companies.company_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    city: Mapped[str] = mapped_column(String(128), nullable=False)
    assigned_dealer_user_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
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

    checklist_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[str] = mapped_column(String(32), primary_key=True)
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
        CheckConstraint(
            "display_order >= 1",
            name="ck_checklist_rules_display_order_positive",
        ),
    )

    checklist_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[str] = mapped_column(String(32), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    criterion: Mapped[str] = mapped_column(Text, nullable=False)
    required_view: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_required: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )
    display_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
    )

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
        nullable=False,
        index=True,
    )
    assigned_auditor_display_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="assigned")
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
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
    """Per-audit rule assignment enforcing checklist membership and latest evidence."""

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
    )

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    checklist_id: Mapped[str] = mapped_column(String(64), nullable=False)
    checklist_version: Mapped[str] = mapped_column(String(32), nullable=False)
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
