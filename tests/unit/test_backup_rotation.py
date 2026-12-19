"""INC-03-08, AC-08: which backup copies rotation deletes (7 daily, 4 weekly, 6 monthly).

Written from the specification, not from the implementation. The expected dates are worked
out by hand from the calendar: 2026-12-13, 2026-12-20 and 2027-01-03 are Sundays.
"""

from __future__ import annotations

import random
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

import pytest

from card_market_tracker.infrastructure.db.backup import copies_to_delete

NOW = datetime(2026, 12, 19, 16, 3, 12, 123456, tzinfo=UTC)  # a Saturday
TICK = timedelta(microseconds=1)


def copy(when: datetime, prefix: str = "cmt") -> str:
    return f"{prefix}-{when.strftime('%Y%m%dT%H%M%S%fZ')}.sqlite3"


def pre_migration(when: datetime) -> str:
    return copy(when, "pre-migration")


def at(day: str) -> datetime:
    """That day at the usual time."""
    return datetime.combine(date.fromisoformat(day), NOW.time(), tzinfo=UTC)


def on(*days: str) -> set[str]:
    """One copy, at the usual time, for each date or inclusive range `first..last`."""
    names = set()
    for item in days:
        first, _, last = item.partition("..")
        day, end = at(first), at(last or first)
        while day <= end:
            names.add(copy(day))
            day += timedelta(days=1)
    return names


def rotate(names: Iterable[str], now: datetime = NOW) -> set[str]:
    """The copies that survive, after checking the shape of the answer."""
    folder = sorted(names)
    random.Random(len(folder)).shuffle(folder)
    deleted = copies_to_delete(iter(folder), now)
    assert deleted == sorted(set(deleted))
    assert set(deleted) <= set(folder)
    return set(folder) - set(deleted)


# With a copy on every day since 2026-01-01: last day -> survivors, as daily, weekly, monthly.
SURVIVORS = {
    "2026-01-07": on("2026-01-01..2026-01-07"),
    # 2026-01-04 is the only week that is over.
    "2026-01-12": on("2026-01-06..2026-01-12", "2026-01-04", "2026-01-11", "2026-01-01"),
    # Saturday: the current week takes no weekly slot, so 11-22 is still the fourth.
    "2026-12-19": on("2026-12-13..2026-12-19")
    | on("2026-12-13", "2026-12-06", "2026-11-29", "2026-11-22")
    | on("2026-12-01", "2026-11-01", "2026-10-01", "2026-09-01", "2026-08-01", "2026-07-01"),
    # Sunday: the week ends today and takes a slot, so 11-22 goes.
    "2026-12-20": on("2026-12-14..2026-12-20")
    | on("2026-12-20", "2026-12-13", "2026-12-06", "2026-11-29")
    | on("2026-12-01", "2026-11-01", "2026-10-01", "2026-09-01", "2026-08-01", "2026-07-01"),
    # Month and year boundary: the new month takes a slot on its first day, so 07-01 goes.
    "2026-12-31": on("2026-12-25..2026-12-31")
    | on("2026-12-27", "2026-12-20", "2026-12-13", "2026-12-06")
    | on("2026-12-01", "2026-11-01", "2026-10-01", "2026-09-01", "2026-08-01", "2026-07-01"),
    "2027-01-01": on("2026-12-26..2027-01-01")
    | on("2026-12-27", "2026-12-20", "2026-12-13", "2026-12-06")
    | on("2027-01-01", "2026-12-01", "2026-11-01", "2026-10-01", "2026-09-01", "2026-08-01"),
    # ISO week 2026-W53 (12-28 to 01-03) spans two years and is one week.
    "2027-01-04": on("2026-12-29..2027-01-04")
    | on("2027-01-03", "2026-12-27", "2026-12-20", "2026-12-13")
    | on("2027-01-01", "2026-12-01", "2026-11-01", "2026-10-01", "2026-09-01", "2026-08-01"),
    # February ends on a Sunday.
    "2027-03-01": on("2027-02-23..2027-03-01")
    | on("2027-02-28", "2027-02-21", "2027-02-14", "2027-02-07")
    | on("2027-03-01", "2027-02-01", "2027-01-01", "2026-12-01", "2026-11-01", "2026-10-01"),
}


