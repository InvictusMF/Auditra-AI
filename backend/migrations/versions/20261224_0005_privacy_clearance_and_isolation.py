"""Additive Batch 3 completion migration: privacy clearance metadata, tenant admin company_id, and deadline_revision.

Revision ID: 20261224_0005
Revises: 20261220_0004
Create Date: 2026-12-24 14:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20261224_0005"
down_revision: str | None = "20261220_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply additive columns for tenant admin isolation, deadline revision tracking, and privacy clearance provenance."""
    op.add_column("accounts", sa.Column("company_id", sa.String(length=64), nullable=True))
    op.create_index("ix_accounts_company_id", "accounts", ["company_id"], unique=False)
    op.create_foreign_key(
        "fk_accounts_company_id",
        "accounts",
        "companies",
        ["company_id"],
        ["company_id"],
        ondelete="RESTRICT",
    )

    op.add_column(
        "audits",
        sa.Column("deadline_revision", sa.Integer(), server_default="1", nullable=False),
    )
    op.create_check_constraint(
        "ck_audits_deadline_revision_positive",
        "audits",
        "deadline_revision >= 1",
    )

    op.add_column(
        "corrective_tasks",
        sa.Column("deadline_revision", sa.Integer(), server_default="1", nullable=False),
    )
    op.create_check_constraint(
        "ck_tasks_deadline_revision_positive",
        "corrective_tasks",
        "deadline_revision >= 1",
    )

    op.add_column(
        "evidence_derivations",
        sa.Column("cleared_by_user_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "evidence_derivations",
        sa.Column("reviewer_role", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "evidence_derivations",
        sa.Column("clearance_scope", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "evidence_derivations",
        sa.Column("source_sha256_hex", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "evidence_derivations",
        sa.Column("clearance_decision", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "evidence_derivations",
        sa.Column("clearance_note", sa.Text(), nullable=True),
    )
    op.add_column(
        "evidence_derivations",
        sa.Column("evidence_version", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_evidence_derivations_cleared_by",
        "evidence_derivations",
        "accounts",
        ["cleared_by_user_id"],
        ["user_id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_evidence_derivations_decision",
        "evidence_derivations",
        "clearance_decision IS NULL OR clearance_decision IN ('clear_no_mask', 'clear_with_masks', 'withhold_manual', 'system_blocked')",
    )
    op.create_check_constraint(
        "ck_evidence_derivations_scope",
        "evidence_derivations",
        "clearance_scope IS NULL OR clearance_scope IN ('evidence', 'correction_proof', 'reference_image')",
    )


def downgrade() -> None:
    """Revert additive 20261224_0005 columns cleanly."""
    op.drop_constraint("ck_evidence_derivations_scope", "evidence_derivations", type_="check")
    op.drop_constraint("ck_evidence_derivations_decision", "evidence_derivations", type_="check")
    op.drop_constraint("fk_evidence_derivations_cleared_by", "evidence_derivations", type_="foreignkey")
    op.drop_column("evidence_derivations", "evidence_version")
    op.drop_column("evidence_derivations", "clearance_note")
    op.drop_column("evidence_derivations", "clearance_decision")
    op.drop_column("evidence_derivations", "source_sha256_hex")
    op.drop_column("evidence_derivations", "clearance_scope")
    op.drop_column("evidence_derivations", "reviewer_role")
    op.drop_column("evidence_derivations", "cleared_by_user_id")

    op.drop_constraint("ck_tasks_deadline_revision_positive", "corrective_tasks", type_="check")
    op.drop_column("corrective_tasks", "deadline_revision")

    op.drop_constraint("ck_audits_deadline_revision_positive", "audits", type_="check")
    op.drop_column("audits", "deadline_revision")

    op.drop_constraint("fk_accounts_company_id", "accounts", type_="foreignkey")
    op.drop_index("ix_accounts_company_id", table_name="accounts")
    op.drop_column("accounts", "company_id")
