"""Decimal money helpers. Binary floats are rejected, never converted."""
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

PRECISION = {"USD": 2, "ZWG": 2, "ZAR": 2}


class MoneyError(ValueError):
    pass


def quantum(currency: str) -> Decimal:
    if currency not in PRECISION:
        raise MoneyError(f"unsupported currency {currency!r}")
    return Decimal(1).scaleb(-PRECISION[currency])


def round_money(value: Decimal, currency: str) -> Decimal:
    if isinstance(value, float):
        raise TypeError("float is not permitted for money")
    return value.quantize(quantum(currency), rounding=ROUND_HALF_EVEN)


def parse_amount(text: str, currency: str, signed: bool = False) -> Decimal:
    """Parse a source amount. Excess precision is an error, not silently rounded."""
    try:
        value = Decimal(text.strip())
    except (InvalidOperation, AttributeError):
        raise MoneyError(f"invalid amount {text!r}") from None
    if not value.is_finite() or (value <= 0 and not signed):
        raise MoneyError(f"amount must be a positive number, got {text!r}")
    if value.adjusted() > 13:
        raise MoneyError(f"amount out of range {text!r}")
    if value != round_money(value, currency):
        raise MoneyError(f"{text!r} exceeds {currency} precision")
    return round_money(value, currency)