def test_rotation_keeps_7_4_6() -> None:
    folder: set[str] = set()
    checked = set()
    now = at("2026-01-01")
    while now <= at("2027-03-01"):
        folder = rotate(folder | {copy(now)}, now)
        today = now.date().isoformat()
        if today in SURVIVORS:
            assert folder == SURVIVORS[today], today
            checked.add(today)
        now += timedelta(days=1)
    assert checked == set(SURVIVORS)


@pytest.mark.parametrize("today", SURVIVORS)
def test_one_rotation_of_a_full_history_gives_the_same_copies(today: str) -> None:
    assert rotate(on(f"2026-01-01..{today}"), at(today)) == SURVIVORS[today]


def test_missing_sunday_uses_the_last_copy_before_it_in_that_week() -> None:
    history = on("2026-06-01..2026-12-19") - on("2026-11-29", "2026-12-04..2026-12-06")
    expected = SURVIVORS["2026-12-19"] - on("2026-11-29", "2026-12-06")
    assert rotate(history) == expected | on("2026-11-28", "2026-12-03")


def test_week_with_no_copies_takes_no_slot() -> None:
    history = on("2026-06-01..2026-12-19") - on("2026-11-23..2026-11-29")
    expected = SURVIVORS["2026-12-19"] - on("2026-11-29")
    assert rotate(history) == expected | on("2026-11-15")


def test_first_copy_of_a_month_may_be_late_and_months_without_one_take_no_slot() -> None:
    history = on("2026-01-03..2026-01-31", "2026-12-05..2026-12-19")
    daily = on("2026-12-13..2026-12-19")
    weekly = on("2026-12-13", "2026-12-06", "2026-01-31", "2026-01-25")  # 02-01 was the Sunday
    assert rotate(history) == daily | weekly | on("2026-12-05", "2026-01-03")


def test_past_day_with_several_copies_counts_once_through_its_newest() -> None:
    history = on("2026-06-01..2026-12-19")
    doubled = ["2026-12-18", "2026-12-16", "2026-11-22", "2026-10-01"]  # every tier
    older = {copy(at(day) - timedelta(hours=hours)) for day in doubled for hours in (1, 9)}
    assert rotate(history | older) == SURVIVORS["2026-12-19"]


def test_every_copy_of_today_stays_until_the_day_is_over() -> None:
    """A bad copy that passes every check must not replace the good one made hours before."""
    midnight = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    today = {copy(midnight + timedelta(hours=hour)) for hour in range(0, 16, 2)}  # 8 copies
    yesterday = {copy(midnight - TICK), copy(midnight - timedelta(hours=1))}
    history = on("2026-06-01..2026-12-19") | today | yesterday
    # The extra copies of today take no slot: every other day keeps its own.
    kept = rotate(history)
    expected = SURVIVORS["2026-12-19"] - on("2026-12-18") | {copy(midnight - TICK)}
    assert kept == expected | today
    # One tick before midnight they still stay; at midnight only the newest is left.
    last, tomorrow = midnight + timedelta(days=1) - TICK, midnight + timedelta(days=1)
    assert rotate(kept | {copy(last)}, last) == expected | today | on("2026-12-19") | {copy(last)}
    after = rotate(kept | {copy(last), copy(tomorrow)}, tomorrow)
    assert {name for name in after if name.startswith("cmt-20261219")} == {copy(last)}
    assert {copy(tomorrow), copy(midnight - TICK)} <= after


