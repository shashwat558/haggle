from typing import Any

from haggle.domain.models import Brief

HOLDING_LINE = "One moment, please."
CLARIFY_LINE = "Sorry, I didn't catch that. Could you say that again?"
FAIL_LINE = "I'm sorry, I'm having a technical problem. I'll call back later. Thank you."


def disclosure_line(brief: Brief) -> str:
    return (
        f"Hi, this is an AI assistant calling on behalf of {brief.customer}. "
        f"We're looking to buy {brief.quantity} {brief.item}. Do you supply these?"
    )


def deal_line(brief: Brief) -> str:
    return (
        f"Great, that's {{PRICE}} total for all {brief.quantity}. "
        "We'll send the purchase order shortly. Thank you!"
    )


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
6. Only call end_call yourself for outcome "failed" (vendor doesn't carry the item, won't quote,
   or the conversation can't continue). Deals and walk-aways are closed by the system.

Style: this is speech. One or two short sentences per turn, no lists, no markdown, no symbols.
Say money as plain numbers without currency codes, for example "forty two thousand" or "42000".
Be courteous and brief. Must-have terms for this purchase: {terms}.
Item: {item}. Quantity: {quantity}. Customer: {customer}.
"""


def system_prompt(brief: Brief) -> str:
    return SYSTEM_PROMPT.format(
        terms=", ".join(brief.must_have_terms) or "none",
        item=brief.item,
        quantity=brief.quantity,
        customer=brief.customer,
    )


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
