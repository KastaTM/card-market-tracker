"""SQLAlchemy tables: catalog (ADR-0003), source health (ADR-0005), observations (ADR-0008).

Alembic autogenerate compares against `Base.metadata`, but it ignores `CHECK`s,
partial-index `WHERE`s and `AUTOINCREMENT`; `test_migrated_schema_sql_matches_models`
covers those by comparing the SQL itself. External IDs live only in
`external_id_mapping` and `candidate_product`, never in the catalog tables.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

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
    CandidateReason,
    CandidateStatus,
    EntityType,
    Language,
    MatchMethod,
    PrintLine,
    ProductKind,
    ProductLifecycle,
    Region,
)
from card_market_tracker.infrastructure.db.types import IsoDate, JsonObject, UtcDateTime
from card_market_tracker.infrastructure.sources.health import DisabledReason, HealthState
from card_market_tracker.observations.prices import VatBasis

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
    # Nullable in SQLite only (migration 0005); the application always writes it.
    updated_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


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
    set_id: Mapped[int] = mapped_column(Integer, _reference("card_set.id"), index=True)
    language: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    release_date: Mapped[date | None] = mapped_column(IsoDate)
    lifecycle: Mapped[str] = mapped_column(Text, server_default=text("'UNKNOWN'"))
    first_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)
    first_seen_source: Mapped[str] = mapped_column(Text)
    # Single
    number: Mapped[str | None] = mapped_column(Text)
    printed_number: Mapped[str | None] = mapped_column(Text)
    variant: Mapped[str | None] = mapped_column(Text, _reference("single_variant.code"), index=True)
    rarity: Mapped[str | None] = mapped_column(Text)
    # Sealed
    product_type: Mapped[str | None] = mapped_column(
        Text, _reference("sealed_product_type.code"), index=True
    )
    region: Mapped[str | None] = mapped_column(Text)
    edition: Mapped[str | None] = mapped_column(Text)
    exclusivity: Mapped[str | None] = mapped_column(Text)
    msrp_amount_minor: Mapped[int | None] = mapped_column(Integer)
    msrp_currency: Mapped[str | None] = mapped_column(Text)
    # Last: migration 0005 appends it. Nullable in SQLite only; the application always writes it.
    updated_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


_ENTITY_REFERENCE = (
    "(entity_type = 'SET' AND set_id IS NOT NULL AND product_id IS NULL) OR "
    "(entity_type = 'PRODUCT' AND product_id IS NOT NULL AND set_id IS NULL)"
)


class ExternalIdMappingRow(Base):
    __tablename__ = "external_id_mapping"
    __table_args__ = (
        UniqueConstraint("source", "external_id"),
        _one_of("entity_type", EntityType),
        CheckConstraint(_ENTITY_REFERENCE, name="entity_reference"),
        _one_of("match_method", MatchMethod),
        CheckConstraint(
            "typeof(match_confidence) = 'integer' AND match_confidence BETWEEN 0 AND 1000",
            name="match_confidence",
        ),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    external_id: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column(Text)
    set_id: Mapped[int | None] = mapped_column(Integer, _reference("card_set.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(Integer, _reference("product.id"), index=True)
    match_method: Mapped[str] = mapped_column(Text)
    match_confidence: Mapped[int] = mapped_column(Integer)  # thousandths
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime)


class CandidateProductRow(Base):
    __tablename__ = "candidate_product"
    __table_args__ = (
        _one_of("reason", CandidateReason),
        _one_of("status", CandidateStatus),
        # CASE: `json_type` raises on text that is not JSON.
        CheckConstraint(
            "CASE WHEN json_valid(record) THEN json_type(record) = 'object' ELSE 0 END",
            name="record",
        ),
        CheckConstraint("(status = 'LINKED') = (linked_product_id IS NOT NULL)", name="linked"),
        Index(
            "uq_candidate_product_open",
            "source",
            "external_id",
            unique=True,
            sqlite_where=text("status = 'OPEN'"),
        ),
        # Latest candidate of a record, whatever its status.
        Index("ix_candidate_product_source_external_id", "source", "external_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    external_id: Mapped[str] = mapped_column(Text)
    record: Mapped[dict[str, Any]] = mapped_column(JsonObject)
    normalized_key: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    linked_product_id: Mapped[int | None] = mapped_column(
        Integer, _reference("product.id"), index=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)


class SourceHealthRow(Base):
    """One row per source (ADR-0005 "Persisted"); no row means `HEALTHY`."""

    __tablename__ = "source_health"
    __table_args__ = (
        _one_of("state", HealthState),
        _one_of("disabled_reason", DisabledReason),
        CheckConstraint("(state = 'DISABLED') = (disabled_reason IS NOT NULL)", name="disabled"),
        CheckConstraint(
            "typeof(consecutive_failures) = 'integer' AND consecutive_failures >= 0",
            name="consecutive_failures",
        ),
    )

    source_id: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer)
    last_started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_success_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_failure_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_failure_category: Mapped[str | None] = mapped_column(Text)
    next_allowed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    disabled_reason: Mapped[str | None] = mapped_column(Text)
    state_changed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime)


class SourceUnitStateRow(Base):
    """The fingerprint of a unit when it was last stored (ADR-0005 skip rule, TD-015)."""

    __tablename__ = "source_unit_state"

    source_id: Mapped[str] = mapped_column(Text, primary_key=True)
    unit_key: Mapped[str] = mapped_column(Text, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(Text)
    completed_at: Mapped[datetime] = mapped_column(UtcDateTime)


class ScheduleStateRow(Base):
    """Attempts of a scheduled job in its current period (ADR-0010 section 4).

    `job_id` is a source ID or `maintenance.<job>`. The attempt limit is not in the CHECK,
    so changing it needs no rebuild."""

    __tablename__ = "schedule_state"
    __table_args__ = (
        CheckConstraint("typeof(attempts) = 'integer' AND attempts >= 0", name="attempts"),
    )

    job_id: Mapped[str] = mapped_column(Text, primary_key=True)
    period_due_at: Mapped[datetime] = mapped_column(UtcDateTime)
    attempts: Mapped[int] = mapped_column(Integer)
    last_attempt_at: Mapped[datetime] = mapped_column(UtcDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class PriceTypeRow(Base):
    __tablename__ = "price_type"

    code: Mapped[str] = mapped_column(Text, primary_key=True)


class AnomalyReasonRow(Base):
    __tablename__ = "anomaly_reason"

    code: Mapped[str] = mapped_column(Text, primary_key=True)


class MarketSeriesRow(Base):
    """What is priced over time: one owner and key (ADR-0008 §1). Never updated."""

    __tablename__ = "market_series"
    __table_args__ = (
        # Plain, not partial: the owner CHECK leaves one of the two columns NULL, and SQLite
        # never matches NULLs in a unique index.
        UniqueConstraint("product_id", "source", "price_type", "window_days"),
        UniqueConstraint("candidate_id", "source", "price_type", "window_days"),
        CheckConstraint(
            "typeof(window_days) = 'integer' AND window_days BETWEEN 0 AND 365", name="window_days"
        ),
        CheckConstraint("currency GLOB '[A-Z][A-Z][A-Z]'", name="currency"),
        _one_of("vat", VatBasis),
        CheckConstraint("language_agnostic IN (0, 1)", name="language_agnostic"),
        CheckConstraint("(product_id IS NULL) <> (candidate_id IS NULL)", name="owner"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    price_type: Mapped[str] = mapped_column(Text, _reference("price_type.code"))
    window_days: Mapped[int] = mapped_column(Integer)  # 0: the source states no window
    currency: Mapped[str] = mapped_column(Text)
    vat: Mapped[str] = mapped_column(Text)
    language_agnostic: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int | None] = mapped_column(Integer, _reference("product.id"))
    candidate_id: Mapped[int | None] = mapped_column(Integer, _reference("candidate_product.id"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)


class MarketSnapshotRow(Base):
    """One value of one series on one UTC day (ADR-0008 §1). Append-only.

    `WITHOUT ROWID`: rows are clustered by series and day, and the key is the only index."""

    __tablename__ = "market_snapshot"
    __table_args__ = (
        CheckConstraint("day = substr(observed_at, 1, 10)", name="day"),
        CheckConstraint(
            "typeof(amount_minor) = 'integer' AND amount_minor > 0", name="amount_minor"
        ),
        CheckConstraint(
            "check_reference_minor IS NULL OR "
            "(typeof(check_reference_minor) = 'integer' AND check_reference_minor > 0)",
            name="check_reference_minor",
        ),
        CheckConstraint("lasting_move IN (0, 1)", name="lasting_move"),
        # A flagged value or a lasting move always has its reference; NULL means not checked.
        CheckConstraint(
            "NOT (lasting_move = 1 AND anomaly_reason IS NOT NULL) AND "
            "(check_reference_minor IS NOT NULL OR "
            "(anomaly_reason IS NULL AND lasting_move = 0))",
            name="verdict",
        ),
        {"sqlite_with_rowid": False},
    )

    series_id: Mapped[int] = mapped_column(
        Integer, _reference("market_series.id"), primary_key=True
    )
    day: Mapped[date] = mapped_column(IsoDate, primary_key=True)
    amount_minor: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(UtcDateTime)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime)
    anomaly_reason: Mapped[str | None] = mapped_column(Text, _reference("anomaly_reason.code"))
    check_reference_minor: Mapped[int | None] = mapped_column(Integer)
    lasting_move: Mapped[int] = mapped_column(Integer, server_default=text("0"))
