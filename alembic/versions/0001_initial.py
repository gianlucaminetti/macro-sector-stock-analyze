"""Schema iniziale compatibile con database pre-Alembic.

Revision ID: 0001_initial
Revises:
"""
from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "analysis_runs" not in existing:
        op.create_table(
            "analysis_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("mode", sa.String(length=16), nullable=False),
            sa.Column("algorithm_version", sa.String(length=32), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("parameters", sa.JSON(), nullable=False),
            sa.Column("providers", sa.JSON(), nullable=False),
            sa.Column("missing_data", sa.JSON(), nullable=False),
            sa.Column("errors", sa.JSON(), nullable=False),
            sa.Column("result", sa.JSON(), nullable=False),
        )
        op.create_index("ix_analysis_runs_created_at", "analysis_runs", ["created_at"])
    if "app_settings" not in existing:
        op.create_table(
            "app_settings",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
    if "provider_cache" not in existing:
        op.create_table(
            "provider_cache",
            sa.Column("cache_key", sa.String(length=255), primary_key=True),
            sa.Column("provider", sa.String(length=64), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("error", sa.Text(), nullable=True),
        )
        op.create_index("ix_provider_cache_provider", "provider_cache", ["provider"])
        op.create_index("ix_provider_cache_expires_at", "provider_cache", ["expires_at"])


def downgrade() -> None:
    op.drop_table("provider_cache")
    op.drop_table("app_settings")
    op.drop_table("analysis_runs")
