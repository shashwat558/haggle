import re

MOBILE = re.compile(r"^[6-9]\d{9}$")


INDIAN = re.compile(r"^\+91[2-9]\d{9}$")


def to_e164(raw: str, country_code: str = "91") -> str | None:
    number = _to_e164(raw, country_code)
    if number and number.startswith("+91") and not INDIAN.match(number):
        return None
    return number


def _to_e164(raw: str, country_code: str) -> str | None:
    first = re.split(r"[;,/]", raw)[0]
    plus = first.strip().startswith("+")
    digits = re.sub(r"\D", "", first)
    if plus:
        return f"+{digits}" if 8 <= len(digits) <= 15 else None
    if digits.startswith("00"):
        digits = digits[2:]
        return f"+{digits}" if 8 <= len(digits) <= 15 else None
    if country_code == "91":
        if MOBILE.match(digits):
            return f"+91{digits}"
        if digits.startswith("0") and len(digits) == 11:
            return f"+91{digits[1:]}"
        if digits.startswith("91") and len(digits) == 12:
            return f"+{digits}"
        return None
    if digits.startswith(country_code):
        return f"+{digits}"
    return f"+{country_code}{digits.lstrip('0')}" if len(digits) >= 7 else None
