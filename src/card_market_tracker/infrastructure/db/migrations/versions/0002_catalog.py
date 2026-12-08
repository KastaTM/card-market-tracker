"""Catalog tables and their seed data (ADR-0003).

Creates `game`, `card_set`, `product` and the lookup tables, then loads the lookup
values, the `pokemon` game and its reserved `misc` sets. Schema and seed share one
revision so the downgrade (drop, children first) also works on a populated database.

`cmt-migration`, the `first_seen_source` of the seeded sets, marks seed rows; it
is not a source of `docs/sources/`.

Literals on purpose: a migration never imports the domain enums, which move on.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SINGLE_VARIANTS = ("NORMAL", "HOLO", "REVERSE_HOLO", "FIRST_EDITION", "PROMO_STAMP")
SEALED_PRODUCT_TYPES = (
    "BOOSTER_PACK",
    "BOOSTER_BUNDLE",
    "BOOSTER_BOX",
    "ELITE_TRAINER_BOX",
    "ULTRA_PREMIUM_COLLECTION",
    "COLLECTION_BOX",
    "TIN",
    "BLISTER",
    "SPECIAL_COLLECTION",
    "PROMO",
    "RETAILER_REGIONAL_EXCLUSIVE",
)
SEEDED_AT = "2026-12-08T00:00:00.000000Z"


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
    game = op.create_table(
        "game",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_game")),
        sa.UniqueConstraint("code", name=op.f("uq_game_code")),
        sqlite_autoincrement=True,
    )
    card_set = op.create_table(
        "card_set",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("print_line", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("release_date", sa.Text(), nullable=True),
        sa.Column("first_seen_at", sa.Text(), nullable=False),
        sa.Column("first_seen_source", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_card_set")),
        sa.UniqueConstraint(
            "game_id", "print_line", "code", name=op.f("uq_card_set_game_id_print_line_code")
        ),
        _check("card_set", "print_line", "print_line IN ('INTERNATIONAL', 'JAPAN')"),
        _reference("card_set", "game_id", "game.id"),
        sqlite_autoincrement=True,
    )
    single_variant = op.create_table(
        "single_variant",
        sa.Column("code", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_single_variant")),
    )
    sealed_product_type = op.create_table(
        "sealed_product_type",
        sa.Column("code", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_sealed_product_type")),
    )
    op.create_table(
        "product",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("set_id", sa.Integer(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("release_date", sa.Text(), nullable=True),
        sa.Column("lifecycle", sa.Text(), server_default=sa.text("'UNKNOWN'"), nullable=False),
        sa.Column("first_seen_at", sa.Text(), nullable=False),
        sa.Column("first_seen_source", sa.Text(), nullable=False),
        sa.Column("number", sa.Text(), nullable=True),
        sa.Column("printed_number", sa.Text(), nullable=True),
        sa.Column("variant", sa.Text(), nullable=True),
        sa.Column("rarity", sa.Text(), nullable=True),
        sa.Column("product_type", sa.Text(), nullable=True),
        sa.Column("region", sa.Text(), nullable=True),
        sa.Column("edition", sa.Text(), nullable=True),
        sa.Column("exclusivity", sa.Text(), nullable=True),
        sa.Column("msrp_amount_minor", sa.Integer(), nullable=True),
        sa.Column("msrp_currency", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product")),
        _check("product", "kind", "kind IN ('SINGLE', 'SEALED')"),
        _check("product", "language", "language IN ('en', 'es', 'ja')"),
        _check(
            "product",
            "lifecycle",
            "lifecycle IN ('ANNOUNCED', 'RELEASED', 'DISCONTINUED', 'UNKNOWN')",
        ),
        _check("product", "region", "region IN ('GLOBAL', 'EU', 'NA', 'JP')"),
        _check(
            "product",
            "single_columns",
            "kind <> 'SINGLE' OR ("
            "number IS NOT NULL AND printed_number IS NOT NULL AND variant IS NOT NULL"
            " AND product_type IS NULL AND region IS NULL AND edition IS NULL"
            " AND exclusivity IS NULL AND msrp_amount_minor IS NULL AND msrp_currency IS NULL)",
        ),
        _check(
            "product",
            "sealed_columns",
            "kind <> 'SEALED' OR ("
            "product_type IS NOT NULL AND region IS NOT NULL AND edition IS NOT NULL"
            " AND number IS NULL AND printed_number IS NULL AND variant IS NULL"
            " AND rarity IS NULL)",
        ),
        _check("product", "msrp_pair", "(msrp_amount_minor IS NULL) = (msrp_currency IS NULL)"),
        _check(
            "product",
            "msrp_amount",
            "msrp_amount_minor IS NULL OR "
            "(typeof(msrp_amount_minor) = 'integer' AND msrp_amount_minor >= 0)",
        ),
        _check("product", "msrp_currency", "msrp_currency IS NULL OR length(msrp_currency) = 3"),
        _reference("product", "set_id", "card_set.id"),
        _reference("product", "variant", "single_variant.code"),
        _reference("product", "product_type", "sealed_product_type.code"),
        sqlite_autoincrement=True,
    )
    op.create_index(
        "uq_product_single_key",
        "product",
        ["set_id", "number", "language", "variant"],
        unique=True,
        sqlite_where=sa.text("kind = 'SINGLE'"),
    )
    op.create_index(
        "uq_product_sealed_key",
        "product",
        ["set_id", "product_type", "language", "region", "edition"],
        unique=True,
        sqlite_where=sa.text("kind = 'SEALED'"),
    )

    op.bulk_insert(single_variant, [{"code": code} for code in SINGLE_VARIANTS])
    op.bulk_insert(sealed_product_type, [{"code": code} for code in SEALED_PRODUCT_TYPES])
    op.bulk_insert(game, [{"code": "pokemon", "name": "Pokémon TCG"}])
    for print_line, name in (
        ("INTERNATIONAL", "Miscellaneous"),
        ("JAPAN", "Miscellaneous (Japan)"),
    ):
        op.execute(
            card_set.insert().from_select(
                ["game_id", "print_line", "code", "name", "first_seen_at", "first_seen_source"],
                sa.select(
                    game.c.id,
                    sa.literal(print_line),
                    sa.literal("misc"),
                    sa.literal(name),
                    sa.literal(SEEDED_AT),
                    sa.literal("cmt-migration"),
                ).where(game.c.code == "pokemon"),
            )
        )


def downgrade() -> None:
    for table in ("product", "card_set", "game", "single_variant", "sealed_product_type"):
        op.drop_table(table)
