from typing import Any

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt

from haggle.domain.models import Action, Brief, CallState, Outcome, Speaker


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolRequest(Strict):
    call_id: str
    seq: NonNegativeInt
    args: dict[str, Any] = Field(default_factory=dict)


class CheckCeilingArgs(Strict):
    total: PositiveInt


class RecordQuoteArgs(Strict):
    unit_price: PositiveInt
    quantity: PositiveInt
    inclusions: list[str] = Field(default_factory=list)
    terms: str = ""


class NextMoveArgs(Strict):
    state: str | None = None


class EndCallArgs(Strict):
    outcome: Outcome
    reason: str


class BriefResult(Strict):
    brief: Brief
    state: CallState
    disclosed: bool


class CheckCeilingResult(Strict):
    allowed: bool
    headroom: int


class RecordQuoteResult(Strict):
    quote_id: str
    total: int
    allowed: bool


class NextMoveResult(Strict):
    action: Action
    max_concession: int
    authorized_price: int | None
    authorized_unit_price: int | None
    reason: str
    state: CallState


class EndCallResult(Strict):
    outcome: Outcome
    state: CallState


class ToolError(Strict):
    code: str
    message: str


class ToolResponse(Strict):
    ok: bool
    result: dict[str, Any] | None = None
    error: ToolError | None = None
    replayed: bool = False


class CreateCall(Strict):
    brief: Brief
    vendor_id: str
    vendor_name: str = ""
    vendor_phone: str = ""
    call_id: str | None = None


class TurnIn(Strict):
    seq: NonNegativeInt
    speaker: Speaker
    text: str
    audio_ms: NonNegativeInt = 0
    stt_confidence: float | None = Field(default=None, ge=0, le=1)
    disclosure: bool = False


class TurnOut(Strict):
    amounts: list[int]
    state: CallState
    authorized_price: int | None


class TransitionIn(Strict):
    to: CallState


class MarkIn(Strict):
    name: str
    ms: NonNegativeInt


class CloseIn(Strict):
    outcome: Outcome
    reason: str
