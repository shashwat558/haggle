import re

from haggle.domain.money import to_minor
from haggle.domain.numbers import extract_numbers


def money_amounts(text: str, quantity: int, item: str = "") -> tuple[int, ...]:
    if item:
        text = re.sub(re.escape(item), " ", text, flags=re.IGNORECASE)
    return tuple(to_minor(n) for n in extract_numbers(text) if n != quantity)
