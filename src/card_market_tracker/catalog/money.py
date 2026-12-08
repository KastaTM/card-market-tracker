"""Money as `Decimal` plus an ISO 4217 currency (context §5.7, ADR-0003)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

# ISO 4217 minor-unit digits. An unlisted currency is rejected rather than assumed
# to have two decimals; add it here when a source needs it.
MINOR_UNIT_DIGITS = {"EUR": 2, "USD": 2, "GBP": 2, "CHF": 2, "JPY": 0}

_MAX_MINOR_UNITS = 2**63 - 1  # SQLite INTEGER


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal):
            raise TypeError("money amounts must be Decimal, never float")
        if self.currency not in MINOR_UNIT_DIGITS:
            raise ValueError(f"unsupported currency: {self.currency!r}")
        self.to_minor_units()

    def to_minor_units(self) -> int:
        """Exact conversion: an amount the currency cannot express is an error."""
        digits = MINOR_UNIT_DIGITS[self.currency]
        # `adjusted` bounds the magnitude before building a potentially huge integer.
        if not self.amount.is_finite() or self.amount.adjusted() > 18:
            raise ValueError(f"amount out of range: {self.amount}")
        factor: int = 10**digits
        scaled = Fraction(self.amount) * factor  # no decimal context, no rounding
        if scaled.denominator != 1:
            raise ValueError(f"{self.currency} has {digits} decimals: {self.amount}")
        if abs(scaled.numerator) > _MAX_MINOR_UNITS:
            raise ValueError(f"amount out of range: {self.amount}")
        return scaled.numerator

    @classmethod
    def from_minor_units(cls, minor_units: int, currency: str) -> Money:
        if currency not in MINOR_UNIT_DIGITS:
            raise ValueError(f"unsupported currency: {currency!r}")
        return cls(Decimal(minor_units).scaleb(-MINOR_UNIT_DIGITS[currency]), currency)
