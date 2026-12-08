"""SQLAlchemy unit of work for the catalog: one session, one transaction."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from card_market_tracker.catalog.repositories import CatalogRepositories, UnitOfWork
from card_market_tracker.infrastructure.db.repositories import (
    SqlCandidateProductRepository,
    SqlCardSetRepository,
    SqlExternalIdMappingRepository,
    SqlGameRepository,
    SqlProductRepository,
)


def sql_repositories(session: Session) -> CatalogRepositories:
    return CatalogRepositories(
        games=SqlGameRepository(session),
        sets=SqlCardSetRepository(session),
        products=SqlProductRepository(session),
        mappings=SqlExternalIdMappingRepository(session),
        candidates=SqlCandidateProductRepository(session),
    )


class SqlUnitOfWork:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def transaction(self) -> Iterator[CatalogRepositories]:
        """Commit when the block ends, roll back if it raises."""
        with Session(self._engine) as session, session.begin():
            yield sql_repositories(session)


if TYPE_CHECKING:

    def _implements_protocol(engine: Engine) -> UnitOfWork:
        return SqlUnitOfWork(engine)
