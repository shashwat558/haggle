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
HINDI_TEXT = (
    "एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह "
    "पंद्रह सोलह सत्रह अठारह उन्नीस बीस इक्कीस बाईस तेईस चौबीस "
    "पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस "
    "चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस "
    "बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस "
    "उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन "
    "अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ "
    "अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर "
    "छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी बयासी तिरासी "
    "चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे "
    "बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे "
    "निन्यानवे "
)
HINDI_WORDS = HINDI_TEXT.split()
DEVANAGARI_VARIANTS = {"छः": 6, "छे": 6, "छै": 6, "डेढ़": 1.5, "ढाई": 2.5}
DEVANAGARI_SCALES = {"सौ": 100, "हज़ार": 1_000, "हजार": 1_000, "लाख": 100_000, "करोड़": 10_000_000}
DEVANAGARI_MODIFIERS = {"साढ़े": 0.5, "सवा": 0.25, "पौने": -0.25}
ROMAN_HINDI = {
    "ek": 1,
    "do": 2,
    "teen": 3,
    "tin": 3,
    "char": 4,
    "chaar": 4,
    "paanch": 5,
    "panch": 5,
    "chhe": 6,
    "chhah": 6,
    "che": 6,
    "saat": 7,
    "aath": 8,
    "nau": 9,
    "das": 10,
    "gyarah": 11,
    "barah": 12,
    "baarah": 12,
    "pandrah": 15,
    "bees": 20,
    "bis": 20,
    "pachees": 25,
    "pachchis": 25,
    "pachchees": 25,
    "tees": 30,
    "tis": 30,
    "paintis": 35,
    "chalis": 40,
    "chaalis": 40,
    "chalees": 40,
    "paintalis": 45,
    "pachas": 50,
    "pachaas": 50,
    "pachpan": 55,
    "saath": 60,
    "sath": 60,
    "painsath": 65,
    "sattar": 70,
    "pachattar": 75,
    "pachhattar": 75,
    "assi": 80,
    "pachasi": 85,
    "nabbe": 90,
    "pachanve": 95,
    "dedh": 1.5,
    "dhai": 2.5,
    "dhaai": 2.5,
}
ROMAN_SCALES = {
    "hazaar": 1_000,
    "hazar": 1_000,
    "hajar": 1_000,
    "hajaar": 1_000,
    "sau": 100,
    "karod": 10_000_000,
    "karor": 10_000_000,
}
ROMAN_MODIFIERS = {
    "saadhe": 0.5,
    "sadhe": 0.5,
    "saade": 0.5,
    "sade": 0.5,
    "sava": 0.25,
    "savaa": 0.25,
    "paune": -0.25,
}
SIGNS = str.maketrans("", "", "\u093c\u0901\u0902")
DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def _norm(word: str) -> str:
    return word.translate(SIGNS)


HINDI_UNITS = {_norm(w): Decimal(i) for i, w in enumerate(HINDI_WORDS, 1)} | {
    _norm(w): Decimal(str(v)) for w, v in DEVANAGARI_VARIANTS.items()
}
HINDI_SCALES = {_norm(w): v for w, v in DEVANAGARI_SCALES.items()}
MODIFIERS = {_norm(w): Decimal(str(v)) for w, v in DEVANAGARI_MODIFIERS.items()} | {
    w: Decimal(str(v)) for w, v in ROMAN_MODIFIERS.items()
}
ROMAN_UNITS = {w: Decimal(str(v)) for w, v in ROMAN_HINDI.items()}
SCALES |= ROMAN_SCALES | HINDI_SCALES
NUMERAL = r"\d[\d,]*(?:\.\d+)?"
TOKEN = re.compile(rf"{NUMERAL}|[a-z]+|[\u0900-\u0963\u0970-\u097f]+", re.IGNORECASE)


def _numeral(token: str) -> Decimal | None:
    if not token[0].isdigit():
        return None
    try:
        return Decimal(token.replace(",", ""))
    except InvalidOperation:
        return None


def extract_numbers(text: str) -> list[Decimal]:
    text = text.translate(DIGITS).replace("-", " ")
    tokens = [_norm(t.lower()) for t in TOKEN.findall(text)]
    out: list[Decimal] = []
    total = Decimal(0)
    current = Decimal(0)
    active = False
    word_seen = False
    scaled = False
    digits = False
    adjust = Decimal(0)

    def scale_follows(i: int) -> bool:
        return i < len(tokens) and tokens[i] in SCALES

    def flush() -> None:
        nonlocal total, current, active, word_seen, scaled, digits, adjust
        value = total + current
        if active and (digits or scaled or value >= 20):
            out.append(value)
        total, current = Decimal(0), Decimal(0)
        active = word_seen = scaled = digits = False
        adjust = Decimal(0)

    for i, tok in enumerate(tokens):
        num = _numeral(tok)
        if num is not None:
            if active and not (current == 0 and total == 0):
                flush()
            current = num + adjust
            adjust = Decimal(0)
            active = True
            digits = True
            continue
        if tok in MODIFIERS and (tok not in ROMAN_MODIFIERS or scale_follows(i + 2)):
            if active and (current or total):
                flush()
            adjust = MODIFIERS[tok]
            if scale_follows(i + 1):
                current = 1 + adjust
                adjust = Decimal(0)
                active = word_seen = True
            continue
        hindi = HINDI_UNITS.get(tok)
        if hindi is None and tok in ROMAN_UNITS and scale_follows(i + 1):
            hindi = ROMAN_UNITS[tok]
        if hindi is not None:
            if active and not word_seen:
                flush()
            if active and current:
                flush()
            current += hindi + adjust
            adjust = Decimal(0)
            active = word_seen = True
            continue
        if tok in HINDI_SCALES and not active:
            current = Decimal(1)
            active = True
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
