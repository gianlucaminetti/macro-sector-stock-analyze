"""Snapshot immutabili point-in-time.

Revision ID: 0002_analysis_snapshots
Revises: 0001_initial
"""
from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_analysis_snapshots"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "analysis_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("analysis_run_id", sa.Integer(), sa.ForeignKey("analysis_runs.id"), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("as_of", sa.String(length=40), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("algorithm_version", sa.String(length=32), nullable=False),
        sa.Column("universe", sa.JSON(), nullable=False),
        sa.Column("sector_scores", sa.JSON(), nullable=False),
        sa.Column("stock_scores", sa.JSON(), nullable=False),
        sa.Column("price_observations", sa.JSON(), nullable=False),
        sa.Column("benchmarks", sa.JSON(), nullable=False),
    )
    op.create_index("ix_analysis_snapshots_analysis_run_id", "analysis_snapshots", ["analysis_run_id"], unique=True)
    op.create_index("ix_analysis_snapshots_created_at", "analysis_snapshots", ["created_at"])
    op.execute(
        "CREATE TRIGGER analysis_snapshots_no_update BEFORE UPDATE ON analysis_snapshots "
        "BEGIN SELECT RAISE(ABORT, 'analysis snapshots are immutable'); END"
    )
    op.execute(
        "CREATE TRIGGER analysis_snapshots_no_delete BEFORE DELETE ON analysis_snapshots "
        "BEGIN SELECT RAISE(ABORT, 'analysis snapshots are immutable'); END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS analysis_snapshots_no_delete")
    op.execute("DROP TRIGGER IF EXISTS analysis_snapshots_no_update")
    op.drop_table("analysis_snapshots")