def test_copies_of_today_do_not_add_weekly_or_monthly_copies() -> None:
    sunday = at("2026-11-01")  # the day of now is daily, weekly and monthly at once
    today = {copy(sunday - timedelta(hours=hours)) for hours in range(5)}
    history = on("2026-01-01..2026-10-31")
    others = on("2026-10-26..2026-10-31", "2026-10-25", "2026-10-18", "2026-10-11")
    others |= on("2026-10-01", "2026-09-01", "2026-08-01", "2026-07-01", "2026-06-01")
    assert rotate(history | today, sunday) == others | today


def test_days_are_utc_days() -> None:
    days = [at("2026-12-01") + timedelta(days=n) for n in range(19)]
    early = {copy(day.replace(hour=0, minute=5)) for day in days}
    late = {day.date().isoformat(): copy(day.replace(hour=23, minute=55)) for day in days}
    kept = {"2026-12-01", "2026-12-06", *(f"2026-12-{day}" for day in range(13, 20))}
    now = NOW.replace(hour=23, minute=55)
    assert rotate(early | set(late.values()), now) == {late[day] for day in kept} | {
        copy(NOW.replace(hour=0, minute=5))  # today, so it stays
    }


def test_long_time_without_backups_deletes_nothing_by_age() -> None:
    before = on("2026-10-01..2026-10-20")
    kept = on("2026-10-14..2026-10-20", "2026-10-11", "2026-10-04", "2026-10-01")
    assert rotate(before, at("2026-10-20")) == kept
    # The new copy takes one daily slot, whatever the age of the others.
    assert rotate(kept | {copy(NOW)}) == (kept | {copy(NOW)}) - on("2026-10-14")


def test_tiers_count_copies_not_years() -> None:
    yearly = [f"{year}-12-19" for year in range(2019, 2027)]
    assert rotate(on(*yearly[1:])) == on(*yearly[1:])
    assert rotate(on(*yearly)) == on(*yearly[1:])


def test_same_week_number_or_month_of_another_year_is_another_slot() -> None:
    recent = on("2026-12-13..2026-12-19")  # 12-13 ends ISO week 50
    last_year = on("2025-12-03", "2025-12-04", "2025-12-10", "2025-12-11")  # weeks 49 and 50
    assert rotate(recent | last_year) == (recent | last_year) - on("2025-12-10")


def test_future_copies_are_kept_and_take_no_slot() -> None:
    history = on("2026-06-01..2026-12-19")
    migrations = {pre_migration(NOW - timedelta(days=n)) for n in range(3)}
    ahead = [NOW + TICK, NOW + timedelta(hours=2)]
    ahead += [NOW + timedelta(days=days) for days in (1, 2, 3, 9, 16, 40, 80, 400)]
    future = {copy(when) for when in ahead} | {pre_migration(when) for when in ahead}
    assert rotate(history | migrations | future) == SURVIVORS["2026-12-19"] | migrations | future


def test_copy_stamped_exactly_now_is_not_in_the_future() -> None:
    yearly = {copy(at(f"{year}-12-19")) for year in range(2019, 2027)}  # the last one is NOW
    assert rotate(yearly) == yearly - on("2019-12-19")
    migrations = [pre_migration(NOW - n * TICK) for n in range(4)]
    assert rotate(migrations) == set(migrations[:3])


def test_pre_migration_copies_are_a_tier_of_their_own() -> None:
    newest = {
        pre_migration(at("2026-12-10")),
        pre_migration(at("2026-12-10") - timedelta(hours=1)),
        pre_migration(at("2026-03-03")),
    }
    older = {pre_migration(at("2026-03-03") - TICK), pre_migration(at("2026-03-01"))}
    assert rotate(newest) == newest
    assert rotate(newest | older) == newest
    both = on("2026-06-01..2026-12-19") | newest | older
    assert rotate(both) == SURVIVORS["2026-12-19"] | newest


