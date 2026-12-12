"""Source health state machine (ADR-0005). Pure: the store persists what it returns.

States are `HEALTHY`, `DEGRADED`, `FAILED`, `DISABLED`; a source with no row yet is
`SourceHealth(source_id)`, that is `HEALTHY` with no failures. Only `SUCCEEDED` and
`FAILED` move the machine. `DISABLED` is left only by `enable` (context §10).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.outcomes import RunOutcome

FAILING_THRESHOLD = 3


class HealthState(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    FAILED = "FAILED"
    DISABLED = "DISABLED"


class DisabledReason(StrEnum):
    ACCESS_BLOCKED = "ACCESS_BLOCKED"
    OWNER = "OWNER"


class SystemEvent(StrEnum):
    SOURCE_DEGRADED = "SOURCE_DEGRADED"
    ADAPTER_FAILING = "ADAPTER_FAILING"
    SOURCE_RECOVERED = "SOURCE_RECOVERED"
    SOURCE_DISABLED = "SOURCE_DISABLED"
    SOURCE_ENABLED = "SOURCE_ENABLED"


@dataclass(frozen=True)
class SourceHealth:
    source_id: str
    state: HealthState = HealthState.HEALTHY
    consecutive_failures: int = 0
    last_started_at: datetime | None = None
    last_finished_at: datetime | None = None
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_failure_category: ErrorCategory | None = None
    next_allowed_at: datetime | None = None
    disabled_reason: DisabledReason | None = None
    state_changed_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class Transition:
    health: SourceHealth
    events: tuple[SystemEvent, ...] = ()


def _aware(now: datetime) -> datetime:
    if now.utcoffset() is None:
        raise ValueError("naive datetime: health timestamps must carry a timezone")
    return now


def _moved(
    health: SourceHealth, state: HealthState, now: datetime, **changes: object
) -> SourceHealth:
    changed_at = now if state is not health.state else health.state_changed_at
    return replace(health, state=state, state_changed_at=changed_at, updated_at=now, **changes)  # type: ignore[arg-type]


def record_start(health: SourceHealth, now: datetime) -> SourceHealth:
    now = _aware(now)
    return replace(health, last_started_at=now, updated_at=now)


def record_outcome(
    health: SourceHealth, outcome: RunOutcome, category: ErrorCategory | None, now: datetime
) -> Transition:
    now = _aware(now)
    if outcome is RunOutcome.SKIPPED_DISABLED:
        return Transition(health)
    if outcome is RunOutcome.ABORTED_SHUTDOWN:  # not a failure, not "interrupted"
        return Transition(replace(health, last_finished_at=now, updated_at=now))
    if outcome is RunOutcome.SUCCEEDED:
        return _succeeded(health, now)
    if category is None:
        raise ValueError("a FAILED outcome needs an error category")
    return _failed(health, category, now)


def _succeeded(health: SourceHealth, now: datetime) -> Transition:
    disabled = health.state is HealthState.DISABLED
    state = HealthState.DISABLED if disabled else HealthState.HEALTHY
    recovered = health.state in (HealthState.DEGRADED, HealthState.FAILED)
    updated = _moved(
        health,
        state,
        now,
        consecutive_failures=0,
        last_finished_at=now,
        last_success_at=now,
        next_allowed_at=None,
    )
    return Transition(updated, (SystemEvent.SOURCE_RECOVERED,) if recovered else ())


def _failed(health: SourceHealth, category: ErrorCategory, now: datetime) -> Transition:
    failures = health.consecutive_failures + 1
    changes: dict[str, object] = {
        "consecutive_failures": failures,
        "last_finished_at": now,
        "last_failure_at": now,
        "last_failure_category": category,
    }
    if health.state is HealthState.DISABLED:  # a run raced with `disable`
        return Transition(_moved(health, HealthState.DISABLED, now, **changes))
    blocked_twice = (
        category is ErrorCategory.ACCESS_BLOCKED
        and health.consecutive_failures >= 1
        and health.last_failure_category is ErrorCategory.ACCESS_BLOCKED
    )
    if blocked_twice:
        changes["disabled_reason"] = DisabledReason.ACCESS_BLOCKED
        disabled = _moved(health, HealthState.DISABLED, now, **changes)
        return Transition(disabled, (SystemEvent.SOURCE_DISABLED,))
    if failures < FAILING_THRESHOLD:
        events = (SystemEvent.SOURCE_DEGRADED,) if health.state is HealthState.HEALTHY else ()
        return Transition(_moved(health, HealthState.DEGRADED, now, **changes), events)
    events = (SystemEvent.ADAPTER_FAILING,) if failures % FAILING_THRESHOLD == 0 else ()
    return Transition(_moved(health, HealthState.FAILED, now, **changes), events)


def disable(health: SourceHealth, reason: DisabledReason, now: datetime) -> Transition:
    now = _aware(now)
    if health.state is HealthState.DISABLED:
        return Transition(health)
    disabled = _moved(health, HealthState.DISABLED, now, disabled_reason=reason)
    return Transition(disabled, (SystemEvent.SOURCE_DISABLED,))


def enable(health: SourceHealth, now: datetime) -> Transition:
    now = _aware(now)
    if health.state is not HealthState.DISABLED:
        return Transition(replace(health, next_allowed_at=None, updated_at=now))
    enabled = _moved(
        health,
        HealthState.HEALTHY,
        now,
        consecutive_failures=0,
        disabled_reason=None,
        next_allowed_at=None,
    )
    return Transition(enabled, (SystemEvent.SOURCE_ENABLED,))
