"""P03 AC-06: the `ANOMALOUS_INPUT` check (ADR-0008 §7), written from the ADR.

Amounts are minor units (cents) unless a test replays a worked example, which keeps the
ADR's EUR amounts. `replay` feeds each day's verdict back into the history, as the store
does; `row` builds a stored row by hand when a test needs one condition alone.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest

from card_market_tracker.catalog.money import Money
from card_market_tracker.observations.anomaly import LOOKBACK_DAYS, check_anomaly
from card_market_tracker.observations.prices import PriceType, VatBasis
from card_market_tracker.observations.store import (
    NOT_CHECKED,
    AnomalyReason,
    AnomalyVerdict,
    SeriesKey,
    SeriesMismatchError,
    SeriesOwner,
    StoredObservation,
)

KEY = SeriesKey("tcgdex-market", PriceType.MARKETPLACE_TREND, None)
D = date(2026, 11, 30)  # the day being checked, when the rows are built by hand
START = date(2026, 9, 1)  # the first day of a replayed series
ABOVE, BELOW = AnomalyReason.ABOVE_REFERENCE, AnomalyReason.BELOW_REFERENCE
NORMAL = NOT_CHECKED  # an unflagged row: its own reference plays no part in the rule
FLAGGED_ABOVE = AnomalyVerdict(reason=ABOVE, reference_minor=1)
FLAGGED_BELOW = AnomalyVerdict(reason=BELOW, reference_minor=1)
MOVE = AnomalyVerdict(reference_minor=1, lasting_move=True)


def cents(minor: int, currency: str = "EUR") -> Money:
    return Money.from_minor_units(minor, currency)


def row(day: date, money: Money, verdict: AnomalyVerdict = NORMAL) -> StoredObservation:
    observed_at = datetime.combine(day, time(12, 30), UTC)
    return StoredObservation(
        series_id=1,
        owner=SeriesOwner(product_id=1),
        key=KEY,
        language_agnostic=True,
        money=money,
        vat=VatBasis.UNKNOWN,
        observed_at=observed_at,
        fetched_at=observed_at + timedelta(minutes=45),
        verdict=verdict,
    )


def daily(*rows: int | tuple[int, AnomalyVerdict]) -> list[StoredObservation]:
    """One row per day, the last one on the day before D. A bare amount is unflagged."""
    pairs = [(r, NORMAL) if isinstance(r, int) else r for r in rows]
    first = D - timedelta(days=len(pairs))
    return [row(first + timedelta(days=i), cents(a), v) for i, (a, v) in enumerate(pairs)]


def check(minor: int, history: Sequence[StoredObservation]) -> AnomalyVerdict:
    return check_anomaly(cents(minor), D, history)


def plain(reference: int | None) -> AnomalyVerdict:
    """Not flagged; None = not checked."""
    return AnomalyVerdict(reference_minor=reference)


def above(reference: int) -> AnomalyVerdict:
    return AnomalyVerdict(reason=ABOVE, reference_minor=reference)


def below(reference: int) -> AnomalyVerdict:
    return AnomalyVerdict(reason=BELOW, reference_minor=reference)


def lasting(reference: int) -> AnomalyVerdict:
    return AnomalyVerdict(reference_minor=reference, lasting_move=True)


def replay(
    *amounts: str | None, history: Sequence[StoredObservation] = ()
) -> list[StoredObservation]:
    """Check and store one price a day, each with its own verdict; None is a day without a
    price. Continues the day after `history`, and returns it with the new rows."""
    rows = list(history)
    day = rows[-1].day + timedelta(days=1) if rows else START
    for amount in amounts:
        if amount is not None:
            money = Money(Decimal(amount), "EUR")
            rows.append(row(day, money, check_anomaly(money, day, rows)))
        day += timedelta(days=1)
    return rows


def verdicts(rows: Sequence[StoredObservation], last: int) -> list[AnomalyVerdict]:
    return [r.verdict for r in rows[-last:]]


# -- AC-06 and the worked examples of the ADR ------------------------------------------------

AROUND_80 = ("79.00", "80.50", "80.00", "81.20", "79.80", "80.10", "80.40")  # median 80.10


def test_absurd_price_is_flagged() -> None:
    """Example 1. `test_market_fetch.py` has the storing half, under the AC-06 name."""
    rows = replay(*AROUND_80, "0.80", "80.30")
    assert verdicts(rows, 2) == [below(8010), plain(8010)]


def test_normal_move_is_not_flagged() -> None:
    """A daily move below x4 either way is quiet, and keeps the reference it was compared to."""
    for amount in ("80.30", "100.00", "160.00", "320.39", "60.00", "40.00", "20.03"):
        assert replay(*AROUND_80, amount)[-1].verdict == plain(8010), amount


def test_bulk_card_moves_are_under_the_floor() -> None:
    """Example 2: x5 on a 0.02 card is quiet; from 1.02 EUR it is not."""
    bulk = replay("0.02", "0.02", "0.03", "0.02", "0.02")
    assert replay("0.10", history=bulk)[-1].verdict == plain(2)
    assert replay("1.01", history=bulk)[-1].verdict == plain(2)
    assert replay("1.02", history=bulk)[-1].verdict == above(2)


def test_doubling_is_never_flagged_and_moves_the_reference() -> None:
    """Example 3: the reference becomes the new level on day 5, with 4 new values of 7."""
    rows = replay(*["20.00"] * 7, "40.00", "41.00", "40.50", "40.00", "40.80")
    assert verdicts(rows, 5) == [plain(2000)] * 4 + [plain(4000)]


def test_lasting_move_is_accepted() -> None:
    """Example 4: flagged twice, accepted on the third day with the old reference, and the
    reference restarts from the three new values."""
    rows = replay("3.00", "3.00", "3.00", "3.00", "15.00", "14.50", "15.20", "15.40")
    assert verdicts(rows, 4) == [above(300), above(300), lasting(300), plain(1500)]


def test_no_history_is_not_flagged() -> None:
    """Example 5: three values unchecked, then a median that one bad value does not move."""
    rows = replay("120.00", "0.50", "118.00", "119.00")
    assert [r.verdict for r in rows] == [NOT_CHECKED] * 3 + [plain(11800)]
    assert replay("0.50", history=rows[:3])[-1].verdict == below(11800)


def test_three_day_source_error_flags_two_correct_days() -> None:
    """Example 6: the error is accepted on its third day, and so are the right prices."""
    rows = replay(*["80.00"] * 7, *["0.80"] * 3, *["80.00"] * 4)
    assert verdicts(rows, 7) == [
        *[below(8000), below(8000), lasting(8000)],
        *[above(80), above(80), lasting(80)],
        plain(8000),
    ]


def test_flagged_value_does_not_poison_reference() -> None:
    """Seven absurd values in a row, too different to be a lasting move: the reference is
    still the one from before, for them and for the next normal price."""
    absurd = ("0.80", "8.00", "0.50", "5.00", "0.10", "9.00", "0.01")
    rows = replay(*AROUND_80, *absurd, "80.30")
    assert verdicts(rows, 8) == [below(8010)] * 7 + [plain(8010)]
    # The same thing upwards, on a single day.
    assert verdicts(replay(*AROUND_80, "8000.00", "80.30"), 2) == [above(8010), plain(8010)]


def test_an_accepted_error_with_unstable_prices_after_heals_when_it_leaves_the_lookback() -> None:
    """The ADR's slow case. The error is days 1 to 3; the right prices then jump more than
    x1.5 every day, so the lasting-move rule never accepts them."""
    returning = ["80.00", "130.00"] * 16
    rows = replay(*["80.00"] * 7, *["0.80"] * 3, *returning)
    after = [r.verdict for r in rows[10:]]  # from day 4
    assert after[:28] == [above(80)] * 28  # days 4 to 31: day 1 is still in the lookback
    assert after[28:31] == [NOT_CHECKED] * 3  # days 32 to 34: fewer than 3 eligible values
    assert after[31] == plain(8000)  # day 35: 80.00, 130.00, 80.00


# -- thresholds ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reference", "amount", "expected"),
    [
        # factor 4, far above the floor
        (1000, 3999, None),
        (1000, 4000, ABOVE),
        (1000, 4001, ABOVE),
        (1000, 251, None),
        (1000, 250, BELOW),
        (1000, 249, BELOW),
        (1001, 250, BELOW),  # 1000 <= 1001: no rounding of the quotient
        (1003, 251, None),  # 1004 > 1003
        # floor of 100, far beyond the factor
        (20, 119, None),
        (20, 120, ABOVE),
        (20, 121, ABOVE),
        (120, 21, None),
        (120, 20, BELOW),
        (120, 19, BELOW),
        # one condition alone is not enough
        (10000, 10100, None),
        (10000, 9900, None),
        (1, 4, None),
        (4, 1, None),
        # floats would round these to the limit
        (2 * 10**17 + 1, 8 * 10**17 + 3, None),
        (2 * 10**17 + 1, 8 * 10**17 + 4, ABOVE),
        (8 * 10**17 + 3, 2 * 10**17 + 1, None),
        (8 * 10**17 + 4, 2 * 10**17 + 1, BELOW),
    ],
)
def test_flag_thresholds(reference: int, amount: int, expected: AnomalyReason | None) -> None:
    history = daily(reference, reference, reference)
    assert check(amount, history) == AnomalyVerdict(reason=expected, reference_minor=reference)


# -- the reference ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amounts", "reference"),
    [
        ((3000, 1000, 2000), 2000),
        ((4000, 1000, 3000, 2000), 2000),  # even: the lower middle, not 2500 or 3000
        ((1000, 5000, 2000, 4000, 3000), 3000),
        ((6000, 1000, 5000, 2000, 4000, 3000), 3000),
        ((7000, 1000, 6000, 2000, 5000, 3000, 4000), 4000),
        ((9000, 7000, 1000, 6000, 2000, 5000, 3000, 4000), 4000),
        # only the last 7: with the two oldest the median would be 5000
        ((9000, 9500, 7000, 1000, 6000, 2000, 5000, 3000, 4000), 4000),
        # the last 7 by day, not the 7 highest or lowest
        ((1000, 1000, 1000, 1000, 2000, 2000, 2000, 2000, 2000, 2000, 2000), 2000),
    ],
)
def test_reference_is_the_lower_median_of_the_last_seven(
    amounts: tuple[int, ...], reference: int
) -> None:
    assert check(3000, daily(*amounts)) == plain(reference)


def test_flagged_rows_do_not_use_up_the_last_seven() -> None:
    """Seven eligible values, two flagged ones after them: still the median of the seven."""
    rows = (1000, 2000, 3000, 4000, 5000, 6000, 7000)
    history = daily(*rows, (90000, FLAGGED_ABOVE), (10, FLAGGED_BELOW))
    assert check(4100, history) == plain(4000)


@pytest.mark.parametrize("amount", [1, 8000, 10**9])
def test_two_eligible_values_are_not_enough(amount: int) -> None:
    assert check(amount, []) == NOT_CHECKED
    assert check(amount, daily(8000)) == NOT_CHECKED
    assert check(amount, daily(8000, 8000)) == NOT_CHECKED
    # Flagged rows do not count, and cannot make an unchecked value a lasting move.
    flagged = [(amount, FLAGGED_ABOVE), (amount, FLAGGED_ABOVE)]
    assert check(amount, daily(8000, 8000, *flagged)) == NOT_CHECKED


def test_three_eligible_values_are_enough() -> None:
    assert check(80, daily(8000, 8000, 8000)) == below(8000)
    # The three are eligible values, not the last three rows or days.
    history = [r for r in daily(8000, 8000, 80, 8000, 80, 80) if r.money != cents(80)]
    assert len(history) == 3
    assert check(80, history) == below(8000)


@pytest.mark.parametrize(
    ("days_before", "used"),
    [(31, False), (30, True), (1, True), (0, False), (-1, False)],
    ids=["D-31", "D-30", "D-1", "D", "D+1"],
)
def test_lookback_limits(days_before: int, used: bool) -> None:
    """The 900 makes four eligible values, and the lower middle one becomes 1000."""
    assert LOOKBACK_DAYS == 30
    history = [row(D - timedelta(days=n), cents(a)) for n, a in ((9, 1000), (8, 1100), (7, 1200))]
    history.append(row(D - timedelta(days=days_before), cents(900)))
    history.sort(key=lambda r: r.day)
    assert check(1100, history) == plain(1000 if used else 1100)


def test_a_series_silent_for_thirty_days_starts_again() -> None:
    old = [row(D - timedelta(days=n), cents(8000)) for n in range(40, 30, -1)]
    assert check(80, old) == NOT_CHECKED
    two = [row(D - timedelta(days=n), cents(8000)) for n in (30, 29)]
    assert check(80, old + two) == NOT_CHECKED
    third = row(D - timedelta(days=28), cents(8000))
    assert check(80, [*old, *two, third]) == below(8000)


# -- the lasting move ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "today", "accepted"),
    [
        (1000, 1000, 1500, True),
        (1000, 1000, 1501, False),
        (1500, 1500, 1000, True),
        (1500, 1500, 999, False),
        # the spread is over the three values, not only against today's
        (1000, 1500, 1200, True),
        (1000, 1501, 1200, False),
        (1501, 1000, 1200, False),
        # each step is within x1.5, the three together are not
        (1000, 1400, 1900, False),
    ],
)
def test_lasting_move_factor(first: int, second: int, today: int, accepted: bool) -> None:
    history = daily(100, 100, 100, (first, FLAGGED_ABOVE), (second, FLAGGED_ABOVE))
    assert check(today, history) == (lasting(100) if accepted else above(100))


@pytest.mark.parametrize(("today", "accepted"), [(150, True), (151, False)])
def test_lasting_move_downwards(today: int, accepted: bool) -> None:
    history = daily(8000, 8000, 8000, (100, FLAGGED_BELOW), (100, FLAGGED_BELOW))
    assert check(today, history) == (lasting(8000) if accepted else below(8000))


@pytest.mark.parametrize(
    "recent",
    [
        [(5000, FLAGGED_ABOVE)],
        [(5000, NORMAL), (5000, FLAGGED_ABOVE)],
        [(5000, FLAGGED_ABOVE), (5000, NORMAL)],
        [(5000, FLAGGED_BELOW), (5000, FLAGGED_ABOVE)],
        [(5000, FLAGGED_ABOVE), (5000, FLAGGED_BELOW)],
        [(5000, FLAGGED_BELOW), (5000, FLAGGED_BELOW)],
        # two matching rows, but not the two most recent ones
        [(5000, FLAGGED_ABOVE), (5000, FLAGGED_ABOVE), (500, NORMAL)],
        [(5000, FLAGGED_ABOVE), (500, NORMAL), (5000, FLAGGED_ABOVE)],
    ],
    ids=[
        "one",
        "plain-above",
        "above-plain",
        "below-above",
        "above-below",
        "both-below",
        "followed-by-normal",
        "split-by-normal",
    ],
)
def test_lasting_move_needs_the_two_most_recent_rows_flagged_with_the_same_reason(
    recent: list[tuple[int, AnomalyVerdict]],
) -> None:
    """Every price here is within x1.5, so only the rows' flags can refuse the move."""
    assert check(5000, daily(500, 500, 500, 500, 500, *recent)) == above(500)


