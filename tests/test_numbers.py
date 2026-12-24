from decimal import Decimal

import pytest

from haggle.domain.numbers import extract_numbers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("I can do 4,500 per chair", [4500]),
        ("forty five thousand for all ten", [45000]),
        ("two lakh fifty thousand", [250000]),
        ("Rs 1,20,000 total", [120000]),
        ("45k all in", [45000]),
        ("three hundred and twenty", [320]),
        ("ninety-nine", [99]),
        ("4500.50", [Decimal("4500.50")]),
        ("a thousand", [1000]),
        ("no numbers here, just a chair", []),
        ("10 chairs at 4200 each", [10, 4200]),
    ],
)
def test_extract(text: str, expected: list[int]) -> None:
    assert extract_numbers(text) == [Decimal(e) for e in expected]


@pytest.mark.parametrize("text", ["One moment, please.", "two more questions", "Got it, one sec"])
def test_small_number_words_are_not_prices(text: str) -> None:
    assert extract_numbers(text) == []
