"""Observation store: market series and daily snapshots (ADR-0008, P03 AC-04).

Creates four tables and the six foreign-key indexes of TD-008. No existing table is
altered or rebuilt, so the ADR-0002 foreign-keys exception is not needed.

Literals on purpose: a migration never imports the domain enums, which move on.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOOKUPS = {
    "price_type": (
        "RETAIL_LISTING",
        "MARKETPLACE_LOWEST",
        "MARKETPLACE_TREND",
        "MARKETPLACE_AVG_SOLD",
        "MSRP",
    ),
    "anomaly_reason": ("ABOVE_REFERENCE", "BELOW_REFERENCE"),
}
TD008_INDEXES = (
    ("product", "set_id"),
    ("product", "variant"),
    ("product", "product_type"),
    ("external_id_mapping", "set_id"),
    ("external_id_mapping", "product_id"),
    ("candidate_product", "linked_product_id"),
)


def _check(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _reference(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    referred_table = target.split(".")[0]
    return sa.ForeignKeyConstraint(
        [column],
        [target],
        name=op.f(f"fk_{table}_{column}_{referred_table}"),
        ondelete="RESTRICT",
    )


def _unique_per_owner(owner: str) -> sa.UniqueConstraint:
    columns = (owner, "source", "price_type", "window_days")
    return sa.UniqueConstraint(*columns, name=op.f("uq_market_series_" + "_".join(columns)))


def upgrade() -> None:
    for name, codes in LOOKUPS.items():
        table = op.create_table(
            name,
            sa.Column("code", sa.Text(), nullable=False),
            sa.PrimaryKeyConstraint("code", name=op.f(f"pk_{name}")),
        )
        op.bulk_insert(table, [{"code": code} for code in codes])

    op.create_table(
        "market_series",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("price_type", sa.Text(), nullable=False),
        sa.Column("window_days", sa.Integer(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("vat", sa.Text(), nullable=False),
        sa.Column("language_agnostic", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=True),
        sa.Column("candidate_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_market_series")),
        _unique_per_owner("product_id"),
        _unique_per_owner("candidate_id"),
        _check(
            "market_series",
            "window_days",
            "typeof(window_days) = 'integer' AND window_days BETWEEN 0 AND 365",
        ),
        _check("market_series", "currency", "currency GLOB '[A-Z][A-Z][A-Z]'"),
        _check("market_series", "vat", "vat IN ('INCLUDED', 'EXCLUDED', 'UNKNOWN')"),
        _check("market_series", "language_agnostic", "language_agnostic IN (0, 1)"),
        _check("market_series", "owner", "(product_id IS NULL) <> (candidate_id IS NULL)"),
        _reference("market_series", "price_type", "price_type.code"),
        _reference("market_series", "product_id", "product.id"),
        _reference("market_series", "candidate_id", "candidate_product.id"),
        sqlite_autoincrement=True,
    )
    op.create_table(
        "market_snapshot",
        sa.Column("series_id", sa.Integer(), nullable=False),
        sa.Column("day", sa.Text(), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("observed_at", sa.Text(), nullable=False),
        sa.Column("fetched_at", sa.Text(), nullable=False),
        sa.Column("anomaly_reason", sa.Text(), nullable=True),
        sa.Column("check_reference_minor", sa.Integer(), nullable=True),
        sa.Column("lasting_move", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.PrimaryKeyConstraint("series_id", "day", name=op.f("pk_market_snapshot")),
        _check("market_snapshot", "day", "day = substr(observed_at, 1, 10)"),
        _check(
            "market_snapshot",
            "amount_minor",
            "typeof(amount_minor) = 'integer' AND amount_minor > 0",
        ),
        _check(
            "market_snapshot",
            "check_reference_minor",
            "check_reference_minor IS NULL OR "
            "(typeof(check_reference_minor) = 'integer' AND check_reference_minor > 0)",
        ),
        _check("market_snapshot", "lasting_move", "lasting_move IN (0, 1)"),
        _check(
            "market_snapshot",
            "verdict",
            "NOT (lasting_move = 1 AND anomaly_reason IS NOT NULL) AND "
            "(check_reference_minor IS NOT NULL OR "
            "(anomaly_reason IS NULL AND lasting_move = 0))",
        ),
        _reference("market_snapshot", "series_id", "market_series.id"),
        _reference("market_snapshot", "anomaly_reason", "anomaly_reason.code"),
        sqlite_with_rowid=False,
    )
    for table_name, column in TD008_INDEXES:
        op.create_index(op.f(f"ix_{table_name}_{column}"), table_name, [column])


def downgrade() -> None:
    for table_name, column in reversed(TD008_INDEXES):
        op.drop_index(op.f(f"ix_{table_name}_{column}"), table_name=table_name)
    op.drop_table("market_snapshot")
    op.drop_table("market_series")
    for name in LOOKUPS:
        op.drop_table(name)
