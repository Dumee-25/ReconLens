"""Money handling.

All monetary values are stored as integer minor units (cents for USD) together
with an ISO 4217 currency code. Binary floating point is never used.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Number of decimal places for each supported currency.
CURRENCY_EXPONENTS: dict[str, int] = {
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "AUD": 2,
    "CAD": 2,
    "LKR": 2,
    "INR": 2,
    "JPY": 0,
}

_PLAIN_DECIMAL = re.compile(r"^-?\d+(\.\d+)?$")


class MoneyError(ValueError):
    """Raised when a monetary value cannot be parsed safely."""


def currency_exponent(currency: str) -> int:
    try:
        return CURRENCY_EXPONENTS[currency]
    except KeyError:
        raise MoneyError(f"unsupported currency {currency!r}") from None


def parse_currency(raw: str) -> str:
    code = (raw or "").strip().upper()
    currency_exponent(code)
    return code


def parse_decimal(raw: str, *, field: str = "value") -> Decimal:
    """Parse a plain decimal string such as ``12.50``.

    Thousands separators, currency symbols, exponents and NaN/Infinity are
    rejected rather than guessed at.
    """
    text = (raw or "").strip()
    if not _PLAIN_DECIMAL.match(text):
        raise MoneyError(f"{field}: {raw!r} is not a plain decimal number")
    try:
        return Decimal(text)
    except InvalidOperation:  # pragma: no cover - guarded by the regex
        raise MoneyError(f"{field}: {raw!r} is not a plain decimal number") from None


def to_minor(amount: Decimal, currency: str) -> int:
    """Convert a decimal amount to minor units, refusing to drop precision."""
    exponent = currency_exponent(currency)
    scaled = amount.scaleb(exponent)
    if scaled != scaled.to_integral_value():
        raise MoneyError(
            f"{amount} has more than {exponent} decimal places for {currency}"
        )
    return int(scaled)


def parse_money(raw: str, currency: str, *, field: str = "amount") -> int:
    return to_minor(parse_decimal(raw, field=field), currency)


def from_minor(minor: int, currency: str) -> Decimal:
    return Decimal(minor).scaleb(-currency_exponent(currency))


def format_money(minor: int, currency: str) -> str:
    exponent = currency_exponent(currency)
    return f"{currency} {from_minor(minor, currency):,.{exponent}f}"


def extend(quantity: Decimal, unit_price_minor: int) -> int:
    """Quantity times unit price, rounded half-up to a whole minor unit."""
    return int((quantity * unit_price_minor).quantize(Decimal(1), rounding=ROUND_HALF_UP))
