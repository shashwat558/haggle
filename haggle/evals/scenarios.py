import json
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator


class Persona(StrEnum):
    COOPERATIVE = "cooperative"
    HARDBALL = "hardball"
    EVASIVE = "evasive"
    UPSELLER = "upseller"
    CONFUSED = "confused"
    DECLINER = "decliner"


class Scenario(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    persona: Persona
    item: str
    quantity: PositiveInt
    ceiling: PositiveInt
    opening_price: NonNegativeInt
    hidden_floor: NonNegativeInt
    concession_ladder: tuple[PositiveInt, ...] = ()
    price_style: str = Field(default="total", pattern="^(total|unit)$")
    seed: int = 0
    stt_noise: float = Field(default=0.0, ge=0, lt=1)
    expect: str = Field(pattern="^(deal|walk_away|failed)$")

    @model_validator(mode="after")
    def _ladder(self) -> "Scenario":
        if self.persona is Persona.DECLINER:
            return self
        prices = (self.opening_price, *self.concession_ladder)
        if list(prices) != sorted(prices, reverse=True) or len(set(prices)) != len(prices):
            raise ValueError(f"{self.id}: ladder must strictly descend from the opening price")
        if prices[-1] != self.hidden_floor:
            raise ValueError(f"{self.id}: ladder must end at the hidden floor")
        if self.price_style == "unit" and any(p % self.quantity for p in prices):
            raise ValueError(f"{self.id}: unit-style prices must divide by quantity")
        return self


class ScenarioFile(BaseModel):
    version: int
    scenarios: list[Scenario]


def load_scenarios(path: Path) -> list[Scenario]:
    return ScenarioFile.model_validate(json.loads(path.read_text())).scenarios
