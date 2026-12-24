from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from haggle.domain.models import Action, Brief, CallState, Outcome, Speaker


class _Event(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Started(_Event):
    kind: Literal["started"] = "started"
    call_id: str
    vendor_id: str
    brief: Brief


class Transitioned(_Event):
    kind: Literal["transitioned"] = "transitioned"
    to: CallState


class Spoke(_Event):
    kind: Literal["spoke"] = "spoke"
    seq: int
    speaker: Speaker
    text: str
    amounts: tuple[int, ...] = ()
    disclosure: bool = False
    stt_confidence: float | None = None
    audio_ms: int = 0


class Decided(_Event):
    kind: Literal["decided"] = "decided"
    seq: int
    vendor_offers: tuple[int, ...]
    our_offers: tuple[int, ...]
    action: Action
    authorized_price: int | None
    max_concession: int
    reason: str


class OfferMade(_Event):
    kind: Literal["offer_made"] = "offer_made"
    seq: int
    total: int


class VendorOffered(_Event):
    kind: Literal["vendor_offered"] = "vendor_offered"
    seq: int
    unit_price: int
    quantity: int
    total: int
    inclusions: tuple[str, ...] = ()
    terms: str = ""
    quote_id: str


class ToolInvoked(_Event):
    kind: Literal["tool_invoked"] = "tool_invoked"
    seq: int
    name: str
    ok: bool
    latency_ms: int
    error: str | None = None


class Marked(_Event):
    kind: Literal["marked"] = "marked"
    name: str
    ms: int


class Closed(_Event):
    kind: Literal["closed"] = "closed"
    outcome: Outcome
    reason: str


Event = Annotated[
    Started
    | Transitioned
    | Spoke
    | Decided
    | OfferMade
    | VendorOffered
    | ToolInvoked
    | Marked
    | Closed,
    Field(discriminator="kind"),
]
EventAdapter: TypeAdapter[Event] = TypeAdapter(Event)
