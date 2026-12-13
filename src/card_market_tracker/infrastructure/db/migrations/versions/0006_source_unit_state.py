"""Per-unit sync state of a source: the TCGdex skip rule (ADR-0005, closes TD-015).

Owner-approved scope change of INC-02-07 (2026-12-13). One row per source and unit
(a TCGdex set), holding the fingerprint seen when the unit was last stored. Only
creates a new table: no existing table is altered or rebuilt.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source_unit_state",
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("unit_key", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("completed_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("source_id", "unit_key", name=op.f("pk_source_unit_state")),
    )


def downgrade() -> None:
    op.drop_table("source_unit_state")
