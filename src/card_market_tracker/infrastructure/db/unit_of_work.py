"""SQLAlchemy unit of work for catalog and observations: one session, one transaction."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from card_market_tracker.catalog.repositories import UnitOfWork
from card_market_tracker.infrastructure.db.engine import IMMEDIATE
from card_market_tracker.infrastructure.db.observations import SqlObservationRepository
from card_market_tracker.infrastructure.db.repositories import (
    SqlCandidateProductRepository,
    SqlCardSetRepository,
    SqlExternalIdMappingRepository,
    SqlGameRepository,
    SqlProductRepository,
    SqlUnitStateRepository,
)
from card_market_tracker.infrastructure.db.write_lock import write_lock
from card_market_tracker.observations.store import MarketRepositories, MarketUnitOfWork


def sql_repositories(session: Session) -> MarketRepositories:
    return MarketRepositories(
        games=SqlGameRepository(session),
        sets=SqlCardSetRepository(session),
        products=SqlProductRepository(session),
        mappings=SqlExternalIdMappingRepository(session),
        candidates=SqlCandidateProductRepository(session),
        unit_state=SqlUnitStateRepository(session),
        observations=SqlObservationRepository(session),
    )


def read_unit_state(engine: Engine, source: str) -> dict[str, str]:
    """Unit key -> fingerprint of a source, without the write lock."""
    with Session(engine) as session:
        return SqlUnitStateRepository(session).fingerprints(source)


class SqlUnitOfWork:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def transaction(self) -> Iterator[MarketRepositories]:
        """Commit when the block ends, roll back if it raises.

        `BEGIN IMMEDIATE`: matching reads before it writes, so the transaction
        takes the write lock first (ADR-0002, single writer).
        """
        with (
            write_lock(),  # ADR-0006: one writer at a time inside the process
            Session(self._engine.execution_options(**IMMEDIATE)) as session,
            session.begin(),
        ):
            yield sql_repositories(session)


if TYPE_CHECKING:

    def _implements_protocols(engine: Engine) -> None:
        _catalog: UnitOfWork = SqlUnitOfWork(engine)
        _market: MarketUnitOfWork = SqlUnitOfWork(engine)