def test_two_flagged_rows_do_not_flag_a_normal_price() -> None:
    history = daily(500, 500, 500, (5000, FLAGGED_ABOVE), (5000, FLAGGED_ABOVE))
    assert check(510, history) == plain(500)


def test_lasting_move_counts_rows_not_days() -> None:
    """A day without a price between the rows, or before today's, changes nothing."""
    rows = replay("3.00", "3.00", "3.00", "15.00", None, "14.50", None, None, "15.20", "15.40")
    assert verdicts(rows, 4) == [above(300), above(300), lasting(300), plain(1500)]


# -- eligibility after a lasting move --------------------------------------------------------

BOTH_FLAGGED = ((1500, FLAGGED_ABOVE), (1450, FLAGGED_ABOVE))


@pytest.mark.parametrize(
    ("rows", "reference"),
    [
        # the old level is out, however many values it has: 1450, 1500, 1520
        (([300] * 10 + [*BOTH_FLAGGED, (1520, MOVE)]), 1500),
        # flagged rows older than those two stay out, or the median would be 1520
        (([300, (9000, FLAGGED_ABOVE), (9000, FLAGGED_ABOVE), *BOTH_FLAGGED, (1520, MOVE)]), 1500),
        # later unflagged rows join, later flagged ones do not: 1450, 1500, 1520, 1540
        (([300] * 3 + [*BOTH_FLAGGED, (1520, MOVE), 1540, (9000, FLAGGED_ABOVE)]), 1500),
        # and the last 7 still applies: 1600 to 1606
        (([300, *BOTH_FLAGGED, (1520, MOVE), *range(1600, 1607)]), 1603),
        # only the latest lasting move counts
        (
            [
                *(300, *BOTH_FLAGGED, (1520, MOVE)),
                *((8000, FLAGGED_ABOVE), (8200, FLAGGED_ABOVE), (8100, MOVE)),
            ],
            8100,
        ),
    ],
    ids=["old-level-out", "older-flagged-out", "later-rows", "last-seven", "latest-move"],
)
def test_reference_restarts_at_a_lasting_move(
    rows: list[int | tuple[int, AnomalyVerdict]], reference: int
) -> None:
    assert check(reference + 10, daily(*rows)) == plain(reference)


