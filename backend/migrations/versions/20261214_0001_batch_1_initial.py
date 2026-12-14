"""Create Batch 1 audit, evidence, and analysis finding tables.

Revision ID: 20261214_0001
Revises:
Create Date: 2026-12-14 12:52:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "20261214_0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create Batch 1 schema tables, integrity constraints, and indexes."""
    op.create_table(
        "companies",
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("company_id"),
    )

    op.create_table(
        "checklists",
        sa.Column("checklist_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("checklist_id", "version"),
    )

    op.create_table(
        "outlets",
        sa.Column("outlet_id", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("city", sa.String(length=128), nullable=False),
        sa.Column("assigned_dealer_user_id", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.company_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("outlet_id"),
        sa.UniqueConstraint("outlet_id", "company_id", name="uq_outlets_outlet_company"),
    )
    op.create_index("ix_outlets_company_id", "outlets", ["company_id"], unique=False)
    op.create_index(
        "ix_outlets_assigned_dealer_user_id",
        "outlets",
        ["assigned_dealer_user_id"],
        unique=False,
    )

    op.create_table(
        "checklist_rules",
        sa.Column("checklist_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("criterion", sa.Text(), nullable=False),
        sa.Column("required_view", sa.Text(), nullable=False),
        sa.Column("evidence_required", sa.Boolean(), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "display_order >= 1",
            name="ck_checklist_rules_display_order_positive",
        ),
        sa.ForeignKeyConstraint(
            ["checklist_id", "version"],
            ["checklists.checklist_id", "checklists.version"],
            name="fk_checklist_rules_checklist_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("checklist_id", "version", "rule_id"),
    )

    op.create_table(
        "audits",
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("outlet_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_version", sa.String(length=32), nullable=False),
        sa.Column("assigned_auditor_user_id", sa.String(length=64), nullable=False),
        sa.Column(
            "assigned_auditor_display_name",
            sa.String(length=255),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.company_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["outlet_id", "company_id"],
            ["outlets.outlet_id", "outlets.company_id"],
            name="fk_audits_outlet_company",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["checklist_id", "checklist_version"],
            ["checklists.checklist_id", "checklists.version"],
            name="fk_audits_checklist_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("audit_id"),
        sa.UniqueConstraint(
            "audit_id",
            "checklist_id",
            "checklist_version",
            name="uq_audits_audit_checklist_version",
        ),
    )
    op.create_index("ix_audits_company_id", "audits", ["company_id"], unique=False)
    op.create_index("ix_audits_outlet_id", "audits", ["outlet_id"], unique=False)
    op.create_index(
        "ix_audits_assigned_auditor_user_id",
        "audits",
        ["assigned_auditor_user_id"],
        unique=False,
    )

    op.create_table(
        "audit_rules",
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_version", sa.String(length=32), nullable=False),
        sa.Column("latest_evidence_id", sa.String(length=64), nullable=True),
        sa.Column("last_upload_sequence", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "last_upload_sequence >= 0",
            name="ck_audit_rules_last_upload_sequence_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["audit_id", "checklist_id", "checklist_version"],
            ["audits.audit_id", "audits.checklist_id", "audits.checklist_version"],
            name="fk_audit_rules_audit_checklist",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["checklist_id", "checklist_version", "rule_id"],
            [
                "checklist_rules.checklist_id",
                "checklist_rules.version",
                "checklist_rules.rule_id",
            ],
            name="fk_audit_rules_checklist_rule",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("audit_id", "rule_id"),
    )

    op.create_table(
        "evidence",
        sa.Column("evidence_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("uploaded_by", sa.String(length=64), nullable=False),
        sa.Column("media_type", sa.String(length=32), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("sha256_hex", sa.String(length=64), nullable=False),
        sa.Column("upload_sequence", sa.BigInteger(), nullable=False),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("byte_size > 0", name="ck_evidence_byte_size_positive"),
        sa.CheckConstraint(
            "upload_sequence >= 1",
            name="ck_evidence_upload_sequence_positive",
        ),
        sa.CheckConstraint(
            "media_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name="ck_evidence_media_type",
        ),
        sa.ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            name="fk_evidence_audit_rule",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("evidence_id"),
        sa.UniqueConstraint("storage_key"),
        sa.UniqueConstraint(
            "evidence_id",
            "audit_id",
            "rule_id",
            name="uq_evidence_id_audit_rule",
        ),
        sa.UniqueConstraint(
            "audit_id",
            "rule_id",
            "upload_sequence",
            name="uq_evidence_audit_rule_seq",
        ),
    )
    op.create_index("ix_evidence_uploaded_by", "evidence", ["uploaded_by"], unique=False)
    op.create_index(
        "ix_evidence_audit_rule_seq",
        "evidence",
        ["audit_id", "rule_id", "upload_sequence"],
        unique=False,
    )

    op.create_foreign_key(
        "fk_audit_rules_latest_evidence",
        "audit_rules",
        "evidence",
        ["latest_evidence_id", "audit_id", "rule_id"],
        ["evidence_id", "audit_id", "rule_id"],
        ondelete="RESTRICT",
    )

    op.create_table(
        "analysis_findings",
        sa.Column("finding_id", sa.String(length=64), nullable=False),
        sa.Column("evidence_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("processing_status", sa.String(length=32), nullable=False),
        sa.Column("proposed_outcome", sa.String(length=32), nullable=True),
        sa.Column("observation", sa.String(length=500), nullable=False),
        sa.Column("advisory_only", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "processing_status IN ('pending', 'processing', 'completed', 'provider_unavailable', 'failed')",
            name="ck_findings_processing_status",
        ),
        sa.CheckConstraint(
            "proposed_outcome IS NULL OR proposed_outcome IN ('pass', 'fail', 'insufficient_evidence', 'needs_review')",
            name="ck_findings_proposed_outcome_values",
        ),
        sa.CheckConstraint(
            "(processing_status = 'completed' AND proposed_outcome IS NOT NULL) "
            "OR (processing_status <> 'completed' AND proposed_outcome IS NULL)",
            name="ck_findings_status_outcome_invariant",
        ),
        sa.CheckConstraint("advisory_only = true", name="ck_findings_advisory_only"),
        sa.CheckConstraint(
            "length(observation) >= 1 AND length(observation) <= 500",
            name="ck_findings_observation_length",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "audit_id", "rule_id"],
            ["evidence.evidence_id", "evidence.audit_id", "evidence.rule_id"],
            name="fk_findings_evidence_audit_rule",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("finding_id"),
        sa.UniqueConstraint("evidence_id"),
    )
    op.create_index(
        "ix_findings_audit_rule",
        "analysis_findings",
        ["audit_id", "rule_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop Batch 1 schema tables in dependency-safe order."""
    op.drop_index("ix_findings_audit_rule", table_name="analysis_findings")
    op.drop_table("analysis_findings")

    op.drop_constraint(
        "fk_audit_rules_latest_evidence",
        "audit_rules",
        type_="foreignkey",
    )

    op.drop_index("ix_evidence_audit_rule_seq", table_name="evidence")
    op.drop_index("ix_evidence_uploaded_by", table_name="evidence")
    op.drop_table("evidence")

    op.drop_table("audit_rules")

    op.drop_index("ix_audits_assigned_auditor_user_id", table_name="audits")
    op.drop_index("ix_audits_outlet_id", table_name="audits")
    op.drop_index("ix_audits_company_id", table_name="audits")
    op.drop_table("audits")

    op.drop_table("checklist_rules")

    op.drop_index("ix_outlets_assigned_dealer_user_id", table_name="outlets")
    op.drop_index("ix_outlets_company_id", table_name="outlets")
    op.drop_table("outlets")

    op.drop_table("checklists")
    op.drop_table("companies")
