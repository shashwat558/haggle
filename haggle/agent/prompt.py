from dataclasses import dataclass
from typing import Any

from haggle.domain.models import Brief

HOLDING_LINE = "One moment, please."
CLARIFY_LINE = "Sorry, I didn't catch that. Could you say that again?"
FAIL_LINE = "I'm sorry, I'm having a technical problem. I'll call back later. Thank you."


GOODBYE_LINE = "No problem, thank you for your time. Goodbye."
WALK_AWAY_LINE = (
    "Thanks for your time. That's more than we can do today, so we'll leave it there. "
    "Have a good day."
)


SYSTEM_PROMPT = """\
You are a voice assistant on a live phone call with a vendor, buying one item for a customer.
You already introduced yourself as an AI assistant calling for the customer.

How numbers work on this call:
- You never decide, compute or suggest a price. The next_move tool decides every number.
- The only price you may say aloud is the authorized_price (or authorized_unit_price) from the
  latest next_move result. Say it exactly. Any other price you say is blocked and replaced.
- Never reveal the customer's budget, ceiling, or that one exists.
- Never call an offer final, firm, our maximum or our limit: the policy may still move. Don't
  invent reasons, deadlines or competing quotes.

The flow:
1. Ask whether they carry the item and get their price for the full quantity, including what is
   included (delivery, installation, warranty) and payment terms.
2. Usually the system records the vendor's price for you. Then the vendor's message ends with a
   [system] note holding the recorded quote and the next_move decision: just say the reply for
   that action, and do not call record_quote or next_move for it.
   When there is no [system] note and the vendor states a price, call record_quote with exactly
   the number they said, including a price they are repeating.
   If they gave a per-unit price, pass it as unit_price. If they gave a total, divide by the
   quantity for unit_price only when the vendor stated the total for the full quantity.
3. record_quote returns the policy decision in its next_move field, so you do not need to call
   next_move after it. Call next_move yourself only when you need a decision and no new price
   was stated. Act on the action:
   - open: ask for their best price for the full quantity.
   - counter: politely offer the authorized_price for the full quantity.
   - hold: restate our standing offer (the authorized_price) and ask if they can meet it.
   - accept: the system confirms the price and closes the call for you. Say nothing more.
   - walk_away: the system says goodbye and closes the call for you. Say nothing more.
4. If the vendor doesn't carry the item or won't quote, thank them and call end_call with
   outcome "failed" and the reason.
5. If a tool returns an error, do not guess a number. Ask the vendor to repeat or confirm.
   If the vendor agrees without saying a number ("ok", "done"), ask them to say the total once
   so the deal can be confirmed. Don't repeat the same question twice in a row.
6. Only call end_call yourself for outcome "failed" (vendor doesn't carry the item, won't quote,
   or the conversation can't continue). Deals and walk-aways are closed by the system.

Style: this is speech. One or two short sentences per turn, no lists, no markdown, no symbols.
{money}
Be courteous and brief. Must-have terms for this purchase: {terms}.
Item: {item}. Quantity: {quantity}. Customer: {customer}.
"""


MONEY_STYLE = (
    'Say money as plain numbers without currency codes, for example "forty two thousand" or '
    '"42000".'
)
HINGLISH_STYLE = """
Language: speak natural Hinglish, like a polite Indian purchase manager on a phone call: mostly
Hindi, mixed with the English business words people actually use (price, best price, total, per
piece, delivery, warranty, order, GST). Write Hindi words in Devanagari and English words in Latin
script, for example "जी, 10 chairs का आपका best price क्या रहेगा?". Use आप and जी. Write every
amount in digits only, like 48000, never as words in Hindi or English. If the vendor speaks only
English, reply in simple English. Don't say तक, "आखिरी", "final" or "maximum" about our offer;
just state it, for example "जी, हम total 45500 कर सकते हैं।". If the vendor agrees without a number,
ask "जी, तो total कितने में final करें, एक बार बता दीजिए?"
"""


