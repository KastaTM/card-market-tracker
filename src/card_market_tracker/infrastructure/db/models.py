"""SQLAlchemy tables of the catalog (ADR-0003).

Alembic autogenerate compares against `Base.metadata`, but it ignores `CHECK`s,
partial-index `WHERE`s and `AUTOINCREMENT`; `test_migrated_schema_sql_matches_models`
covers those by comparing the SQL itself. No external ID lives in these tables.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from card_market_tracker.catalog.enums import (
    Language,
    PrintLine,
    ProductKind,
    ProductLifecycle,
    Region,
)
from card_market_tracker.infrastructure.db.types import IsoDate, UtcDateTime

# Stable constraint names, so migrations can drop and recreate them on SQLite.
NAMING_CONVENTION = {
    # column_0_N: every column of a composite key, so names never collide.
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",  # CHECKs need an explicit name
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _one_of(column: str, values: type[StrEnum]) -> CheckConstraint:
    listed = ", ".join(f"'{value.value}'" for value in values)
    return CheckConstraint(f"{column} IN ({listed})", name=column)


def _reference(target: str) -> ForeignKey:
    return ForeignKey(target, ondelete="RESTRICT")


class GameRow(Base):
    __tablename__ = "game"
    __table_args__ = (UniqueConstraint("code"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)


class CardSetRow(Base):
    __tablename__ = "card_set"
    __table_args__ = (
        UniqueConstraint("game_id", "print_line", "code"),
        _one_of("print_line", PrintLine),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    game_id: Mapped[int] = mapped_column(Integer, _reference("game.id"))
    print_line: Mapped[str] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    release_date: Mapped[date | None] = mapped_column(IsoDate)
    first_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)
    first_seen_source: Mapped[str] = mapped_column(Text)


class SingleVariantRow(Base):
    __tablename__ = "single_variant"

    code: Mapped[str] = mapped_column(Text, primary_key=True)


class SealedProductTypeRow(Base):
    __tablename__ = "sealed_product_type"

    code: Mapped[str] = mapped_column(Text, primary_key=True)


# Per-kind columns: required for their kind, forbidden for the other one.
_SINGLE_COLUMNS = (
    "kind <> 'SINGLE' OR ("
    "number IS NOT NULL AND printed_number IS NOT NULL AND variant IS NOT NULL"
    " AND product_type IS NULL AND region IS NULL AND edition IS NULL"
    " AND exclusivity IS NULL AND msrp_amount_minor IS NULL AND msrp_currency IS NULL)"
)
_SEALED_COLUMNS = (
    "kind <> 'SEALED' OR ("
    "product_type IS NOT NULL AND region IS NOT NULL AND edition IS NOT NULL"
    " AND number IS NULL AND printed_number IS NULL AND variant IS NULL AND rarity IS NULL)"
)


class ProductRow(Base):
    """Singles and sealed products in one table (single-table inheritance)."""

    __tablename__ = "product"
    __table_args__ = (
        _one_of("kind", ProductKind),
        _one_of("language", Language),
        _one_of("lifecycle", ProductLifecycle),
        _one_of("region", Region),
        CheckConstraint(_SINGLE_COLUMNS, name="single_columns"),
        CheckConstraint(_SEALED_COLUMNS, name="sealed_columns"),
        CheckConstraint("(msrp_amount_minor IS NULL) = (msrp_currency IS NULL)", name="msrp_pair"),
        # typeof: an INTEGER column would otherwise accept a REAL such as 59.99.
        CheckConstraint(
            "msrp_amount_minor IS NULL OR "
            "(typeof(msrp_amount_minor) = 'integer' AND msrp_amount_minor >= 0)",
            name="msrp_amount",
        ),
        CheckConstraint("msrp_currency IS NULL OR length(msrp_currency) = 3", name="msrp_currency"),
        # Partial: the other kind's NULLs never take part, so none can bypass a key.
        Index(
            "uq_product_single_key",
            "set_id",
            "number",
            "language",
            "variant",
            unique=True,
            sqlite_where=text("kind = 'SINGLE'"),
        ),
        Index(
            "uq_product_sealed_key",
            "set_id",
            "product_type",
            "language",
            "region",
            "edition",
            unique=True,
            sqlite_where=text("kind = 'SEALED'"),
        ),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    set_id: Mapped[int] = mapped_column(Integer, _reference("card_set.id"))
    language: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    release_date: Mapped[date | None] = mapped_column(IsoDate)
    lifecycle: Mapped[str] = mapped_column(Text, server_default=text("'UNKNOWN'"))
    first_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)
    first_seen_source: Mapped[str] = mapped_column(Text)
    # Single
    number: Mapped[str | None] = mapped_column(Text)
    printed_number: Mapped[str | None] = mapped_column(Text)
    variant: Mapped[str | None] = mapped_column(Text, _reference("single_variant.code"))
    rarity: Mapped[str | None] = mapped_column(Text)
    # Sealed
    product_type: Mapped[str | None] = mapped_column(Text, _reference("sealed_product_type.code"))
    region: Mapped[str | None] = mapped_column(Text)
    edition: Mapped[str | None] = mapped_column(Text)
    exclusivity: Mapped[str | None] = mapped_column(Text)
    msrp_amount_minor: Mapped[int | None] = mapped_column(Integer)
    msrp_currency: Mapped[str | None] = mapped_column(Text)
