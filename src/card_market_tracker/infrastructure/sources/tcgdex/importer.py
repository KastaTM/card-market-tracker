"""TCGdex catalog import: fetch → contract validation → matching → store.

Per set: every payload (set detail and each card, in every language) is fetched
and validated first; only then is one `BEGIN IMMEDIATE` transaction opened to
apply the whole set, so a network or contract failure writes nothing and the
write lock is held briefly. A failure stops the run; sets already stored stay.

`TcgdexAdapter` (`adapter.py`) runs this importer on the adapter framework
(ADR-0005): one set is one unit, behind the runner's health gates and budgets.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import asdict, dataclass, field
from typing import Protocol

from card_market_tracker.catalog.repositories import UnitOfWork
from card_market_tracker.infrastructure.http import HttpPolicy, SourceClient, SourceRequestError
from card_market_tracker.infrastructure.logging import ErrorCategory
from card_market_tracker.infrastructure.metrics import CATALOG, Histogram
from card_market_tracker.infrastructure.sources.catalog_import import (
    CatalogImportError,
    catalog_counter,
)
from card_market_tracker.infrastructure.sources.tcgdex.contract import (
    Card,
    EmptyResult,
    InvalidPayload,
    SetDetail,
    TcgdexLanguage,
    id_path_segment,
    parse_card,
    parse_set,
    parse_set_list,
)
from card_market_tracker.infrastructure.sources.tcgdex.mapper import (
    SOURCE,
    to_set_record,
    to_single_records,
)
from card_market_tracker.normalization.catalog_service import Applied, CatalogService
from card_market_tracker.normalization.matching import InvalidSetRecord

log = logging.getLogger(__name__)

# `en` first: a new set takes the name of the first language imported (contract v1).
# Never `ja` in P01 (OD-01): set records skip the language check.
LANGUAGES: tuple[TcgdexLanguage, ...] = ("en", "es")
# Series that are not physical cards: TCG Pocket is a digital game (Owner, 2026-12-11).
EXCLUDED_SERIES = frozenset({"tcgp"})
NOT_FOUND = 404


def tcgdex_policy(user_agent: str) -> HttpPolicy:
    """Limits from `docs/sources/tcgdex.md`: ≤ 1 request/s, sequential."""
    return HttpPolicy(
        source=SOURCE,
        base_url="https://api.tcgdex.net/v2",
        user_agent=user_agent,
        timeout_seconds=10.0,
        max_response_bytes=2_000_000,
        min_interval_seconds=1.0,
    )


@dataclass
class ImportCounts:
    sets: int = 0
    fetched: int = 0  # single records fetched and applied (one per card, language, printing)
    linked: int = 0
    created: int = 0
    candidates: int = 0
    rejected: int = 0
    skipped_cards: int = 0  # listed by a set, 404 on fetch
    excluded_sets: int = 0  # in an excluded serie (TCG Pocket)

    def add(self, other: ImportCounts) -> None:
        for name, value in asdict(other).items():
            setattr(self, name, getattr(self, name) + value)


@dataclass
class _SetBatch:
    set_id: str
    details: dict[TcgdexLanguage, SetDetail] = field(default_factory=dict)
    cards: list[tuple[TcgdexLanguage, Card]] = field(default_factory=list)
    skipped_cards: int = 0
    excluded: bool = False


class Getter(Protocol):
    """`SourceClient` or the framework's `BudgetedClient`."""

    def get(self, path: str, params: Mapping[str, str] | None = None) -> bytes: ...


def _no_unit(_name: str) -> AbstractContextManager[None]:
    return nullcontext()


def _no_stop() -> None:
    return None


