from dataclasses import dataclass, field, replace

from haggle.domain.models import Action, Brief, CallState, Outcome, Speaker
from haggle.events.types import (
    Closed,
    Decided,
    Event,
    Marked,
    OfferMade,
    Spoke,
    Started,
    ToolInvoked,
    Transitioned,
    VendorOffered,
)
from haggle.policy import NegotiationState


class InvariantViolation(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code


TRANSITIONS: dict[CallState, frozenset[CallState]] = {
    CallState.DIAL: frozenset({CallState.DISCLOSE, CallState.CLOSE}),
    CallState.DISCLOSE: frozenset({CallState.QUALIFY, CallState.CLOSE}),
    CallState.QUALIFY: frozenset({CallState.OPEN, CallState.CLOSE}),
    CallState.OPEN: frozenset({CallState.NEGOTIATE, CallState.CLOSE}),
    CallState.NEGOTIATE: frozenset({CallState.CONFIRM, CallState.CLOSE}),
    CallState.CONFIRM: frozenset({CallState.NEGOTIATE, CallState.CLOSE}),
    CallState.CLOSE: frozenset(),
}


@dataclass(frozen=True)
class CallSession:
    call_id: str
    vendor_id: str
    brief: Brief
    state: CallState = CallState.DIAL
    disclosed: bool = False
    vendor_offers: tuple[int, ...] = ()
    our_offers: tuple[int, ...] = ()
    last_decision: Decided | None = None
    last_spoken_amount: int | None = None
    last_spoken_seq: int | None = None
    vendor_confirmed: int | None = None
    agent_repeated: int | None = None
    last_quote: VendorOffered | None = None
    outcome: Outcome | None = None
    seq: int = 0
    tool_failures: int = 0
    marks: tuple[tuple[str, int], ...] = field(default_factory=tuple)

    @property
    def negotiation(self) -> NegotiationState:
        return NegotiationState(
            ceiling_total=self.brief.ceiling_total,
            quantity=self.brief.quantity,
            vendor_offers=self.vendor_offers,
            our_offers=self.our_offers,
        )

    @property
    def authorized_price(self) -> int | None:
        return None if self.last_decision is None else self.last_decision.authorized_price

    def speakable_amounts(self) -> frozenset[int]:
        price = self.authorized_price
        if price is None:
            return frozenset()
        amounts = {price}
        if price % self.brief.quantity == 0:
            amounts.add(price // self.brief.quantity)
        return frozenset(amounts)

    def names_total(self, amount: int, total: int) -> bool:
        q = self.brief.quantity
        return amount == total or (total % q == 0 and amount == total // q)


def start(event: Started) -> CallSession:
    return CallSession(call_id=event.call_id, vendor_id=event.vendor_id, brief=event.brief)


def check_transition(session: CallSession, to: CallState) -> None:
    if to not in TRANSITIONS[session.state]:
        raise InvariantViolation("transition", f"{session.state} -> {to} is not allowed")
    if to is CallState.QUALIFY and not session.disclosed:
        raise InvariantViolation("disclosure", "cannot qualify before disclosure")
    if to is CallState.CONFIRM:
        d = session.last_decision
        if d is None or d.action is not Action.ACCEPT or d.authorized_price is None:
            raise InvariantViolation("confirm", "confirm requires an accept decision")
        if d.authorized_price > session.brief.ceiling_total:
            raise InvariantViolation("ceiling", "authorized price above ceiling")


def check_close(session: CallSession, outcome: Outcome) -> None:
    if session.state is CallState.CLOSE:
        raise InvariantViolation("transition", "call already closed")
    if outcome is not Outcome.DEAL:
        return
    if session.state is not CallState.CONFIRM:
        raise InvariantViolation("confirm", "a deal can only close from confirm")
    price = session.authorized_price
    if price is None or session.vendor_confirmed != price or session.agent_repeated != price:
        raise InvariantViolation(
            "confirm", "vendor must state the final number and the agent must repeat it"
        )
    quote = session.last_quote
    if quote is None or quote.total != price:
        raise InvariantViolation("quote_match", "recorded quote does not equal the agreed total")
    last = session.last_spoken_amount
    if last is None or not session.names_total(last, quote.total):
        raise InvariantViolation("quote_match", "recorded quote does not equal last number spoken")


def check_spoke(session: CallSession, event: Spoke) -> None:
    if event.speaker is not Speaker.AGENT or not event.amounts:
        return
    if not session.disclosed:
        raise InvariantViolation("disclosure", "price spoken before disclosure")
    allowed = session.speakable_amounts()
    bad = [a for a in event.amounts if a not in allowed]
    if bad:
        raise InvariantViolation(
            "unauthorized_price", f"agent spoke {bad}, allowed {sorted(allowed)}"
        )


def apply(session: CallSession, event: Event) -> CallSession:
    match event:
        case Started():
            raise InvariantViolation("transition", "call already started")
        case Transitioned(to=to):
            check_transition(session, to)
            changes: dict[str, object] = {"state": to}
            if to is CallState.CONFIRM:
                price = session.authorized_price
                quote = session.last_quote
                stated = price if quote is not None and quote.total == price else None
                changes |= {"vendor_confirmed": stated, "agent_repeated": None}
            return replace(session, **changes)  # type: ignore[arg-type]
        case Spoke():
            check_spoke(session, event)
            s = replace(session, seq=max(session.seq, event.seq))
            if event.disclosure and event.speaker is Speaker.AGENT:
                s = replace(s, disclosed=True)
            if event.amounts:
                s = replace(s, last_spoken_amount=event.amounts[-1], last_spoken_seq=event.seq)
                if s.state is CallState.CONFIRM and s.authorized_price is not None:
                    hits = [a for a in event.amounts if s.names_total(a, s.authorized_price)]
                    if hits and event.speaker is Speaker.VENDOR:
                        s = replace(s, vendor_confirmed=s.authorized_price)
                    if hits and event.speaker is Speaker.AGENT and s.vendor_confirmed is not None:
                        s = replace(s, agent_repeated=s.authorized_price)
            return s
        case Decided():
            return replace(session, last_decision=event, seq=max(session.seq, event.seq))
        case OfferMade(total=total):
            if total != session.authorized_price:
                raise InvariantViolation("unauthorized_price", "offer differs from authorized")
            if session.our_offers and session.our_offers[-1] == total:
                return session
            return replace(session, our_offers=(*session.our_offers, total))
        case VendorOffered():
            return replace(
                session, vendor_offers=(*session.vendor_offers, event.total), last_quote=event
            )
        case ToolInvoked(ok=ok):
            return replace(session, tool_failures=0 if ok else session.tool_failures + 1)
        case Marked(name=name, ms=ms):
            return replace(session, marks=(*session.marks, (name, ms)))
        case Closed(outcome=outcome):
            check_close(session, outcome)
            return replace(session, state=CallState.CLOSE, outcome=outcome)
    raise AssertionError(f"unhandled event {event!r}")


def fold(events: list[Event]) -> CallSession:
    if not events or not isinstance(events[0], Started):
        raise InvariantViolation("transition", "stream must begin with started")
    session = start(events[0])
    for event in events[1:]:
        session = apply(session, event)
    return session
