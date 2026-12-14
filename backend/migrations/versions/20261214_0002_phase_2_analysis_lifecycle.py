"""Add Phase 2 analysis lifecycle, lease claiming, and traceability columns.

Revision ID: 20261214_0002
Revises: 20261214_0001
Create Date: 2026-12-14 13:52:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "20261214_0002"
down_revision: Union[str, Sequence[str], None] = "20261214_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add claiming, lease recovery, and provider traceability columns to analysis_findings."""
    op.add_column(
        "analysis_findings",
        sa.Column("provider_finding_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "analysis_findings",
        sa.Column(
            "attempt_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "analysis_findings",
        sa.Column("claim_token", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "analysis_findings",
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "analysis_findings",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "analysis_findings",
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_findings_attempt_count_nonnegative",
        "analysis_findings",
        "attempt_count >= 0",
    )
    op.create_index(
        "ix_findings_status_lease",
        "analysis_findings",
        ["processing_status", "lease_expires_at"],
        unique=False,
    )


def downgrade() -> None:
    """Remove Phase 2 analysis lifecycle columns from analysis_findings."""
    op.drop_index("ix_findings_status_lease", table_name="analysis_findings")
    op.drop_constraint(
        "ck_findings_attempt_count_nonnegative",
        "analysis_findings",
        type_="check",
    )
    op.drop_column("analysis_findings", "completed_at")
    op.drop_column("analysis_findings", "lease_expires_at")
    op.drop_column("analysis_findings", "processing_started_at")
    op.drop_column("analysis_findings", "claim_token")
    op.drop_column("analysis_findings", "attempt_count")
    op.drop_column("analysis_findings", "provider_finding_id")
