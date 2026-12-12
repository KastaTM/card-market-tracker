"""`updated_at` on `card_set` and `product` (P02 AC-08, ADR-0004 authority updates).

Owner-approved scope change of INC-02-04 (2026-12-12). `ADD COLUMN` / `DROP COLUMN`
only: no table is rebuilt, so the ADR-0002 foreign-keys exception is not needed.
The column is nullable in the database because SQLite cannot add a `NOT NULL`
column without a constant default; existing rows are backfilled with
`first_seen_at`, and the application always writes it.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("card_set", "product")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("updated_at", sa.Text(), nullable=True))
        op.execute(f"UPDATE {table} SET updated_at = first_seen_at")


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "updated_at")
