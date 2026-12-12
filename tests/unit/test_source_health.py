"""AC-07: the pure source-health state machine (ADR-0005, "Source health state machine")."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.health import (
    FAILING_THRESHOLD,
    DisabledReason,
    HealthState,
    SourceHealth,
    SystemEvent,
    Transition,
    disable,
    enable,
    record_outcome,
    record_start,
)
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
NOW = datetime(2026, 1, 1, 13, 0, tzinfo=UTC)
NET = ErrorCategory.NETWORK_ERROR
BLOCKED = ErrorCategory.ACCESS_BLOCKED
S = HealthState
E = SystemEvent


def _h(
    state: HealthState = S.HEALTHY,
    failures: int = 0,
    category: ErrorCategory | None = None,
    **extra: object,
) -> SourceHealth:
    return SourceHealth(
        "x",
        state=state,
        consecutive_failures=failures,
        last_failure_category=category,
        last_failure_at=T0 if failures else None,
        state_changed_at=T0,
        updated_at=T0,
        **extra,  # type: ignore[arg-type]
    )


def _fail(h: SourceHealth, category: ErrorCategory = NET) -> Transition:
    return record_outcome(h, RunOutcome.FAILED, category, NOW)


def _ok(h: SourceHealth) -> Transition:
    return record_outcome(h, RunOutcome.SUCCEEDED, None, NOW)


# (before, outcome, category, expected state, expected counter, expected events)
ROWS = [
    pytest.param(
        _h(), RunOutcome.FAILED, NET, S.DEGRADED, 1, (E.SOURCE_DEGRADED,), id="healthy-fail"
    ),
    pytest.param(
        _h(S.DEGRADED, 1, NET), RunOutcome.FAILED, NET, S.DEGRADED, 2, (), id="degraded-2"
    ),
    pytest.param(
        _h(S.DEGRADED, 2, NET),
        RunOutcome.FAILED,
        NET,
        S.FAILED,
        3,
        (E.ADAPTER_FAILING,),
        id="reach-3",
    ),
    pytest.param(_h(S.FAILED, 3, NET), RunOutcome.FAILED, NET, S.FAILED, 4, (), id="failed-4"),
    pytest.param(_h(S.FAILED, 4, NET), RunOutcome.FAILED, NET, S.FAILED, 5, (), id="failed-5"),
    pytest.param(
        _h(S.FAILED, 5, NET),
        RunOutcome.FAILED,
        NET,
        S.FAILED,
        6,
        (E.ADAPTER_FAILING,),
        id="failed-6",
    ),
    pytest.param(_h(), RunOutcome.SUCCEEDED, None, S.HEALTHY, 0, (), id="healthy-ok"),
    pytest.param(
        _h(S.DEGRADED, 2, NET),
        RunOutcome.SUCCEEDED,
        None,
        S.HEALTHY,
        0,
        (E.SOURCE_RECOVERED,),
        id="degraded-ok",
    ),
    pytest.param(
        _h(S.FAILED, 7, NET),
        RunOutcome.SUCCEEDED,
        None,
        S.HEALTHY,
        0,
        (E.SOURCE_RECOVERED,),
        id="failed-ok",
    ),
    pytest.param(
        _h(S.DEGRADED, 1, BLOCKED),
        RunOutcome.FAILED,
        BLOCKED,
        S.DISABLED,
        2,
        (E.SOURCE_DISABLED,),
        id="blocked-twice",
    ),
    pytest.param(
        _h(S.FAILED, 5, BLOCKED),
        RunOutcome.FAILED,
        BLOCKED,
        S.DISABLED,
        6,
        (E.SOURCE_DISABLED,),
        id="blocked-from-failed",
    ),
    pytest.param(
        _h(), RunOutcome.FAILED, BLOCKED, S.DEGRADED, 1, (E.SOURCE_DEGRADED,), id="blocked-first"
    ),
    pytest.param(
        _h(S.DEGRADED, 1, NET),
        RunOutcome.FAILED,
        BLOCKED,
        S.DEGRADED,
        2,
        (),
        id="blocked-after-other",
    ),
    pytest.param(_h(), RunOutcome.ABORTED_SHUTDOWN, None, S.HEALTHY, 0, (), id="abort-healthy"),
    pytest.param(
        _h(S.DEGRADED, 2, NET),
        RunOutcome.ABORTED_SHUTDOWN,
        None,
        S.DEGRADED,
        2,
        (),
        id="abort-degraded",
    ),
]


@pytest.mark.parametrize(("before", "outcome", "category", "state", "counter", "events"), ROWS)
def test_health_transitions(
    before: SourceHealth,
    outcome: RunOutcome,
    category: ErrorCategory | None,
    state: HealthState,
    counter: int,
    events: tuple[SystemEvent, ...],
) -> None:
    result = record_outcome(before, outcome, category, NOW)
    assert result.health.state is state
    assert result.health.consecutive_failures == counter
    assert result.events == events
    assert result.health.last_finished_at == NOW


def test_default_health_is_healthy_with_no_failures() -> None:
    h = SourceHealth("x")
    assert (h.state, h.consecutive_failures, h.next_allowed_at) == (S.HEALTHY, 0, None)
    assert FAILING_THRESHOLD == 3


def test_failure_records_category_and_time() -> None:
    h = _fail(_h(), ErrorCategory.SCHEMA_CHANGED).health
    assert h.last_failure_at == NOW
    assert h.last_failure_category is ErrorCategory.SCHEMA_CHANGED


@pytest.mark.parametrize("category", [ErrorCategory.STORAGE_ERROR, ErrorCategory.INTERNAL_ERROR])
def test_every_category_counts(category: ErrorCategory) -> None:
    result = _fail(_h(S.DEGRADED, 2, NET), category)
    assert (result.health.state, result.events) == (S.FAILED, (E.ADAPTER_FAILING,))


def test_failed_outcome_requires_category() -> None:
    with pytest.raises(ValueError):
        record_outcome(_h(), RunOutcome.FAILED, None, NOW)


def test_blocked_success_blocked_only_degrades() -> None:
    h = _fail(_h(), BLOCKED).health
    h = _ok(h).health
    result = _fail(h, BLOCKED)
    assert result.health.state is S.DEGRADED
    assert result.health.consecutive_failures == 1
    assert result.events == (E.SOURCE_DEGRADED,)


def test_access_blocked_disable_sets_reason() -> None:
    h = _fail(_h(S.DEGRADED, 1, BLOCKED), BLOCKED).health
    assert h.disabled_reason is DisabledReason.ACCESS_BLOCKED
    assert h.state_changed_at == NOW


def test_adapter_failing_repeats_every_three() -> None:
    h = _h()
    fired: list[int] = []
    for n in range(1, 10):
        result = _fail(h)
        h = result.health
        if E.ADAPTER_FAILING in result.events:
            fired.append(n)
    assert fired == [3, 6, 9]


def test_aborted_shutdown_only_touches_finish_time() -> None:
    before = _h(S.DEGRADED, 2, NET, last_success_at=T0)
    after = record_outcome(before, RunOutcome.ABORTED_SHUTDOWN, None, NOW).health
    assert after == dataclasses.replace(before, last_finished_at=NOW, updated_at=NOW)


def test_skipped_disabled_returns_equal_health_and_no_event() -> None:
    before = _h(S.DISABLED, 2, BLOCKED, disabled_reason=DisabledReason.ACCESS_BLOCKED)
    result = record_outcome(before, RunOutcome.SKIPPED_DISABLED, None, NOW)
    assert result.health == before
    assert result.events == ()


@pytest.mark.parametrize(
    ("outcome", "category"),
    [(RunOutcome.SUCCEEDED, None), (RunOutcome.FAILED, NET), (RunOutcome.FAILED, BLOCKED)],
)
def test_outcome_on_disabled_source_keeps_disabled(
    outcome: RunOutcome, category: ErrorCategory | None
) -> None:
    before = _h(S.DISABLED, 1, BLOCKED, disabled_reason=DisabledReason.OWNER)
    result = record_outcome(before, outcome, category, NOW)
    assert result.health.state is S.DISABLED
    assert result.health.disabled_reason is DisabledReason.OWNER
    assert result.health.last_finished_at == NOW
    assert result.events == ()


def test_success_clears_next_allowed_keeps_failure_info() -> None:
    before = _h(S.DEGRADED, 1, NET, next_allowed_at=NOW + timedelta(hours=1))
    after = _ok(before).health
    assert after.next_allowed_at is None
    assert after.last_success_at == NOW
    assert after.last_failure_category is NET
    assert after.last_failure_at == T0


def test_state_changed_at_only_moves_on_state_change() -> None:
    same = _fail(_h(S.DEGRADED, 1, NET)).health
    assert (same.state_changed_at, same.updated_at) == (T0, NOW)
    changed = _fail(_h()).health
    assert (changed.state_changed_at, changed.updated_at) == (NOW, NOW)


def test_record_start_sets_only_start_and_updated() -> None:
    before = _h(S.DEGRADED, 1, NET)
    after = record_start(before, NOW)
    assert after == dataclasses.replace(before, last_started_at=NOW, updated_at=NOW)


@pytest.mark.parametrize("state", [S.HEALTHY, S.DEGRADED, S.FAILED])
def test_owner_disable(state: HealthState) -> None:
    result = disable(_h(state, 1, NET), DisabledReason.OWNER, NOW)
    assert result.health.state is S.DISABLED
    assert result.health.disabled_reason is DisabledReason.OWNER
    assert result.health.state_changed_at == NOW
    assert result.events == (E.SOURCE_DISABLED,)


def test_disable_is_idempotent() -> None:
    before = _h(S.DISABLED, 2, BLOCKED, disabled_reason=DisabledReason.ACCESS_BLOCKED)
    result = disable(before, DisabledReason.OWNER, NOW)
    assert result.health == before
    assert result.events == ()


def test_enable_resets_disabled_source() -> None:
    before = _h(S.DISABLED, 4, BLOCKED, disabled_reason=DisabledReason.OWNER, next_allowed_at=NOW)
    result = enable(before, NOW)
    assert result.health.state is S.HEALTHY
    assert result.health.consecutive_failures == 0
    assert result.health.disabled_reason is None
    assert result.health.next_allowed_at is None
    assert result.health.state_changed_at == NOW
    assert result.events == (E.SOURCE_ENABLED,)


def test_enable_on_enabled_source_only_clears_next_allowed() -> None:
    before = _h(S.DEGRADED, 2, NET, next_allowed_at=NOW + timedelta(hours=2))
    result = enable(before, NOW)
    assert result.events == ()
    assert result.health.next_allowed_at is None
    assert (result.health.state, result.health.consecutive_failures) == (S.DEGRADED, 2)


def test_functions_do_not_mutate_input() -> None:
    before = _h(S.DEGRADED, 2, NET)
    snapshot = dataclasses.replace(before)
    _fail(before)
    _ok(before)
    disable(before, DisabledReason.OWNER, NOW)
    enable(before, NOW)
    record_start(before, NOW)
    assert before == snapshot
    with pytest.raises(dataclasses.FrozenInstanceError):
        before.state = S.HEALTHY  # type: ignore[misc]


def test_naive_datetime_is_rejected_everywhere() -> None:
    naive = datetime(2026, 1, 1, 13, 0)
    h = _h(S.DISABLED, 1, NET, disabled_reason=DisabledReason.OWNER)
    with pytest.raises(ValueError):
        record_start(h, naive)
    with pytest.raises(ValueError):
        record_outcome(h, RunOutcome.FAILED, NET, naive)
    with pytest.raises(ValueError):
        disable(h, DisabledReason.OWNER, naive)
    with pytest.raises(ValueError):
        enable(h, naive)
