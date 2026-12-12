"""What every catalog importer shares: the error that stops a run, and its metrics."""

from __future__ import annotations

from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.metrics import CATALOG, Counter


class CatalogImportError(Exception):
    def __init__(self, category: ErrorCategory, message: str, *, set_id: str | None = None):
        super().__init__(message)
        self.category = category
        self.set_id = set_id


def catalog_counter(name: str) -> Counter:
    metric = CATALOG[name]
    if not isinstance(metric, Counter):
        raise TypeError(name)
    return metric
