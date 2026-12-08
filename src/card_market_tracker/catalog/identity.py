"""Normalization of natural-key values (ADR-0003).

The same functions produce stored values and match inputs (ADR-0004), so a
record can never be stored in one form and looked up in another.
"""

from __future__ import annotations

import re

GAME_CODE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# Set codes come from source set IDs, which use dots and hyphens (`sv03.5`, `p-a`).
SET_CODE = re.compile(r"[a-z0-9][a-z0-9._-]*")
EDITION = GAME_CODE
SOURCE_ID = GAME_CODE  # the source's file name in `docs/sources/`
RESERVED_SET_CODE = "misc"

_DIGIT_RUN = re.compile(r"[0-9]+")


def canonical_number(printed_number: str) -> str:
    """Collector number as part of the natural key: `001/165` -> `1`, `TG05` -> `TG5`."""
    number = printed_number.split("/", 1)[0].strip().upper()
    # `|` separates the fields of a candidate's normalized key.
    if not number or "|" in number:
        raise ValueError(f"unusable collector number: {printed_number!r}")
    return _DIGIT_RUN.sub(lambda run: run.group().lstrip("0") or "0", number)


def require_pattern(field: str, value: str, pattern: re.Pattern[str]) -> None:
    if not pattern.fullmatch(value):
        raise ValueError(f"{field} is not in canonical form: {value!r}")