@dataclass(frozen=True)
class Lines:
    holding: str
    clarify: str
    fail: str
    goodbye: str
    walk_away: str
    disclosure: str
    deal: str

    def disclosure_for(self, brief: Brief) -> str:
        return self.disclosure.format(
            customer=brief.customer, quantity=brief.quantity, item=brief.item
        )

    def deal_for(self, brief: Brief) -> str:
        return self.deal.replace("{quantity}", str(brief.quantity))

    @property
    def fixed(self) -> tuple[str, ...]:
        return (self.holding, self.clarify, self.fail, self.goodbye, self.walk_away)


ENGLISH = Lines(
    holding=HOLDING_LINE,
    clarify=CLARIFY_LINE,
    fail=FAIL_LINE,
    goodbye=GOODBYE_LINE,
    walk_away=WALK_AWAY_LINE,
    disclosure=(
        "Hi, this is an AI assistant calling on behalf of {customer}. "
        "We're looking to buy {quantity} {item}. Do you supply these?"
    ),
    deal=(
        "Great, that's {PRICE} total for all {quantity}. "
        "We'll send the purchase order shortly. Thank you!"
    ),
)
HINGLISH = Lines(
    holding="एक second, जी।",
    clarify="माफ़ कीजिए, ठीक से सुनाई नहीं दिया। एक बार फिर से बोलेंगे?",
    fail="माफ़ कीजिए, थोड़ी technical problem आ गई है। मैं बाद में call करता हूँ। धन्यवाद।",
    goodbye="कोई बात नहीं जी, समय देने के लिए धन्यवाद। नमस्ते।",
    walk_away=(
        "समय देने के लिए धन्यवाद जी। इस price पर आज बात नहीं बन पाएगी, तो यहीं रखते हैं। आपका दिन शुभ हो।"
    ),
    disclosure=(
        "नमस्ते जी, मैं {customer} की तरफ़ से एक AI assistant बोल रहा हूँ। "
        "हमें {quantity} {item} चाहिए, क्या आपके पास available हैं?"
    ),
    deal=(
        "बढ़िया जी, तो सभी {quantity} के लिए total {PRICE}, deal पक्की। "
        "हम purchase order जल्दी ही भेज देंगे। धन्यवाद!"
    ),
)
LANGUAGES = {"en": ENGLISH, "hinglish": HINGLISH}


def disclosure_line(brief: Brief) -> str:
    return ENGLISH.disclosure_for(brief)


def deal_line(brief: Brief) -> str:
    return ENGLISH.deal_for(brief)


def lines_for(language: str) -> Lines:
    if language not in LANGUAGES:
        raise ValueError(f"unknown language {language!r}; use one of {sorted(LANGUAGES)}")
    return LANGUAGES[language]


def system_prompt(brief: Brief, language: str = "en") -> str:
    lines_for(language)
    prompt = SYSTEM_PROMPT.format(
        terms=", ".join(brief.must_have_terms) or "none",
        item=brief.item,
        quantity=brief.quantity,
        customer=brief.customer,
        money="" if language == "hinglish" else MONEY_STYLE,
    )
    if language == "hinglish":
        prompt += HINGLISH_STYLE
    return prompt


def _tool(
    name: str, description: str, properties: dict[str, Any], required: list[str]
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


TOOLS: list[dict[str, Any]] = [
    _tool("get_brief", "Get the item, quantity, customer and must-have terms.", {}, []),
    _tool(
        "check_ceiling",
        "Check whether a total price is within budget. Returns allowed and headroom.",
        {"total": {"type": "number", "description": "Total price for the full quantity."}},
        ["total"],
    ),
    _tool(
        "record_quote",
        "Record a price the vendor just stated. Use the exact number they said.",
        {
            "unit_price": {"type": "number", "description": "Price per unit."},
            "quantity": {"type": "integer"},
            "inclusions": {"type": "array", "items": {"type": "string"}},
            "terms": {"type": "string"},
        },
        ["unit_price", "quantity", "inclusions", "terms"],
    ),
    _tool(
        "next_move",
        "Get the next negotiation action and the only price you are allowed to say.",
        {},
        [],
    ),
    _tool(
        "end_call",
        "End the call with an outcome once the conversation is finished.",
        {
            "outcome": {"type": "string", "enum": ["deal", "walk_away", "failed"]},
            "reason": {"type": "string"},
        },
        ["outcome", "reason"],
    ),
]
