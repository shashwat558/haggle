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


HINDI_CASES = [
    ("अड़तालीस हज़ार", 48000),
    ("48 हज़ार", 48000),
    ("\u096a\u096e,\u0966\u0966\u0966 रुपये", 48000),
    ("डेढ़ लाख", 150000),
    ("साढ़े चार हज़ार per piece", 4500),
    ("सवा लाख", 125000),
    ("पौने दो लाख", 175000),
    ("ढाई सौ", 250),
    ("पैंसठ हज़ार पाँच सौ", 65500),
    ("pachaas hazaar", 50000),
    ("saadhe chaar hazaar", 4500),
    ("dedh lakh", 150000),
    ("हज़ार रुपये", 1000),
]


def test_hindi_amounts() -> None:
    for text, want in HINDI_CASES:
        assert [int(n) for n in extract_numbers(text)] == [want], text


def test_hindi_words_that_are_not_prices() -> None:
    for text in ("हम ये दो दिन में देंगे", "ke saath delivery", "do you have chairs", "एक मिनट"):
        assert extract_numbers(text) == [], text