OLD = "20200101T160000000000Z"
TODAY = "20261219T160000000000Z"
BAD_NAMES = [
    "",
    "cmt.sqlite3",
    "cmt.sqlite3-wal",
    "cmt.backup.lock",
    "notes.txt",
    "cmt-.sqlite3",
    *(
        template.format(stamp)
        for stamp in (OLD, TODAY)
        for template in (
            "cmt-{}",
            "cmt-{}.db",
            "cmt-{}.sqlite3.tmp",
            "cmt-{}.sqlite3-wal",
            "cmt-{}.sqlite3\n",
            "cmt-{}.sqlite3 ",
            "cmt-{}_sqlite3",
            "cmt-{}.SQLITE3",
            "CMT-{}.sqlite3",
            "my-cmt-{}.sqlite3",
            "old/cmt-{}.sqlite3",
            "cmt-{}-keep.sqlite3",
            "pre-migration-{}.sqlite3.tmp",
            "pre-migration-{}.sqlite3\n",
            "Pre-migration-{}.sqlite3",
            "cmt-pre-migration-{}.sqlite3",
            "pre-migration-cmt-{}.sqlite3",
        )
    ),
    *(
        f"{prefix}-{stamp}.sqlite3"
        for prefix in ("cmt", "pre-migration")
        for stamp in (
            "20200230T160000000000Z",  # impossible dates and times
            "20201301T160000000000Z",
            "20200100T160000000000Z",
            "00000101T160000000000Z",
            "20200101T240000000000Z",
            "20200101T166000000000Z",
            "20200101T160060000000Z",
            "20200101T160000Z",  # not exactly the format
            "20200101T160000000Z",
            "20200101T1600000000000Z",
            "2020101T160000000000Z",
            "20200101T160000000000",
            "20200101t160000000000z",
            "20200101-160000000000Z",
            "\u0662\u0660\u0662\u0660" + "0101T160000000000Z",  # digits that are not ASCII
        )
    ),
]


@pytest.mark.parametrize("bad", BAD_NAMES, ids=ascii)
def test_name_that_does_not_match_is_never_deleted_and_takes_no_slot(bad: str) -> None:
    migrations = {pre_migration(NOW - timedelta(days=n)) for n in range(3)}
    history = on("2026-06-01..2026-12-19") | migrations
    assert rotate(history | {bad}) == SURVIVORS["2026-12-19"] | migrations | {bad}


def test_nothing_to_rotate() -> None:
    assert copies_to_delete([], NOW) == []
    assert copies_to_delete([copy(NOW)], NOW) == []


@pytest.mark.parametrize("seed", range(4))
def test_properties_hold_on_irregular_histories(seed: int) -> None:
    """Gaps, several copies a day, migrations and stamps from a clock that ran ahead."""
    rng = random.Random(seed)
    now = at("2026-01-01")
    ever: set[str] = set()
    folder: set[str] = set()
    ahead: dict[str, datetime] = {}
    for _ in range(200):
        days = rng.choice((0, 0, 1, 1, 1, 1, 1, 2, 4, 25))
        now += timedelta(days=days, minutes=rng.randint(1, 600))
        new = {copy(now)}
        if rng.random() < 0.1:
            new.add(pre_migration(now - TICK))
        if rng.random() < 0.05:
            stamp = now + timedelta(days=rng.randint(1, 60))
            ahead[copy(stamp)] = stamp
            new.add(copy(stamp))
        ever |= new
        folder = rotate(folder | new, now)

        assert folder == rotate(ever, now), "an earlier rotation deleted a copy still needed"
        assert rotate(folder, now) == folder, "a second rotation deletes more"
        today = {name for name in ever if name.startswith(f"cmt-{now:%Y%m%d}T")}
        assert copy(now) in today
        assert today <= folder
        future = {name for name, stamp in ahead.items() if stamp > now}
        assert future <= folder
        migrations = {name for name in folder if name.startswith("pre-migration-")}
        assert len(migrations) == min(3, sum(name.startswith("pre") for name in ever))
        extra = today - future - {copy(now)}
        assert len(folder - future - migrations - extra) <= 17
