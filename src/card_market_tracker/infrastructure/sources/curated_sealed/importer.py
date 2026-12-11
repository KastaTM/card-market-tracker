"""Curated sealed catalog import: files → contract validation → matching → store.

Every file in the directory is read and validated first; one invalid entry stops
the run before anything is written. Then all entries are applied in one
`BEGIN IMMEDIATE` transaction (the file is small), so a re-run is idempotent and a
failure leaves the catalog as it was.
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from card_market_tracker.catalog.repositories import UnitOfWork
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.metrics import CATALOG, Histogram
from card_market_tracker.infrastructure.sources.catalog_import import (
    CatalogImportError,
    catalog_counter,
)
from card_market_tracker.infrastructure.sources.curated_sealed.contract import (
    EmptyResult,
    InvalidPayload,
    LoadedEntry,
    load_directory,
)
from card_market_tracker.normalization.catalog_service import (
    Applied,
    CatalogService,
    SealedAttributes,
)
from card_market_tracker.normalization.matching import CanonicalSet, SealedMatchInput

SOURCE = "curated-sealed"
log = logging.getLogger(__name__)


@dataclass
class SealedImportCounts:
    fetched: int = 0  # entries read and applied
    linked: int = 0
    created: int = 0
    candidates: int = 0
    rejected: int = 0


def to_match_input(item: LoadedEntry) -> tuple[SealedMatchInput, SealedAttributes]:
    entry = item.entry
    record = SealedMatchInput(
        source=SOURCE,
        external_id=entry.id,
        set_ref=CanonicalSet(entry.set.game, entry.set.print_line, entry.set.code),
        language=(entry.language,),
        product_type=(entry.product_type,),
        region=(entry.region,),
        edition=(entry.edition,),
    )
    attributes = SealedAttributes(
        name=entry.name,
        exclusivity=entry.exclusivity,
        msrp=entry.msrp.to_money() if entry.msrp else None,
        release_date=entry.release_date,
        lifecycle=entry.lifecycle,
    )
    return record, attributes


class CuratedSealedImporter:
    def __init__(self, directory: Path, uow: UnitOfWork, service: CatalogService) -> None:
        self._directory = directory
        self._uow = uow
        self._service = service

    def run(self) -> SealedImportCounts:
        started = time.monotonic()
        counts = SealedImportCounts()
        status = "failed"
        try:
            try:
                entries = load_directory(self._directory)
            except EmptyResult as error:
                raise CatalogImportError(ErrorCategory.EMPTY_RESULT, str(error)) from error
            except InvalidPayload as error:
                raise CatalogImportError(ErrorCategory.INVALID_PAYLOAD, str(error)) from error
            counts = self._store(entries)
            status = "ok"
        finally:
            duration = time.monotonic() - started
            histogram = CATALOG["adapter_duration_seconds"]
            if isinstance(histogram, Histogram):
                histogram.observe(duration, source=SOURCE)
            log.info(
                "catalog.import.completed" if status == "ok" else "catalog.import.stopped",
                extra={
                    "source": SOURCE,
                    "status": status,
                    "duration_seconds": round(duration, 3),
                    "counts": asdict(counts),
                },
            )
        return counts

    def _store(self, entries: list[LoadedEntry]) -> SealedImportCounts:
        counts = SealedImportCounts()
        with self._uow.transaction() as repos:
            for item in entries:
                record, attributes = to_match_input(item)
                result = self._service.apply_product(repos, record, attributes, item.raw)
                counts.fetched += 1
                if result.applied is Applied.LINKED:
                    counts.linked += 1
                elif result.applied is Applied.CREATED:
                    counts.created += 1
                elif result.applied is Applied.CANDIDATE:
                    counts.candidates += 1
                else:
                    counts.rejected += 1
        # Counted after commit, so a rolled-back run adds nothing.
        catalog_counter("products_processed_total").inc(counts.fetched, source=SOURCE)
        catalog_counter("new_products_detected_total").inc(counts.created, source=SOURCE)
        return counts
