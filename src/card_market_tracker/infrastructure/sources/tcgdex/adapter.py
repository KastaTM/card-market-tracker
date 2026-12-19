"""TCGdex catalog import on the adapter framework (ADR-0005, P02 AC-08, closes TD-010/TD-013).

One set is one unit; `delta=True` is the scheduled resync, which skips unchanged
sets (TD-015). The policy is `stop`, as in P01: the first failed set ends the
run, and sets already stored stay. The runner gates on health, wraps the client in
the run's budgets and retries, records health and metrics, and never raises.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import cast

from card_market_tracker.catalog.repositories import UnitOfWork
from card_market_tracker.infrastructure.sources.framework import (
    RunContext,
    RunResult,
    UnitFailurePolicy,
)
from card_market_tracker.infrastructure.sources.tcgdex.contract import TcgdexLanguage
from card_market_tracker.infrastructure.sources.tcgdex.importer import (
    LANGUAGES,
    ImportCounts,
    TcgdexImporter,
)
from card_market_tracker.infrastructure.sources.tcgdex.mapper import SOURCE
from card_market_tracker.normalization.catalog_service import CatalogService


class TcgdexAdapter:
    source_id = SOURCE
    on_unit_failure = UnitFailurePolicy.STOP

    def __init__(
        self,
        service: CatalogService,
        *,
        set_id: str | None = None,
        delta: bool = False,
        languages: tuple[TcgdexLanguage, ...] = LANGUAGES,
    ) -> None:
        self._service, self._set_id, self._languages = service, set_id, languages
        self._delta = delta  # the scheduled resync: skip unchanged sets (OD-10, TD-015)
        self.counts = ImportCounts()
        self.current_set: str | None = None  # the set being imported when the run ended
        self.error: BaseException | None = None  # what ended the run, for the CLI's log

    def run(self, ctx: RunContext) -> RunResult:
        if ctx.client is None or ctx.uow is None:
            raise TypeError("the TCGdex adapter needs the run's client and unit of work")
        importer = TcgdexImporter(
            ctx.client, cast(UnitOfWork, ctx.uow), self._service, languages=self._languages
        )

        @contextmanager
        def unit(name: str) -> Iterator[None]:
            self.current_set = name
            with ctx.unit(name):
                try:
                    yield
                except Exception as error:  # the cause, before the framework wraps it
                    self.error = error
                    raise

        ctx.progress = self._result
        try:
            importer.run(
                self._set_id,
                unit=unit,
                check_stop=ctx.check_stop,
                record_duration=False,
                skip_unchanged=self._delta,
                totals=self.counts,
            )
        except Exception as error:
            if self.error is None:  # e.g. the set list, outside any unit
                self.error = error
            raise
        return self._result()

    def _result(self) -> RunResult:
        counts = self.counts
        # A quiet delta skips every set but still read them in the lists (ADR-0005).
        return RunResult(
            items_seen=counts.sets + counts.excluded_sets + counts.skipped_sets,
            units_done=counts.sets + counts.excluded_sets,
            units_skipped=counts.skipped_sets,
            counts=asdict(counts),
        )
