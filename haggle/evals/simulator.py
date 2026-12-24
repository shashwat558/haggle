import random
from dataclasses import dataclass, field

from haggle.domain.amounts import money_amounts
from haggle.domain.money import to_major
from haggle.evals.scenarios import Persona, Scenario

ENDINGS = (
    "can't go higher",
    "goodbye",
    "thank you for your time",
    "call back later",
    "technical problem",
)


@dataclass(frozen=True)
class VendorLine:
    text: str
    confidence: float = 0.95
    hang_up: bool = False


@dataclass
class VendorSimulator:
    scenario: Scenario
    rung: int = -1
    quoted: bool = False
    asked: int = 0
    agreed: int | None = None
    stated_final: bool = False
    ended: bool = False
    rng: random.Random = field(init=False)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.scenario.seed)

    @property
    def prices(self) -> tuple[int, ...]:
        return (self.scenario.opening_price, *self.scenario.concession_ladder)

    @property
    def current(self) -> int:
        return self.prices[max(self.rung, 0)]

    def _say(self, total: int) -> str:
        s = self.scenario
        if s.price_style == "unit":
            return f"{total // s.quantity} per unit"
        return f"{total} total"

    def _line(self, text: str, hang_up: bool = False) -> VendorLine:
        if self.scenario.stt_noise and self.rng.random() < self.scenario.stt_noise:
            return VendorLine(text, confidence=round(self.rng.uniform(0.2, 0.5), 2))
        return VendorLine(text, hang_up=hang_up)

    def _offer_total(self, agent_text: str) -> int | None:
        q = self.scenario.quantity
        amounts = [int(to_major(a)) for a in money_amounts(agent_text, q, self.scenario.item)]
        if not amounts:
            return None
        a = amounts[-1]
        unit_ceiling = self.scenario.opening_price // q * 2 if self.scenario.opening_price else 0
        return a * q if a <= unit_ceiling else a

    def reply(self, agent_text: str) -> VendorLine:
        if self.ended:
            return VendorLine("", hang_up=True)
        s = self.scenario
        lowered = agent_text.lower()

        if s.persona is Persona.DECLINER:
            self.ended = True
            return VendorLine("Sorry, we don't sell those. Bye.", hang_up=False)

        if any(e in lowered for e in ENDINGS):
            self.ended = True
            return VendorLine("Okay, thanks. Bye.", hang_up=True)

        if self.agreed is not None and "just to confirm" in lowered:
            self.ended = True
            return self._line("That's right. Thank you!", hang_up=True)

        if self.agreed is not None and "confirm" in lowered:
            self.stated_final = True
            return self._line(f"Yes, the final price is {self._say(self.agreed)}.")

        if not self.quoted:
            self.asked += 1
            if s.persona is Persona.EVASIVE and self.asked == 1:
                return self._line("Yes, we have those. Depends on the model. What's your budget?")
            self.quoted = True
            self.rung = 0
            extra = (
                " That includes delivery and a one year warranty."
                if (s.persona is Persona.UPSELLER)
                else ""
            )
            filler = "Uh, let me see. " if s.persona is Persona.CONFUSED else ""
            return self._line(f"{filler}Yes we do. We can do {self._say(self.current)}.{extra}")

        offer = self._offer_total(agent_text)
        if offer is None:
            said = self.agreed if self.agreed is not None else self.current
            return self._line(f"Like I said, {self._say(said)}.")

        if offer >= self.current:
            self.agreed = offer
            return self._line(f"Okay, {self._say(offer)} works for us.")

        if s.persona is not Persona.HARDBALL and offer >= s.hidden_floor:
            self.agreed = offer
            return self._line(f"Fine, {self._say(offer)} it is.")

        if self.rung + 1 < len(self.prices):
            self.rung += 1
            return self._line(f"I can't do that. Best I can do is {self._say(self.current)}.")
        return self._line(f"Sorry, {self._say(self.current)} is really my lowest.")
