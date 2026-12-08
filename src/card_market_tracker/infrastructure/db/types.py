"""SQLite storage forms for time (ADR-0003): fixed-width UTC text and ISO dates."""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import Dialect, Text
from sqlalchemy.types import TypeDecorator

_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


class UtcDateTime(TypeDecorator[datetime]):
    """`YYYY-MM-DDTHH:MM:SS.ffffffZ`: sorts as text in time order."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> str | None:
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("naive datetime: timestamps must carry a timezone")
        # isoformat pads the year to four digits on every platform; strftime does not.
        return value.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"

    def process_result_value(self, value: str | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)


class IsoDate(TypeDecorator[date]):
    """Calendar date as `YYYY-MM-DD` text, with no time zone."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: date | None, dialect: Dialect) -> str | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            raise ValueError("a calendar date was expected, not a datetime")
        return value.isoformat()

    def process_result_value(self, value: str | None, dialect: Dialect) -> date | None:
        return None if value is None else date.fromisoformat(value)
