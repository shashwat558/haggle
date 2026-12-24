from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator


def new_id() -> str:
    return uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


class CallState(StrEnum):
    DIAL = "dial"
    DISCLOSE = "disclose"
    QUALIFY = "qualify"
    OPEN = "open"
    NEGOTIATE = "negotiate"
    CONFIRM = "confirm"
    CLOSE = "close"


class Outcome(StrEnum):
    DEAL = "deal"
    WALK_AWAY = "walk_away"
    ABANDONED = "abandoned"
    FAILED = "failed"


class Action(StrEnum):
    OPEN = "open"
    COUNTER = "counter"
    HOLD = "hold"
    ACCEPT = "accept"
    WALK_AWAY = "walk_away"


class Speaker(StrEnum):
    AGENT = "agent"
    VENDOR = "vendor"
    SYSTEM = "system"


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Brief(Frozen):
    id: str = Field(default_factory=new_id)
    customer: str
    item: str
    quantity: PositiveInt
    ceiling_total: PositiveInt
    currency: str = "INR"
    must_have_terms: tuple[str, ...] = ()


class Vendor(Frozen):
    id: str = Field(default_factory=new_id)
    name: str
    phone: str


class Call(Frozen):
    id: str = Field(default_factory=new_id)
    brief_id: str
    vendor_id: str
    state: CallState = CallState.DIAL
    started_at: datetime = Field(default_factory=utcnow)
    ended_at: datetime | None = None
    outcome: Outcome | None = None
    outcome_reason: str | None = None


class Turn(Frozen):
    call_id: str
    seq: NonNegativeInt
    speaker: Speaker
    text: str
    audio_ms: NonNegativeInt = 0
    stt_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class ToolCall(Frozen):
    call_id: str
    seq: NonNegativeInt
    name: str
    args: dict[str, Any]
    result: dict[str, Any]
    latency_ms: NonNegativeInt


class Quote(Frozen):
    id: str = Field(default_factory=new_id)
    call_id: str
    unit_price: PositiveInt
    quantity: PositiveInt
    inclusions: tuple[str, ...] = ()
    total: PositiveInt
    terms: str = ""
    source_turn: NonNegativeInt

    @model_validator(mode="after")
    def _total_matches(self) -> "Quote":
        if self.unit_price * self.quantity != self.total:
            raise ValueError("total must equal unit_price * quantity")
        return self


class Decision(Frozen):
    call_id: str
    turn_seq: NonNegativeInt
    action: Action
    max_concession: NonNegativeInt
    authorized_price: PositiveInt | None
    reason: str
