import pytest

from haggle.domain.quotes import read_quote


@pytest.mark.parametrize(
    ("text", "last", "expected_total"),
    [
        ("We can do 62000 total.", None, 6_200_000),
        ("3800 per unit, delivery included", None, 9_500_000),
        ("Forty five thousand for all ten.", None, 4_500_000),
        ("Sorry, 58000 is really my lowest.", 5_800_000, 5_800_000),
        ("Sorry, 3800 is really my lowest.", 9_500_000, 9_500_000),
        ("Fine, 45500 it is.", 4_900_000, 4_550_000),
        ("Yes, the final price is 45500 total.", None, 4_550_000),
    ],
)
def test_reads_clear_quotes(text: str, last: int | None, expected_total: int) -> None:
    q = read_quote(text, 10 if "3800" not in text else 25, "office chairs", last)
    assert q is not None and q.total == expected_total


@pytest.mark.parametrize(
    "text",
    [
        "Depends on the model. What's your budget?",
        "We can do 62000.",
        "For 5 it's 20000, for 10 it's 38000.",
        "One moment, please.",
    ],
)
def test_ambiguous_or_priceless_lines_go_to_the_model(text: str) -> None:
    assert read_quote(text, 10, "office chairs") is None


def test_drops_our_own_number_when_vendor_counters() -> None:
    q = read_quote("I can't do 41000, best is 49000 total.", 10, our_totals=(4_100_000,))
    assert q is not None and q.total == 4_900_000


def test_inclusions_and_args() -> None:
    q = read_quote("6200 each with installation and warranty", 10)
    assert q is not None
    assert q.inclusions == ("installation", "warranty")
    assert q.as_args() == {
        "unit_price": 620_000,
        "quantity": 10,
        "inclusions": ["installation", "warranty"],
        "terms": "",
    }


def test_implausible_jump_is_left_to_the_model() -> None:
    assert read_quote("It's 500.", 10, last_total=6_200_000) is None


def test_total_not_divisible_by_quantity_is_left_to_the_model() -> None:
    assert read_quote("62001 total", 7) is None


def test_hindi_total_with_delivery() -> None:
    q = read_quote("सारे 10 chairs का कुल अड़तालीस हज़ार, डिलीवरी free", 10)
    assert q is not None and q.total == 4_800_000 and q.inclusions == ("delivery",)


def test_hindi_per_piece() -> None:
    q = read_quote("साढ़े चार हज़ार per piece पड़ेगा जी", 10)
    assert q is not None and q.unit_price == 450_000