def test_the_old_price_is_checked_against_the_new_level() -> None:
    history = daily(*[300] * 5, *BOTH_FLAGGED, (1520, MOVE))
    assert check(300, history) == below(1500)


def test_lasting_move_whose_flagged_rows_left_the_lookback() -> None:
    """The move is on D-30, so the two rows before it are out: it is the only eligible value."""
    move_day = D - timedelta(days=30)
    before = [(3, 300, NORMAL), (2, 1500, FLAGGED_ABOVE), (1, 1450, FLAGGED_ABOVE)]
    history = [row(move_day - timedelta(days=n), cents(a), v) for n, a, v in before]
    history.append(row(move_day, cents(1520), MOVE))
    assert check(15, history) == NOT_CHECKED
    history += [row(D - timedelta(days=n), cents(a)) for n, a in ((2, 1530), (1, 1510))]
    assert check(15, history) == below(1520)


# -- refusals --------------------------------------------------------------------------------


@pytest.mark.parametrize("currency", ["USD", "GBP", "JPY"])
def test_a_currency_without_a_floor_is_refused(currency: str) -> None:
    money = cents(1000, currency)
    same = [row(D - timedelta(days=n), money) for n in (3, 2, 1)]
    for history in ([], same):  # also before there is anything to compare with
        with pytest.raises(ValueError) as refused:
            check_anomaly(money, D, history)
        assert not isinstance(refused.value, SeriesMismatchError)