class TcgdexImporter:
    def __init__(
        self,
        client: Getter | SourceClient,
        uow: UnitOfWork,
        service: CatalogService,
        *,
        languages: tuple[TcgdexLanguage, ...] = LANGUAGES,
    ) -> None:
        self._client = client
        self._uow = uow
        self._service = service
        self._languages = languages

    def run(
        self,
        set_id: str | None = None,
        *,
        unit: Callable[[str], AbstractContextManager[None]] = _no_unit,
        check_stop: Callable[[], None] = _no_stop,
        record_duration: bool = True,
    ) -> ImportCounts:
        """Import one set or every set. On the framework, `unit` and `check_stop` come from
        the run context and the runner records the duration (`record_duration=False`)."""
        started = time.monotonic()
        totals = ImportCounts()
        status = "failed"
        try:
            for current in [set_id] if set_id else self._set_ids():
                with unit(current):
                    check_stop()  # inside the unit: a stop names the set it prevented
                    counts = self._store(self._fetch(current))
                    totals.add(counts)
                    log.info(
                        "catalog.import.set.completed",
                        extra={"source": SOURCE, "set_id": current, "counts": asdict(counts)},
                    )
            status = "ok"
        finally:
            # Per-run counts and duration also when the run stops early (sets
            # already stored stay stored).
            duration = time.monotonic() - started
            histogram = CATALOG["adapter_duration_seconds"]
            if record_duration and isinstance(histogram, Histogram):
                histogram.observe(duration, source=SOURCE)
            log.info(
                "catalog.import.completed" if status == "ok" else "catalog.import.stopped",
                extra={
                    "source": SOURCE,
                    "status": status,
                    "duration_seconds": round(duration, 3),
                    "counts": asdict(totals),
                },
            )
        return totals

    def _get(self, path: str) -> bytes:
        try:
            return self._client.get(path)
        except SourceRequestError as error:
            raise CatalogImportError(error.category, str(error)) from error

    def _set_ids(self) -> list[str]:
        ids: list[str] = []
        for language in self._languages:
            try:
                sets = parse_set_list(self._get(f"/{language}/sets"))
            except (EmptyResult, InvalidPayload) as error:
                raise _contract_error(error) from error
            ids.extend(s.id for s in sets if s.id not in ids)
        return ids

    def _fetch(self, set_id: str) -> _SetBatch:
        batch = _SetBatch(set_id)
        for language in self._languages:
            try:
                body = self._client.get(f"/{language}/sets/{id_path_segment(set_id)}")
            except SourceRequestError as error:
                if error.status == NOT_FOUND:
                    log.info(
                        "catalog.import.set.not_in_language",
                        extra={"source": SOURCE, "set_id": set_id, "language": language},
                    )
                    continue
                raise CatalogImportError(error.category, str(error), set_id=set_id) from error
            try:
                detail = parse_set(body, allow_empty=True)
            except InvalidPayload as error:
                raise _contract_error(error, set_id) from error
            # Order matters: a payload for another set fails before it can be
            # excluded or skipped, so a wrong answer can never hide a real set.
            if detail.id != set_id:
                raise CatalogImportError(
                    ErrorCategory.INVALID_PAYLOAD,
                    f"asked for set {set_id!r}, got {detail.id!r}",
                    set_id=set_id,
                )
            if detail.serie is not None and detail.serie.id in EXCLUDED_SERIES:
                log.info(
                    "catalog.import.set.excluded",
                    extra={"source": SOURCE, "set_id": set_id, "serie": detail.serie.id},
                )
                return _SetBatch(set_id, excluded=True)
            if not detail.cards:  # e.g. an old set TCGdex lists in `es` with no cards
                log.info(
                    "catalog.import.set.empty_in_language",
                    extra={"source": SOURCE, "set_id": set_id, "language": language},
                )
                continue
            if len(detail.cards) != detail.cardCount.total:  # Owner decision: warn only
                log.warning(
                    "catalog.import.set.card_count_mismatch",
                    extra={
                        "source": SOURCE,
                        "set_id": set_id,
                        "language": language,
                        "listed": len(detail.cards),
                        "card_count_total": detail.cardCount.total,
                    },
                )
            batch.details[language] = detail
            for summary in detail.cards:
                card = self._fetch_card(language, summary.id, set_id)
                if card is None:
                    batch.skipped_cards += 1
                else:
                    batch.cards.append((language, card))
        if not batch.details:
            raise CatalogImportError(
                ErrorCategory.EMPTY_RESULT,
                f"set {set_id!r} not found or has no cards in any language",
                set_id=set_id,
            )
        return batch

    def _fetch_card(self, language: TcgdexLanguage, card_id: str, set_id: str) -> Card | None:
        try:
            body = self._client.get(f"/{language}/cards/{id_path_segment(card_id)}")
        except SourceRequestError as error:
            if error.status == NOT_FOUND:
                log.warning(
                    "catalog.import.card.not_found",
                    extra={"source": SOURCE, "set_id": set_id, "card_id": card_id},
                )
                return None
            raise CatalogImportError(error.category, str(error), set_id=set_id) from error
        return self._parse(parse_card, body, set_id)

    @staticmethod
    def _parse[T](parse: Callable[[bytes], T], body: bytes, set_id: str) -> T:
        try:
            return parse(body)
        except (EmptyResult, InvalidPayload) as error:
            raise _contract_error(error, set_id) from error

    def _store(self, batch: _SetBatch) -> ImportCounts:
        if batch.excluded:
            return ImportCounts(excluded_sets=1)
        counts = ImportCounts(sets=1, skipped_cards=batch.skipped_cards)
        processed = catalog_counter("products_processed_total")
        detected = catalog_counter("new_products_detected_total")
        try:
            with self._uow.transaction() as repos:
                for index, (language, detail) in enumerate(batch.details.items()):
                    match_input, attributes = to_set_record(detail, language)
                    # Contract v1: the first language imported names the set, so only
                    # its record updates the set's attributes (Owner, 2026-12-12).
                    self._service.apply_set(
                        repos, match_input, attributes, update_attributes=index == 0
                    )
                for language, card in batch.cards:
                    for record in to_single_records(card, language, batch.set_id):
                        result = self._service.apply_product(
                            repos, record.match_input, record.attributes, record.ingestion_record
                        )
                        counts.fetched += 1
                        if result.applied is Applied.LINKED:
                            counts.linked += 1
                        elif result.applied is Applied.CREATED:
                            counts.created += 1
                        elif result.applied is Applied.CANDIDATE:
                            counts.candidates += 1
                        else:
                            counts.rejected += 1
        except (InvalidSetRecord, InvalidPayload) as error:
            raise CatalogImportError(
                ErrorCategory.INVALID_PAYLOAD, str(error), set_id=batch.set_id
            ) from error
        # Counted after commit, so a rolled-back set adds nothing.
        processed.inc(counts.fetched, source=SOURCE)
        detected.inc(counts.created, source=SOURCE)
        return counts


def _contract_error(
    error: EmptyResult | InvalidPayload, set_id: str | None = None
) -> CatalogImportError:
    category = (
        ErrorCategory.EMPTY_RESULT
        if isinstance(error, EmptyResult)
        else ErrorCategory.INVALID_PAYLOAD
    )
    return CatalogImportError(category, str(error), set_id=set_id)
