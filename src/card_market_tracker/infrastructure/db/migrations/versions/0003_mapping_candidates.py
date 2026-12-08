"""External-ID mapping and candidate review queue (ADR-0003, ADR-0004).

Only creates new tables: no catalog table is altered or rebuilt.

Literals on purpose: a migration never imports the domain enums, which move on.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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


def upgrade() -> None:
    op.create_table(
        "external_id_mapping",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("set_id", sa.Integer(), nullable=True),
        sa.Column("product_id", sa.Integer(), nullable=True),
        sa.Column("match_method", sa.Text(), nullable=False),
        sa.Column("match_confidence", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_id_mapping")),
        sa.UniqueConstraint(
            "source", "external_id", name=op.f("uq_external_id_mapping_source_external_id")
        ),
        _check("external_id_mapping", "entity_type", "entity_type IN ('SET', 'PRODUCT')"),
        _check(
            "external_id_mapping",
            "entity_reference",
            "(entity_type = 'SET' AND set_id IS NOT NULL AND product_id IS NULL) OR "
            "(entity_type = 'PRODUCT' AND product_id IS NOT NULL AND set_id IS NULL)",
        ),
        _check(
            "external_id_mapping",
            "match_method",
            "match_method IN ('CREATED_FROM_SOURCE', 'EXACT_NATURAL_KEY', 'MANUAL')",
        ),
        _check(
            "external_id_mapping",
            "match_confidence",
            "typeof(match_confidence) = 'integer' AND match_confidence BETWEEN 0 AND 1000",
        ),
        _reference("external_id_mapping", "set_id", "card_set.id"),
        _reference("external_id_mapping", "product_id", "product.id"),
        sqlite_autoincrement=True,
    )
    op.create_table(
        "candidate_product",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("record", sa.Text(), nullable=False),
        sa.Column("normalized_key", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("linked_product_id", sa.Integer(), nullable=True),
        sa.Column("first_seen_at", sa.Text(), nullable=False),
        sa.Column("last_seen_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_candidate_product")),
        _check(
            "candidate_product",
            "reason",
            "reason IN ('INCOMPLETE_KEY', 'AMBIGUOUS', 'UNSUPPORTED_VALUE', 'SET_NOT_FOUND', "
            "'KEY_CONFLICT', 'PREVIOUSLY_REJECTED', 'NO_MATCH')",
        ),
        _check("candidate_product", "status", "status IN ('OPEN', 'LINKED', 'REJECTED')"),
        _check(
            "candidate_product",
            "record",
            "CASE WHEN json_valid(record) THEN json_type(record) = 'object' ELSE 0 END",
        ),
        _check(
            "candidate_product",
            "linked",
            "(status = 'LINKED') = (linked_product_id IS NOT NULL)",
        ),
        _reference("candidate_product", "linked_product_id", "product.id"),
        sqlite_autoincrement=True,
    )
    op.create_index(
        "uq_candidate_product_open",
        "candidate_product",
        ["source", "external_id"],
        unique=True,
        sqlite_where=sa.text("status = 'OPEN'"),
    )
    op.create_index(
        "ix_candidate_product_source_external_id",
        "candidate_product",
        ["source", "external_id"],
    )


def downgrade() -> None:
    op.drop_table("candidate_product")
    op.drop_table("external_id_mapping")
