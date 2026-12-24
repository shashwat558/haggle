from decimal import ROUND_HALF_UP, Decimal

MINOR_PER_MAJOR = 100


def to_minor(amount: Decimal | int | str) -> int:
    value = Decimal(str(amount)) * MINOR_PER_MAJOR
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def to_major(minor: int) -> Decimal:
    return (Decimal(minor) / MINOR_PER_MAJOR).quantize(Decimal("0.01"))


def format_minor(minor: int, currency: str = "INR") -> str:
    major = to_major(minor)
    text = f"{major:,.0f}" if major == major.to_integral_value() else f"{major:,.2f}"
    return f"{currency} {text}"
