import re
from decimal import Decimal, InvalidOperation

UNITS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "a": 1,
}
SCALES = {
    "hundred": 100,
    "thousand": 1_000,
    "k": 1_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "million": 1_000_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
}
NUMERAL = r"\d[\d,]*(?:\.\d+)?"
TOKEN = re.compile(rf"{NUMERAL}|[a-z]+", re.IGNORECASE)


def _numeral(token: str) -> Decimal | None:
    if not token[0].isdigit():
        return None
    try:
        return Decimal(token.replace(",", ""))
    except InvalidOperation:
        return None


def extract_numbers(text: str) -> list[Decimal]:
    tokens = [t.lower() for t in TOKEN.findall(text.replace("-", " "))]
    out: list[Decimal] = []
    total = Decimal(0)
    current = Decimal(0)
    active = False
    word_seen = False
    scaled = False
    digits = False

    def flush() -> None:
        nonlocal total, current, active, word_seen, scaled, digits
        value = total + current
        if active and (digits or scaled or value >= 20):
            out.append(value)
        total, current = Decimal(0), Decimal(0)
        active = word_seen = scaled = digits = False

    for i, tok in enumerate(tokens):
        num = _numeral(tok)
        if num is not None:
            if active and not (current == 0 and total == 0):
                flush()
            current = num
            active = True
            digits = True
            continue
        if tok in SCALES and active:
            scale = SCALES[tok]
            scaled = True
            if scale == 100:
                current *= scale
            else:
                total += current * scale
                current = Decimal(0)
            continue
        if tok in UNITS:
            if tok == "a" and not (i + 1 < len(tokens) and tokens[i + 1] in SCALES):
                flush()
                continue
            if active and not word_seen:
                flush()
            current += UNITS[tok]
            active = True
            word_seen = True
            continue
        if tok == "and" and active:
            continue
        if tok in ("point",) and active:
            continue
        flush()
    flush()
    return out


def contains_number(text: str) -> bool:
    return bool(extract_numbers(text))