def test_a_history_in_another_currency_is_refused() -> None:
    """A breaking change at the source, never a conversion, whatever the number of rows."""
    other = row(D - timedelta(days=1), cents(1000, "USD"))
    with pytest.raises(SeriesMismatchError):
        check(1000, [other])
    with pytest.raises(SeriesMismatchError):
        check(1000, [row(D - timedelta(days=n), cents(1000)) for n in (4, 3, 2)] + [other])


# -- properties over random series -----------------------------------------------------------


def simple_rule(amount: int, day: date, rows: Sequence[StoredObservation]) -> AnomalyVerdict:
    """The table of ADR-0008 §7, line by line, with no care for speed."""
    lookback = [r for r in rows if day - timedelta(days=30) <= r.day <= day - timedelta(days=1)]
    moves = [i for i, r in enumerate(lookback) if r.verdict.lasting_move]
    restart = moves[-1] if moves else -1
    eligible = [
        r.money.to_minor_units()
        for i, r in enumerate(lookback)
        if i >= restart - 2 and (r.verdict.reason is None or i < restart)
    ][-7:]
    if len(eligible) < 3:
        return NOT_CHECKED
    reference = sorted(eligible)[(len(eligible) - 1) // 2]
    if amount >= 4 * reference and amount - reference >= 100:
        reason = ABOVE
    elif 4 * amount <= reference and reference - amount >= 100:
        reason = BELOW
    else:
        return plain(reference)
    three = [amount] + [r.money.to_minor_units() for r in lookback[-2:]]
    same = [r.verdict.reason for r in lookback[-2:]] == [reason, reason]
    if same and 2 * max(three) <= 3 * min(three):
        return lasting(reference)
    return AnomalyVerdict(reason=reason, reference_minor=reference)


def random_prices(rng: random.Random) -> list[tuple[date, int]]:
    """90 days with gaps, noise, single absurd values and lasting changes of level."""
    level, prices = rng.choice([2, 30, 110, 500, 8000, 250000]), []
    for offset in range(90):
        if rng.random() < 0.04:
            factor = rng.choice([100, 10, 5, 4, 2])
            level = max(1, level * factor if rng.random() < 0.5 else level // factor)
        level = min(level, 10**9)
        amount = level * rng.randint(85, 115) // 100
        if rng.random() < 0.06:
            amount = rng.choice([amount * 100, amount * 10, amount * 4, amount // 10, amount // 4])
        if rng.random() > 0.12:
            prices.append((START + timedelta(days=offset), max(1, amount)))
    return prices


def test_properties_over_random_series() -> None:
    seen: Counter[str] = Counter()
    for seed in range(100):
        rows: list[StoredObservation] = []
        for day, amount in random_prices(random.Random(seed)):
            context = f"seed {seed}, {day}"
            money = cents(amount)
            given = (cents(amount), list(rows))  # the rows themselves are frozen
            verdict = check_anomaly(money, day, rows)

            # Pure: nothing it was given changes, the amount least of all, and the same
            # input gives the same verdict, whatever came before the lookback.
            assert (money, rows) == given, context
            assert check_anomaly(money, day, rows) == verdict, context
            recent = [r for r in rows if r.day >= day - timedelta(days=30)]
            assert check_anomaly(money, day, recent) == verdict, context

            # The stored-verdict rules (`ck_market_snapshot_verdict`).
            reference = verdict.reference_minor
            assert not (verdict.lasting_move and verdict.reason is not None), context
            if reference is None:
                assert verdict == NOT_CHECKED, context
                seen["unchecked"] += 1
            else:
                # Compared with a real price of the lookback, and outside both limits
                # exactly when it is flagged or accepted as a lasting move.
                assert type(reference) is int and reference > 0, context
                assert reference in {r.money.to_minor_units() for r in recent}, context
                high = amount >= 4 * reference and amount - reference >= 100
                low = 4 * amount <= reference and reference - amount >= 100
                if verdict.lasting_move:
                    assert high or low, context
                    seen["lasting"] += 1
                else:
                    expected = ABOVE if high else BELOW if low else None
                    assert verdict.reason is expected, context
                    seen[expected or "quiet"] += 1

            assert verdict == simple_rule(amount, day, rows), context
            rows.append(row(day, money, verdict))
    # The series reach every outcome, so nothing above passes for lack of cases.
    assert all(seen[k] >= 50 for k in ("unchecked", "quiet", "lasting", ABOVE, BELOW)), seen
