"""Attempts and closed periods of scheduled jobs (ADR-0010 section 4, INC-03-08).

Only creates a new table: no existing table is altered or rebuilt. It is not a history
table, so the backup row-count check ignores it.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "schedule_state",
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("period_due_at", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_attempt_at", sa.Text(), nullable=False),
        sa.Column("closed_at", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("job_id", name=op.f("pk_schedule_state")),
        sa.CheckConstraint(
            "typeof(attempts) = 'integer' AND attempts >= 0",
            name=op.f("ck_schedule_state_attempts"),
        ),
    )


def downgrade() -> None:
    op.drop_table("schedule_state")
