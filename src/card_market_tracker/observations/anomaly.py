"""The `ANOMALOUS_INPUT` check (ADR-0008 §7, P03 AC-06).

A pure function: it compares a new amount with the recent values of its logical series
and returns a verdict. It never changes the amount, and a flagged value is stored like
any other. Every number below comes from the ADR; changing one means amending it.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta

from card_market_tracker.catalog.money import Money
from card_market_tracker.observations.store import (
    NOT_CHECKED,
    AnomalyReason,
    AnomalyVerdict,
    SeriesMismatchError,
    StoredObservation,
)

LOOKBACK_DAYS = 30
REFERENCE_VALUES = 7  # the reference is the median of this many recent eligible values
MINIMUM_HISTORY = 3  # with fewer, the value is not checked
FACTOR = 4
# Below this distance a move is never flagged, in minor units. A currency without a floor
# is refused: 100 minor units are 1.00 EUR, but 100 JPY.
FLOOR_MINOR = {"EUR": 100}


def check_anomaly(money: Money, day: date, history: Sequence[StoredObservation]) -> AnomalyVerdict:
    """The verdict on `money` for `day`.

    `history` is the logical series, one value per day with the flagged ones included, as
    `ObservationRepository.history` returns it. Only the 30 days before `day` count."""
    floor = FLOOR_MINOR.get(money.currency)
    if floor is None:
        raise ValueError(f"no anomaly floor is defined for {money.currency}")
    first_day = day - timedelta(days=LOOKBACK_DAYS)
    recent = sorted(
        (row for row in history if first_day <= row.day < day), key=lambda r: r.day, reverse=True
    )
    for row in recent:
        if row.money.currency != money.currency:
            raise SeriesMismatchError(
                f"series {row.series_id} is in {row.money.currency}, the new value in "
                f"{money.currency}"
            )

    eligible = _eligible(recent)
    if len(eligible) < MINIMUM_HISTORY:
        return NOT_CHECKED
    reference = _median(eligible[:REFERENCE_VALUES])
    value = money.to_minor_units()
    reason = _reason(value, reference, floor)
    if reason is not None and _is_lasting(value, reason, recent):
        return AnomalyVerdict(reference_minor=reference, lasting_move=True)
    return AnomalyVerdict(reason=reason, reference_minor=reference)


def _eligible(recent: Sequence[StoredObservation]) -> list[int]:
    """The amounts that may form the reference, newest first.

    After a lasting move the reference restarts at the new level: the move, the two
    flagged values that led to it and what followed count; anything older does not."""
    for index, row in enumerate(recent):
        if row.verdict.lasting_move:
            since = [r for r in recent[:index] if r.verdict.reason is None]
            return [r.money.to_minor_units() for r in (*since, *recent[index : index + 3])]
    return [r.money.to_minor_units() for r in recent if r.verdict.reason is None]


def _median(amounts: Sequence[int]) -> int:
    return sorted(amounts)[(len(amounts) - 1) // 2]  # even count: the lower middle value


def _reason(value: int, reference: int, floor: int) -> AnomalyReason | None:
    if value >= FACTOR * reference and value - reference >= floor:
        return AnomalyReason.ABOVE_REFERENCE
    if FACTOR * value <= reference and reference - value >= floor:
        return AnomalyReason.BELOW_REFERENCE
    return None


def _is_lasting(value: int, reason: AnomalyReason, recent: Sequence[StoredObservation]) -> bool:
    """The third value in a row at the new level: the two most recent stored ones were
    flagged for the same reason, and the three are within a factor of 1.5."""
    previous = recent[:2]
    if len(previous) < 2 or any(row.verdict.reason is not reason for row in previous):
        return False
    amounts = [value, *(row.money.to_minor_units() for row in previous)]
    return 2 * max(amounts) <= 3 * min(amounts)
