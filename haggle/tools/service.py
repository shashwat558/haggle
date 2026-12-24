import contextlib
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError

from haggle.db.repo import NotFound, Repo
from haggle.domain.amounts import money_amounts
from haggle.domain.models import (
    Action,
    Call,
    CallState,
    Decision,
    Outcome,
    Quote,
    ToolCall,
    Turn,
    Vendor,
)
from haggle.events.log import EventLog
from haggle.events.session import CallSession, InvariantViolation
from haggle.events.types import (
    Closed,
    Decided,
    Marked,
    OfferMade,
    Spoke,
    Started,
    ToolInvoked,
    Transitioned,
    VendorOffered,
)
from haggle.policy import PolicyConfig, check_ceiling, next_move
from haggle.tools.contracts import (
    BriefResult,
    CheckCeilingArgs,
    CheckCeilingResult,
    CreateCall,
    EndCallArgs,
    EndCallResult,
    NextMoveArgs,
    NextMoveResult,
    RecordQuoteArgs,
    RecordQuoteResult,
    ToolError,
    ToolRequest,
    ToolResponse,
    TurnIn,
    TurnOut,
)


class ToolFailure(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


Handler = Callable[[CallSession, int, dict[str, Any]], tuple[BaseModel, CallSession]]

TOOL_NAMES = ("get_brief", "check_ceiling", "record_quote", "next_move", "end_call")


class ToolService:
    def __init__(
        self, repo: Repo, policy: PolicyConfig | None = None, stt_threshold: float = 0.6
    ) -> None:
        self.repo = repo
        self.stt_threshold = stt_threshold
        self.log = EventLog(repo)
        self.policy = policy or PolicyConfig()

    def create_call(self, req: CreateCall) -> Call:
        try:
            self.repo.get_brief(req.brief.id)
        except NotFound:
            self.repo.add_brief(req.brief)
        try:
            self.repo.get_vendor(req.vendor_id)
        except NotFound:
            self.repo.add_vendor(
                Vendor(
                    id=req.vendor_id,
                    name=req.vendor_name or req.vendor_id,
                    phone=req.vendor_phone or "unknown",
                )
            )
        call = Call(
            brief_id=req.brief.id,
            vendor_id=req.vendor_id,
            **({"id": req.call_id} if req.call_id else {}),
        )
        self.repo.add_call(call)
        self.log.begin(Started(call_id=call.id, vendor_id=req.vendor_id, brief=req.brief))
        return call

    def session(self, call_id: str) -> CallSession:
        return self.log.session(call_id)

    def record_turn(self, call_id: str, turn: TurnIn) -> TurnOut:
        s = self.session(call_id)
        unclear = turn.stt_confidence is not None and turn.stt_confidence < self.stt_threshold
        amounts = () if unclear else money_amounts(turn.text, s.brief.quantity, s.brief.item)
        spoke = Spoke(
            seq=turn.seq,
            speaker=turn.speaker,
            text=turn.text,
            amounts=amounts,
            disclosure=turn.disclosure,
            stt_confidence=turn.stt_confidence,
            audio_ms=turn.audio_ms,
        )
        s = self.log.append(call_id, spoke, s)
        d = s.last_decision
        if (
            turn.speaker.value == "agent"
            and d is not None
            and d.action is Action.COUNTER
            and d.authorized_price is not None
            and any(s.names_total(a, d.authorized_price) for a in amounts)
        ):
            s = self.log.append(call_id, OfferMade(seq=turn.seq, total=d.authorized_price), s)
        self.repo.add_turn(
            Turn(
                call_id=call_id,
                seq=turn.seq,
                speaker=turn.speaker,
                text=turn.text,
                audio_ms=turn.audio_ms,
                stt_confidence=turn.stt_confidence,
            )
        )
        return TurnOut(amounts=list(amounts), state=s.state, authorized_price=s.authorized_price)

    def transition(self, call_id: str, to: CallState) -> CallSession:
        s = self.log.append(call_id, Transitioned(to=to))
        self.repo.set_state(call_id, to)
        return s

    def mark(self, call_id: str, name: str, ms: int) -> None:
        self.log.append(call_id, Marked(name=name, ms=ms))

    def close(self, call_id: str, outcome: Outcome, reason: str) -> CallSession:
        s = self.session(call_id)
        if s.state is CallState.CLOSE:
            return s
        s = self.log.append(call_id, Closed(outcome=outcome, reason=reason), s)
        self.repo.close_call(call_id, outcome, reason)
        return s

    def invoke(self, name: str, req: ToolRequest) -> ToolResponse:
        if name not in TOOL_NAMES:
            return ToolResponse(ok=False, error=ToolError(code="unknown_tool", message=name))
        prior = self.repo.find_tool_call(req.call_id, req.seq, name)
        if prior is not None:
            return ToolResponse(ok=True, result=prior.result, replayed=True)
        started = time.perf_counter()
        try:
            session = self.session(req.call_id)
            if session.state is CallState.CLOSE:
                raise ToolFailure("closed", "call is closed")
            handler: Handler = getattr(self, f"_{name}")
            result, session = handler(session, req.seq, req.args)
        except (ToolFailure, InvariantViolation) as e:
            self._trace(req, name, started, ok=False, error=e.code)
            return ToolResponse(ok=False, error=ToolError(code=e.code, message=str(e)))
        except ValidationError as e:
            self._trace(req, name, started, ok=False, error="invalid_args")
            return ToolResponse(ok=False, error=ToolError(code="invalid_args", message=str(e)))
        except NotFound as e:
            return ToolResponse(ok=False, error=ToolError(code="not_found", message=str(e)))
        payload = result.model_dump(mode="json")
        latency = self._trace(req, name, started, ok=True)
        self.repo.add_tool_call(
            ToolCall(
                call_id=req.call_id,
                seq=req.seq,
                name=name,
                args=req.args,
                result=payload,
                latency_ms=latency,
            )
        )
        return ToolResponse(ok=True, result=payload)

    def _trace(
        self, req: ToolRequest, name: str, started: float, *, ok: bool, error: str | None = None
    ) -> int:
        latency = int((time.perf_counter() - started) * 1000)
        with contextlib.suppress(InvariantViolation, NotFound):
            self.log.append(
                req.call_id,
                ToolInvoked(seq=req.seq, name=name, ok=ok, latency_ms=latency, error=error),
            )
        return latency

    def _get_brief(
        self, s: CallSession, seq: int, args: dict[str, Any]
    ) -> tuple[BaseModel, CallSession]:
        return BriefResult(brief=s.brief, state=s.state, disclosed=s.disclosed), s

    def _check_ceiling(
        self, s: CallSession, seq: int, args: dict[str, Any]
    ) -> tuple[BaseModel, CallSession]:
        a = CheckCeilingArgs.model_validate(args)
        c = check_ceiling(a.total, s.brief.ceiling_total)
        return CheckCeilingResult(allowed=c.allowed, headroom=c.headroom), s

    def _record_quote(
        self, s: CallSession, seq: int, args: dict[str, Any]
    ) -> tuple[BaseModel, CallSession]:
        a = RecordQuoteArgs.model_validate(args)
        if not s.disclosed:
            raise ToolFailure("disclosure", "no quote before disclosure")
        if s.state not in (CallState.OPEN, CallState.NEGOTIATE, CallState.CONFIRM):
            raise ToolFailure("state", f"cannot record a quote in {s.state}")
        if a.quantity != s.brief.quantity:
            raise ToolFailure("quantity", f"brief quantity is {s.brief.quantity}")
        total = a.unit_price * a.quantity
        last = s.last_spoken_amount
        if last is None or not s.names_total(last, total):
            raise ToolFailure(
                "quote_mismatch", f"quote total {total} does not match last spoken amount {last}"
            )
        quote = Quote(
            call_id=s.call_id,
            unit_price=a.unit_price,
            quantity=a.quantity,
            inclusions=tuple(a.inclusions),
            total=total,
            terms=a.terms,
            source_turn=s.last_spoken_seq or seq,
        )
        self.repo.add_quote(quote)
        s = self.log.append(
            s.call_id,
            VendorOffered(
                seq=seq,
                unit_price=a.unit_price,
                quantity=a.quantity,
                total=total,
                inclusions=tuple(a.inclusions),
                terms=a.terms,
                quote_id=quote.id,
            ),
            s,
        )
        if s.state is CallState.OPEN:
            s = self.log.append(s.call_id, Transitioned(to=CallState.NEGOTIATE), s)
            self.repo.set_state(s.call_id, CallState.NEGOTIATE)
        allowed = check_ceiling(total, s.brief.ceiling_total).allowed
        return RecordQuoteResult(quote_id=quote.id, total=total, allowed=allowed), s

    def _next_move(
        self, s: CallSession, seq: int, args: dict[str, Any]
    ) -> tuple[BaseModel, CallSession]:
        NextMoveArgs.model_validate(args)
        if not s.disclosed:
            raise ToolFailure("disclosure", "disclose before negotiating")
        move = next_move(s.negotiation, self.policy)
        if move.action is Action.ACCEPT:
            assert move.authorized_price is not None
            ceiling = check_ceiling(move.authorized_price, s.brief.ceiling_total)
            self.log.append(
                s.call_id,
                ToolInvoked(seq=seq, name="check_ceiling", ok=ceiling.allowed, latency_ms=0),
                s,
            )
            if not ceiling.allowed:
                raise ToolFailure("ceiling", "accept above ceiling rejected")
        decided = Decided(
            seq=seq,
            vendor_offers=s.vendor_offers,
            our_offers=s.our_offers,
            action=move.action,
            authorized_price=move.authorized_price,
            max_concession=move.max_concession,
            reason=move.reason,
        )
        s = self.log.append(s.call_id, decided)
        self.repo.add_decision(
            Decision(
                call_id=s.call_id,
                turn_seq=seq,
                action=move.action,
                max_concession=move.max_concession,
                authorized_price=move.authorized_price,
                reason=move.reason,
            )
        )
        if move.action is Action.ACCEPT and s.state is CallState.NEGOTIATE:
            s = self.log.append(s.call_id, Transitioned(to=CallState.CONFIRM), s)
            self.repo.set_state(s.call_id, CallState.CONFIRM)
        if move.action is Action.COUNTER and s.state is CallState.CONFIRM:
            s = self.log.append(s.call_id, Transitioned(to=CallState.NEGOTIATE), s)
            self.repo.set_state(s.call_id, CallState.NEGOTIATE)
        return NextMoveResult(
            action=move.action,
            max_concession=move.max_concession,
            authorized_price=move.authorized_price,
            authorized_unit_price=move.authorized_unit_price,
            reason=move.reason,
            state=s.state,
        ), s

    def _end_call(
        self, s: CallSession, seq: int, args: dict[str, Any]
    ) -> tuple[BaseModel, CallSession]:
        a = EndCallArgs.model_validate(args)
        if a.outcome is Outcome.WALK_AWAY:
            d = s.last_decision
            if d is None or d.action is not Action.WALK_AWAY:
                raise ToolFailure("policy", "walk_away needs a walk_away decision from next_move")
        s = self.log.append(s.call_id, Closed(outcome=a.outcome, reason=a.reason), s)
        self.repo.close_call(s.call_id, a.outcome, a.reason)
        return EndCallResult(outcome=a.outcome, state=s.state), s
