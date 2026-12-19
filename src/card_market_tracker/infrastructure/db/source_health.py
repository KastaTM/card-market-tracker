"""SQLite store for source health (ADR-0005). Each call is its own transaction."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from card_market_tracker.infrastructure.db.engine import IMMEDIATE
from card_market_tracker.infrastructure.db.models import SourceHealthRow
from card_market_tracker.infrastructure.db.write_lock import write_lock
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.sources.health import (
    DisabledReason,
    HealthState,
    SourceHealth,
    Transition,
)

_FIELDS = (
    "last_started_at",
    "last_finished_at",
    "last_success_at",
    "last_failure_at",
    "next_allowed_at",
    "state_changed_at",
)


def _to_health(row: SourceHealthRow) -> SourceHealth:
    return SourceHealth(
        row.source_id,
        state=HealthState(row.state),
        consecutive_failures=row.consecutive_failures,
        last_failure_category=(
            None if row.last_failure_category is None else ErrorCategory(row.last_failure_category)
        ),
        disabled_reason=None
        if row.disabled_reason is None
        else DisabledReason(row.disabled_reason),
        updated_at=row.updated_at,
        **{field: getattr(row, field) for field in _FIELDS},
    )


class SqlSourceHealthStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, source_id: str) -> SourceHealth:
        with Session(self._engine) as session:
            row = session.get(SourceHealthRow, source_id)
            return SourceHealth(source_id) if row is None else _to_health(row)

    def all(self) -> list[SourceHealth]:
        with Session(self._engine) as session:
            rows = session.scalars(select(SourceHealthRow).order_by(SourceHealthRow.source_id))
            return [_to_health(row) for row in rows]

    def save(self, health: SourceHealth) -> None:
        """Insert or replace the source's row (seeding and tests; runs use `update`)."""
        self.update(health.source_id, lambda _before: Transition(health))

    def update(
        self,
        source_id: str,
        change: Callable[..., Transition],
        siblings: tuple[str, ...] = (),
    ) -> tuple[SourceHealth, Transition]:
        """Read, apply `change` and write in one `BEGIN IMMEDIATE` transaction (ADR-0002), so
        no concurrent writer's change is lost between the read and the write. `change` gets
        the source's health and then that of each of `siblings`, read in the same transaction
        and not written. Nothing is written when the health is unchanged. Returns (before,
        transition)."""
        with (
            write_lock(),
            Session(self._engine.execution_options(**IMMEDIATE)) as session,
            session.begin(),
        ):
            row = session.get(SourceHealthRow, source_id)
            before = SourceHealth(source_id) if row is None else _to_health(row)
            others = (session.get(SourceHealthRow, sibling) for sibling in siblings)
            transition = change(
                before,
                *(
                    SourceHealth(sibling) if other is None else _to_health(other)
                    for sibling, other in zip(siblings, others, strict=True)
                ),
            )
            health = transition.health
            if health.source_id != source_id:
                raise ValueError(f"health for {health.source_id!r} written as {source_id!r}")
            if health == before:
                return before, transition
            if health.updated_at is None:
                raise ValueError("a saved health row needs updated_at")
            row = row or SourceHealthRow(source_id=source_id)
            row.state = health.state.value
            row.consecutive_failures = health.consecutive_failures
            row.last_failure_category = (
                None if health.last_failure_category is None else health.last_failure_category.value
            )
            row.disabled_reason = (
                None if health.disabled_reason is None else health.disabled_reason.value
            )
            row.updated_at = health.updated_at
            for field in _FIELDS:
                setattr(row, field, getattr(health, field))
            session.add(row)
        return before, transition
