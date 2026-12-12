"""Source health, one row per source (ADR-0005 "Persisted", contract AC-07).

Only creates a new table: no existing table is altered or rebuilt.

Literals on purpose: a migration never imports the enums, which move on.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _check(name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_source_health_{name}"))


def upgrade() -> None:
    op.create_table(
        "source_health",
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False),
        sa.Column("last_started_at", sa.Text(), nullable=True),
        sa.Column("last_finished_at", sa.Text(), nullable=True),
        sa.Column("last_success_at", sa.Text(), nullable=True),
        sa.Column("last_failure_at", sa.Text(), nullable=True),
        sa.Column("last_failure_category", sa.Text(), nullable=True),
        sa.Column("next_allowed_at", sa.Text(), nullable=True),
        sa.Column("disabled_reason", sa.Text(), nullable=True),
        sa.Column("state_changed_at", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("source_id", name=op.f("pk_source_health")),
        _check("state", "state IN ('HEALTHY', 'DEGRADED', 'FAILED', 'DISABLED')"),
        _check("disabled_reason", "disabled_reason IN ('ACCESS_BLOCKED', 'OWNER')"),
        _check("disabled", "(state = 'DISABLED') = (disabled_reason IS NOT NULL)"),
        _check(
            "consecutive_failures",
            "typeof(consecutive_failures) = 'integer' AND consecutive_failures >= 0",
        ),
    )


def downgrade() -> None:
    op.drop_table("source_health")
