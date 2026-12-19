"""SQLAlchemy implementation of the observation store (ADR-0008).

The only code that knows how a logical series maps to stored rows: the writer's same-day
comparison, the anomaly reference and every read go through `_stored_series` and
`_values`, so the rule of ADR-0008 §5 exists once. The session and its transaction
belong to the caller. Series and snapshots are only ever inserted.

Clients that only read use `read_history`, which takes no lock (P03 AC-07).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, Engine, and_, case, literal, or_, select, union_all
from sqlalchemy.orm import Session, aliased

from card_market_tracker.catalog.enums import CandidateStatus, ProductKind
from card_market_tracker.catalog.money import Money
from card_market_tracker.infrastructure.db.models import (
    CandidateProductRow,
    MarketSeriesRow,
    MarketSnapshotRow,
    ProductRow,
)
from card_market_tracker.observations.history import (
    HistoryFilter,
    LatestValue,
    PriceHistory,
    ProductSeries,
)
from card_market_tracker.observations.market import MarketObservation
from card_market_tracker.observations.prices import PriceType, VatBasis
from card_market_tracker.observations.store import (
    Anchors,
    AnomalyReason,
    AnomalyVerdict,
    NotASingleError,
    ObservationRepository,
    SeriesKey,
    SeriesMismatchError,
    SeriesOwner,
    StoredObservation,
    StoreOutcome,
    UnknownProductError,
)

log = logging.getLogger(__name__)
NO_WINDOW = 0  # stored for `window_days=None`; the domain refuses 0, so it maps back exactly


def _window(key: SeriesKey) -> int:
    return NO_WINDOW if key.window_days is None else key.window_days


@dataclass(frozen=True)
class _Series:
    """One stored series of a logical one. Lower `(rank, id)` wins a shared day."""

    rank: int
    id: int
    key: SeriesKey
    owner: SeriesOwner
    currency: str
    vat: VatBasis
    language_agnostic: bool


class SqlObservationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def anchors(
        self,
        products: Sequence[int],
        keys: Iterable[SeriesKey],
        *,
        record: str | None = None,
    ) -> Anchors:
        if not products:
            raise ValueError("an anchor needs at least one product")
        first = products[0]
        group = self._language_group(first)
        mismatched = tuple(product for product in products if product not in group)
        if mismatched:
            log.warning(
                "observation.sibling_mismatch",
                extra={
                    "record": record,
                    "product_id": first,
                    "mismatched_product_ids": list(mismatched),
                },
            )
        by_key = {key: self._agnostic_owner(group, key) or first for key in keys}
        return Anchors(by_key, mismatched)

    def history(
        self, owner: SeriesOwner, key: SeriesKey, first_day: date, last_day: date
    ) -> list[StoredObservation]:
        return self._values(self._stored_series(owner, key), first_day, last_day)

    def prices(self, product_id: int, wanted: HistoryFilter, now: datetime) -> list[ProductSeries]:
        logical: dict[SeriesKey, list[_Series]] = defaultdict(list)
        for series in self._stored_series(SeriesOwner(product_id=product_id)):
            logical[series.key].append(series)
        found = []
        for key in sorted(logical, key=lambda k: (k.source, k.price_type, _window(k))):
            if wanted.source not in (None, key.source):
                continue
            if wanted.price_type not in (None, key.price_type):
                continue
            if wanted.windows is not None and key.window_days not in wanted.windows:
                continue
            # The whole series, one row a day, because the latest value ignores the range. The
            # day's row is chosen first, so a flagged one leaves its day empty (ADR-0008 §5).
            values = [
                value
                for value in self._values(logical[key], date.min, date.max)
                if wanted.include_anomalies or value.verdict.reason is None
            ]
            latest = LatestValue(values[-1], now - values[-1].observed_at) if values else None
            first, last = wanted.first_day or date.min, wanted.last_day or date.max
            inside = tuple(value for value in values if first <= value.day <= last)
            found.append(ProductSeries(key, inside, latest))
        return found

    def append(self, observation: MarketObservation, verdict: AnomalyVerdict) -> StoreOutcome:
        owner = SeriesOwner(
            product_id=observation.product_id, candidate_id=observation.candidate_id
        )
        key = SeriesKey(observation.source, observation.price_type, observation.window_days)
        money = Money(observation.amount, observation.currency)
        self._require_writable(owner, key, observation.language_agnostic)
        series = self._stored_series(owner, key)
        own = next((s for s in series if s.owner == owner), None)
        self._require_same_terms(observation, series, own)

        day = observation.observed_at.date()
        stored = self._values(series, day, day)
        if stored:
            if stored[0].money == money:
                return StoreOutcome.UNCHANGED
            log.warning(
                "observation.same_day_conflict",
                extra={
                    "source": key.source,
                    "series_id": stored[0].series_id,
                    "day": day.isoformat(),
                    "stored_minor": stored[0].money.to_minor_units(),
                    "refused_minor": money.to_minor_units(),
                },
            )
            return StoreOutcome.CONFLICTING

        self._session.add(
            MarketSnapshotRow(
                series_id=self._add_series(observation) if own is None else own.id,
                day=day,
                amount_minor=money.to_minor_units(),
                observed_at=observation.observed_at,
                fetched_at=observation.fetched_at,
                anomaly_reason=None if verdict.reason is None else verdict.reason.value,
                check_reference_minor=verdict.reference_minor,
                lasting_move=int(verdict.lasting_move),
            )
        )
        self._session.flush()
        return StoreOutcome.STORED

    # -- logical series (ADR-0008 §4, §5) ----------------------------------------------

    def _siblings(self, product_id: int) -> tuple[ProductKind, tuple[int, ...]]:
        """The product and, for a single, the same card in every language."""
        single, sibling = ProductKind.SINGLE.value, aliased(ProductRow)
        rows = self._session.execute(
            select(ProductRow.kind, sibling.id)
            .outerjoin(
                sibling,
                and_(
                    ProductRow.kind == single,
                    sibling.kind == single,
                    sibling.set_id == ProductRow.set_id,
                    sibling.number == ProductRow.number,
                    sibling.variant == ProductRow.variant,
                ),
            )
            .where(ProductRow.id == product_id)
        ).all()
        if not rows:
            raise UnknownProductError(f"unknown product id: {product_id}")
        kind = ProductKind(rows[0][0])
        if kind is not ProductKind.SINGLE:
            return kind, (product_id,)
        return kind, tuple(sibling_id for _, sibling_id in rows)

    def _candidate(self, candidate_id: int) -> CandidateProductRow:
        candidate = self._session.get(CandidateProductRow, candidate_id)
        if candidate is None:
            raise ValueError(f"unknown candidate id: {candidate_id}")
        return candidate

    def _language_group(self, product_id: int) -> tuple[int, ...]:
        kind, group = self._siblings(product_id)
        if kind is not ProductKind.SINGLE:
            raise NotASingleError(
                f"product {product_id}: no ADR defines language-agnostic prices for {kind}"
            )
        return group

    def _agnostic_owner(self, group: Sequence[int], key: SeriesKey) -> int | None:
        return self._session.scalars(
            select(MarketSeriesRow.product_id)
            .where(
                MarketSeriesRow.product_id.in_(group),
                MarketSeriesRow.source == key.source,
                MarketSeriesRow.price_type == key.price_type.value,
                MarketSeriesRow.window_days == _window(key),
                MarketSeriesRow.language_agnostic == 1,
            )
            .order_by(MarketSeriesRow.id)
            .limit(1)
        ).one_or_none()

    def _stored_series(self, owner: SeriesOwner, key: SeriesKey | None = None) -> list[_Series]:
        """The stored series of one logical series or, without `key`, of all the owner has."""
        columns = (
            MarketSeriesRow.id,
            MarketSeriesRow.source,
            MarketSeriesRow.price_type,
            MarketSeriesRow.window_days,
            MarketSeriesRow.product_id,
            MarketSeriesRow.candidate_id,
            MarketSeriesRow.currency,
            MarketSeriesRow.vat,
            MarketSeriesRow.language_agnostic,
        )
        of_key: tuple[ColumnElement[bool], ...] = ()
        if key is not None:
            of_key = (
                MarketSeriesRow.source == key.source,
                MarketSeriesRow.price_type == key.price_type.value,
                MarketSeriesRow.window_days == _window(key),
            )
        agnostic = MarketSeriesRow.language_agnostic == 1
        if owner.candidate_id is not None:
            self._candidate(owner.candidate_id)
            by_candidate = select(literal(1).label("rank"), *columns)
            statement = union_all(
                by_candidate.where(MarketSeriesRow.candidate_id == owner.candidate_id, *of_key)
            )
        else:
            assert owner.product_id is not None  # SeriesOwner has exactly one
            _, group = self._siblings(owner.product_id)
            own = MarketSeriesRow.product_id == owner.product_id
            linked = CandidateProductRow.linked_product_id
            statement = union_all(
                select(case((own, 1), else_=2).label("rank"), *columns).where(
                    MarketSeriesRow.product_id.in_(group), *of_key, or_(own, agnostic)
                ),
                select(case((linked == owner.product_id, 3), else_=4).label("rank"), *columns)
                .join(CandidateProductRow, MarketSeriesRow.candidate_id == CandidateProductRow.id)
                .where(
                    CandidateProductRow.status == CandidateStatus.LINKED.value,
                    linked.in_(group),
                    *of_key,
                    or_(linked == owner.product_id, agnostic),
                ),
            )
        return [
            _Series(
                rank=row.rank,
                id=row.id,
                key=SeriesKey(row.source, PriceType(row.price_type), row.window_days or None),
                owner=SeriesOwner(product_id=row.product_id, candidate_id=row.candidate_id),
                currency=row.currency,
                vat=VatBasis(row.vat),
                language_agnostic=bool(row.language_agnostic),
            )
            for row in self._session.execute(statement)
        ]

    def _values(
        self, series: Sequence[_Series], first_day: date, last_day: date
    ) -> list[StoredObservation]:
        """One value per day, oldest first."""
        if not series:
            return []
        by_id = {s.id: s for s in series}
        rows = self._session.scalars(
            select(MarketSnapshotRow).where(
                MarketSnapshotRow.series_id.in_(by_id),
                MarketSnapshotRow.day.between(first_day, last_day),
            )
        )
        chosen: dict[date, MarketSnapshotRow] = {}
        for row in sorted(rows, key=lambda r: (r.day, by_id[r.series_id].rank, r.series_id)):
            chosen.setdefault(row.day, row)
        return [_to_stored(row, by_id[row.series_id]) for row in chosen.values()]

    # -- writing -----------------------------------------------------------------------

    def _require_writable(
        self, owner: SeriesOwner, key: SeriesKey, language_agnostic: bool
    ) -> None:
        if owner.candidate_id is not None:
            candidate = self._candidate(owner.candidate_id)
            if candidate.status != CandidateStatus.OPEN:
                raise ValueError(
                    f"candidate {candidate.id} is {candidate.status}: only an OPEN one gets prices"
                )
        elif language_agnostic and owner.product_id is not None:
            anchor = self._agnostic_owner(self._language_group(owner.product_id), key)
            if anchor not in (None, owner.product_id):
                raise ValueError(
                    f"product {owner.product_id} is not the anchor: {anchor} owns the series"
                )

    @staticmethod
    def _require_same_terms(
        observation: MarketObservation, series: Sequence[_Series], own: _Series | None
    ) -> None:
        """One currency and VAT basis per logical series: the anomaly check compares bare minor
        units across it. One language scope per stored series."""
        for stored in series:
            if (stored.currency, stored.vat) != (observation.currency, observation.vat):
                raise SeriesMismatchError(
                    f"series {stored.id} is in {stored.currency} (VAT {stored.vat}), "
                    f"the observation in {observation.currency} (VAT {observation.vat})"
                )
        if own is not None and own.language_agnostic != observation.language_agnostic:
            raise SeriesMismatchError(
                f"series {own.id} has language_agnostic={own.language_agnostic}, "
                f"the observation {observation.language_agnostic}"
            )

    def _add_series(self, observation: MarketObservation) -> int:
        key = SeriesKey(observation.source, observation.price_type, observation.window_days)
        row = MarketSeriesRow(
            source=key.source,
            price_type=key.price_type.value,
            window_days=_window(key),
            currency=observation.currency,
            vat=observation.vat.value,
            language_agnostic=int(observation.language_agnostic),
            product_id=observation.product_id,
            candidate_id=observation.candidate_id,
            created_at=observation.fetched_at,
        )
        self._session.add(row)
        self._session.flush()
        return row.id


def _to_stored(row: MarketSnapshotRow, series: _Series) -> StoredObservation:
    reason = None if row.anomaly_reason is None else AnomalyReason(row.anomaly_reason)
    return StoredObservation(
        series_id=row.series_id,
        owner=series.owner,
        key=series.key,
        language_agnostic=series.language_agnostic,
        money=Money.from_minor_units(row.amount_minor, series.currency),
        vat=series.vat,
        observed_at=row.observed_at,
        fetched_at=row.fetched_at,
        verdict=AnomalyVerdict(
            reason=reason,
            reference_minor=row.check_reference_minor,
            lasting_move=bool(row.lasting_move),
        ),
    )


@contextmanager
def read_history(engine: Engine) -> Iterator[PriceHistory]:
    """The price history on one read transaction, so every answer sees the same data.

    A plain `BEGIN` in WAL mode: it waits for no writer and blocks none (ADR-0002), so it
    works while `cmt run` holds the writer lock. Keep the block short: a long read
    transaction stops checkpoints."""
    with Session(engine) as session, session.begin():
        yield SqlObservationRepository(session)


if TYPE_CHECKING:

    def _implements_protocol(session: Session) -> ObservationRepository:
        return SqlObservationRepository(session)
