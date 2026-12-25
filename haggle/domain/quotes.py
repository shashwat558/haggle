import math
import re
from dataclasses import dataclass

from haggle.domain.amounts import money_amounts

UNIT_CUE = re.compile(
    r"\b(each|apiece|a piece|per\s+(unit|piece|item|pc|one)|a unit|per)\b", re.IGNORECASE
)
TOTAL_CUE = re.compile(
    r"\b(total|in all|for all|altogether|for everything|for the lot|all in|overall|"
    r"for the (whole|full|entire) (order|lot|quantity))\b",
    re.IGNORECASE,
)
HINDI_UNIT_CUE = re.compile(
    r"(प्रति|पर पीस|पीस का|एक का|हर एक|per piece|ek ka|har ek|prati)", re.IGNORECASE
)
HINDI_TOTAL_CUE = re.compile(
    r"(कुल|टोटल|सब मिला|सबका|सब का|सारे|पूरे|kul|sab mila|sabka|saare|poore)", re.IGNORECASE
)
INCLUSIONS = {
    "delivery": re.compile(r"\b(delivery|shipping|free delivery)\b|डिलीवरी", re.IGNORECASE),
    "installation": re.compile(
        r"\b(installation|install|setup)\b|इंस्टॉल|इंस्टाल|फिटिंग", re.IGNORECASE
    ),
    "warranty": re.compile(r"\bwarranty\b|वारंटी|गारंटी", re.IGNORECASE),
    "tax": re.compile(r"\b(gst|tax|taxes)\b|जीएसटी|टैक्स", re.IGNORECASE),
}
MAX_RATIO = 3.0


@dataclass(frozen=True)
class SpokenQuote:
    unit_price: int
    quantity: int
    inclusions: tuple[str, ...]

    @property
    def total(self) -> int:
        return self.unit_price * self.quantity

    def as_args(self) -> dict[str, object]:
        return {
            "unit_price": self.unit_price,
            "quantity": self.quantity,
            "inclusions": list(self.inclusions),
            "terms": "",
        }


def _closest(candidates: list[int], reference: int) -> int | None:
    scored = [(abs(math.log(c / reference)), c) for c in candidates if c > 0]
    if not scored:
        return None
    distance, best = min(scored)
    return best if distance <= math.log(MAX_RATIO) else None


def read_quote(
    text: str,
    quantity: int,
    item: str = "",
    last_total: int | None = None,
    our_totals: tuple[int, ...] = (),
) -> SpokenQuote | None:
    amounts = list(dict.fromkeys(money_amounts(text, quantity, item)))
    if len(amounts) > 1:
        ours = set(our_totals) | {t // quantity for t in our_totals if t % quantity == 0}
        amounts = [a for a in amounts if a not in ours]
    if len(amounts) != 1:
        return None
    amount = amounts[0]
    unit_cue = bool(UNIT_CUE.search(text) or HINDI_UNIT_CUE.search(text))
    total_cue = bool(TOTAL_CUE.search(text) or HINDI_TOTAL_CUE.search(text))
    if unit_cue and not total_cue:
        total = amount * quantity
    elif total_cue and not unit_cue:
        total = amount
    elif last_total is not None:
        picked = _closest([amount, amount * quantity], last_total)
        if picked is None:
            return None
        total = picked
    else:
        return None
    if total % quantity:
        return None
    inclusions = tuple(name for name, rx in INCLUSIONS.items() if rx.search(text))
    return SpokenQuote(unit_price=total // quantity, quantity=quantity, inclusions=inclusions)
