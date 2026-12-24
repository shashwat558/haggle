import json
import re
from dataclasses import dataclass, field
from itertools import count
from typing import Any

from haggle.agent.model import ModelReply, ToolUse
from haggle.domain.models import Brief
from haggle.domain.numbers import extract_numbers

UNIT_WORDS = re.compile(r"\b(each|per|apiece|a piece|per unit|a unit)\b", re.IGNORECASE)


@dataclass
class ScriptedModel:
    brief: Brief
    confirming: bool = False
    authorized: float | None = None
    pending: dict[str, str] = field(default_factory=dict)
    ids: Any = field(default_factory=lambda: count(1))

    async def respond(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelReply:
        last = messages[-1]["content"]
        if isinstance(last, str):
            text, _, note = last.removeprefix("Vendor: ").partition("\n[system] ")
            if note:
                recorded = json.loads(note).get("record_quote", {})
                if "next_move" in recorded:
                    return self._on_move(recorded["next_move"])
            return self._on_vendor(text)
        return self._on_results(last)

    def _reply(
        self, text: str | None = None, tool: tuple[str, dict[str, Any]] | None = None
    ) -> ModelReply:
        content: list[dict[str, Any]] = []
        texts: list[str] = []
        uses: list[ToolUse] = []
        if text:
            content.append({"type": "text", "text": text})
            texts.append(text)
        if tool:
            tid = f"toolu_{next(self.ids)}"
            self.pending[tid] = tool[0]
            content.append({"type": "tool_use", "id": tid, "name": tool[0], "input": tool[1]})
            uses.append(ToolUse(tid, tool[0], tool[1]))
        return ModelReply(
            texts=texts,
            tool_uses=uses,
            content=content,
            stop_reason="tool_use" if tool else "end_turn",
        )

    def _prices(self, text: str) -> list[float]:
        return [float(n) for n in extract_numbers(text) if n != self.brief.quantity]

    def _names_authorized(self, amount: float, text: str) -> bool:
        if self.authorized is None:
            return False
        total = amount * self.brief.quantity if UNIT_WORDS.search(text) else amount
        return abs(total - self.authorized) < 0.005

    def _on_vendor(self, text: str) -> ModelReply:
        lowered = text.lower()
        if any(
            p in lowered for p in ("don't sell", "do not sell", "don't carry", "not interested")
        ):
            return self._reply(
                "No problem, thank you for your time.",
                ("end_call", {"outcome": "failed", "reason": "vendor declined"}),
            )
        prices = self._prices(text)
        if self.confirming and prices and self._names_authorized(prices[-1], text):
            return self._reply(
                "Just to confirm, {PRICE} total.",
                ("end_call", {"outcome": "deal", "reason": "price confirmed"}),
            )
        if prices:
            amount = prices[-1]
            unit = amount if UNIT_WORDS.search(text) else amount / self.brief.quantity
            return self._reply(
                None,
                (
                    "record_quote",
                    {
                        "unit_price": unit,
                        "quantity": self.brief.quantity,
                        "inclusions": [
                            w for w in ("delivery", "installation", "warranty") if w in lowered
                        ],
                        "terms": "",
                    },
                ),
            )
        if self.confirming:
            return self._reply("Could you tell me the final total once more?")
        return self._reply(f"What would be your best total price for all {self.brief.quantity}?")

    def _on_results(self, blocks: list[dict[str, Any]]) -> ModelReply:
        block = blocks[-1]
        name = self.pending.pop(block["tool_use_id"], "")
        data = json.loads(block["content"])
        if block.get("is_error"):
            return self._reply("Sorry, could you repeat that price?")
        if name == "record_quote":
            if "next_move" not in data:
                return self._reply(None, ("next_move", {}))
            name, data = "next_move", data["next_move"]
        if name == "next_move":
            return self._on_move(data)
        if name == "end_call":
            return self._reply("Thank you, goodbye.")
        return self._reply(None)

    def _on_move(self, data: dict[str, Any]) -> ModelReply:
        action = data["action"]
        self.authorized = data.get("authorized_price")
        if action == "open":
            return self._reply(f"What's your best total for all {self.brief.quantity}?")
        if action == "counter":
            return self._reply("Could you do {PRICE} total for the full order?")
        if action == "hold":
            return self._reply("Our offer is {PRICE} total. Can you meet that?")
        if action == "accept":
            self.confirming = True
            return self._reply("That works for us. Could you confirm the final total?")
        return self._reply(
            "Thank you, but we can't go higher today.",
            ("end_call", {"outcome": "walk_away", "reason": data["reason"]}),
        )
