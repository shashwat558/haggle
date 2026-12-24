from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from haggle.db.schema import (
    BriefRow,
    CallRow,
    DecisionRow,
    EventRow,
    QuoteRow,
    ToolCallRow,
    TurnRow,
    VendorRow,
)
from haggle.domain.models import (
    Brief,
    Call,
    CallState,
    Decision,
    Outcome,
    Quote,
    ToolCall,
    Turn,
    Vendor,
    utcnow,
)


class NotFound(LookupError):
    pass


class Repo:
    def __init__(self, session: Session) -> None:
        self.s = session

    def add_brief(self, brief: Brief) -> Brief:
        self.s.add(
            BriefRow(
                **brief.model_dump(exclude={"must_have_terms"}),
                must_have_terms=list(brief.must_have_terms),
            )
        )
        self.s.flush()
        return brief

    def get_brief(self, brief_id: str) -> Brief:
        row = self.s.get(BriefRow, brief_id)
        if row is None:
            raise NotFound(f"brief {brief_id}")
        return Brief(
            id=row.id,
            customer=row.customer,
            item=row.item,
            quantity=row.quantity,
            ceiling_total=row.ceiling_total,
            currency=row.currency,
            must_have_terms=tuple(row.must_have_terms),
        )

    def add_vendor(self, vendor: Vendor) -> Vendor:
        self.s.add(VendorRow(**vendor.model_dump()))
        self.s.flush()
        return vendor

    def get_vendor(self, vendor_id: str) -> Vendor:
        row = self.s.get(VendorRow, vendor_id)
        if row is None:
            raise NotFound(f"vendor {vendor_id}")
        return Vendor(id=row.id, name=row.name, phone=row.phone)

    def add_call(self, call: Call) -> Call:
        self.s.add(CallRow(**call.model_dump()))
        self.s.flush()
        return call

    def get_call(self, call_id: str) -> Call:
        row = self.s.get(CallRow, call_id)
        if row is None:
            raise NotFound(f"call {call_id}")
        return self._call(row)

    def list_calls(self, limit: int = 100) -> list[Call]:
        rows = self.s.scalars(select(CallRow).order_by(CallRow.started_at.desc()).limit(limit))
        return [self._call(r) for r in rows]

    def set_state(self, call_id: str, state: CallState) -> None:
        row = self.s.get(CallRow, call_id)
        if row is None:
            raise NotFound(f"call {call_id}")
        row.state = state.value

    def close_call(
        self, call_id: str, outcome: Outcome, reason: str, at: datetime | None = None
    ) -> Call:
        row = self.s.get(CallRow, call_id)
        if row is None:
            raise NotFound(f"call {call_id}")
        row.state = CallState.CLOSE.value
        row.outcome = outcome.value
        row.outcome_reason = reason
        row.ended_at = at or utcnow()
        return self._call(row)

    def add_turn(self, turn: Turn) -> Turn:
        existing = self.s.scalar(
            select(TurnRow).where(TurnRow.call_id == turn.call_id, TurnRow.seq == turn.seq)
        )
        if existing is None:
            self.s.add(TurnRow(**turn.model_dump()))
        return turn

    def turns(self, call_id: str) -> list[Turn]:
        rows = self.s.scalars(
            select(TurnRow).where(TurnRow.call_id == call_id).order_by(TurnRow.seq)
        )
        return [
            Turn(
                call_id=r.call_id,
                seq=r.seq,
                speaker=r.speaker,
                text=r.text,
                audio_ms=r.audio_ms,
                stt_confidence=r.stt_confidence,
            )
            for r in rows
        ]

    def find_tool_call(self, call_id: str, seq: int, name: str) -> ToolCall | None:
        r = self.s.scalar(
            select(ToolCallRow).where(
                ToolCallRow.call_id == call_id, ToolCallRow.seq == seq, ToolCallRow.name == name
            )
        )
        if r is None:
            return None
        return ToolCall(
            call_id=r.call_id,
            seq=r.seq,
            name=r.name,
            args=r.args,
            result=r.result,
            latency_ms=r.latency_ms,
        )

    def add_tool_call(self, tc: ToolCall) -> None:
        self.s.add(ToolCallRow(**tc.model_dump()))
        self.s.flush()

    def tool_calls(self, call_id: str) -> list[ToolCall]:
        rows = self.s.scalars(
            select(ToolCallRow).where(ToolCallRow.call_id == call_id).order_by(ToolCallRow.id)
        )
        return [
            ToolCall(
                call_id=r.call_id,
                seq=r.seq,
                name=r.name,
                args=r.args,
                result=r.result,
                latency_ms=r.latency_ms,
            )
            for r in rows
        ]

    def add_quote(self, quote: Quote) -> Quote:
        self.s.add(
            QuoteRow(**quote.model_dump(exclude={"inclusions"}), inclusions=list(quote.inclusions))
        )
        self.s.flush()
        return quote

    def quotes(self, call_id: str) -> list[Quote]:
        rows = self.s.scalars(
            select(QuoteRow).where(QuoteRow.call_id == call_id).order_by(QuoteRow.source_turn)
        )
        return [
            Quote(
                id=r.id,
                call_id=r.call_id,
                unit_price=r.unit_price,
                quantity=r.quantity,
                inclusions=tuple(r.inclusions),
                total=r.total,
                terms=r.terms,
                source_turn=r.source_turn,
            )
            for r in rows
        ]

    def add_decision(self, d: Decision) -> Decision:
        existing = self.s.scalar(
            select(DecisionRow).where(
                DecisionRow.call_id == d.call_id, DecisionRow.turn_seq == d.turn_seq
            )
        )
        if existing is None:
            self.s.add(DecisionRow(**d.model_dump()))
        return d

    def decisions(self, call_id: str) -> list[Decision]:
        rows = self.s.scalars(
            select(DecisionRow).where(DecisionRow.call_id == call_id).order_by(DecisionRow.turn_seq)
        )
        return [
            Decision(
                call_id=r.call_id,
                turn_seq=r.turn_seq,
                action=r.action,
                max_concession=r.max_concession,
                authorized_price=r.authorized_price,
                reason=r.reason,
            )
            for r in rows
        ]

    def append_event(self, call_id: str, kind: str, payload: dict[str, Any]) -> int:
        position = (
            self.s.scalar(select(func.max(EventRow.position)).where(EventRow.call_id == call_id))
            or 0
        ) + 1
        self.s.add(
            EventRow(call_id=call_id, position=position, kind=kind, payload=payload, at=utcnow())
        )
        self.s.flush()
        return position

    def events(self, call_id: str) -> list[EventRow]:
        return list(
            self.s.scalars(
                select(EventRow).where(EventRow.call_id == call_id).order_by(EventRow.position)
            )
        )

    @staticmethod
    def _call(row: CallRow) -> Call:
        return Call(
            id=row.id,
            brief_id=row.brief_id,
            vendor_id=row.vendor_id,
            state=CallState(row.state),
            started_at=row.started_at,
            ended_at=row.ended_at,
            outcome=Outcome(row.outcome) if row.outcome else None,
            outcome_reason=row.outcome_reason,
        )
