import pytest
from pydantic import ValidationError

from haggle.db.repo import NotFound, Repo
from haggle.db.session import Database
from haggle.domain.models import (
    Action,
    Brief,
    Call,
    CallState,
    Decision,
    Outcome,
    Quote,
    Speaker,
    Turn,
    Vendor,
)


def seed(db: Database) -> Call:
    brief = Brief(customer="Acme", item="Office chair", quantity=10, ceiling_total=50_000_00)
    vendor = Vendor(name="Chairs R Us", phone="+15550100")
    call = Call(brief_id=brief.id, vendor_id=vendor.id)
    with db.session() as s:
        r = Repo(s)
        r.add_brief(brief)
        r.add_vendor(vendor)
        r.add_call(call)
    return call


def test_round_trip(db: Database) -> None:
    call = seed(db)
    with db.session() as s:
        r = Repo(s)
        assert r.get_call(call.id).state is CallState.DIAL
        assert r.get_brief(call.brief_id).quantity == 10
        r.add_turn(Turn(call_id=call.id, seq=1, speaker=Speaker.AGENT, text="hi"))
        r.add_turn(Turn(call_id=call.id, seq=1, speaker=Speaker.AGENT, text="dup"))
        r.add_decision(
            Decision(
                call_id=call.id,
                turn_seq=1,
                action=Action.OPEN,
                max_concession=0,
                authorized_price=None,
                reason="x",
            )
        )
        r.add_quote(
            Quote(
                call_id=call.id,
                unit_price=4_000_00,
                quantity=10,
                total=40_000_00,
                inclusions=("delivery",),
                source_turn=1,
            )
        )
        r.close_call(call.id, Outcome.DEAL, "agreed")
    with db.session() as s:
        r = Repo(s)
        turns = r.turns(call.id)
        assert [t.text for t in turns] == ["hi"]
        assert r.quotes(call.id)[0].inclusions == ("delivery",)
        closed = r.get_call(call.id)
        assert closed.outcome is Outcome.DEAL and closed.state is CallState.CLOSE


def test_event_positions_are_sequential(db: Database) -> None:
    call = seed(db)
    with db.session() as s:
        r = Repo(s)
        assert [r.append_event(call.id, "k", {"i": i}) for i in range(3)] == [1, 2, 3]
        assert [e.payload["i"] for e in r.events(call.id)] == [0, 1, 2]


def test_missing_raises(db: Database) -> None:
    with db.session() as s, pytest.raises(NotFound):
        Repo(s).get_call("nope")


def test_quote_total_must_match() -> None:
    with pytest.raises(ValidationError):
        Quote(call_id="c", unit_price=100, quantity=3, total=301, source_turn=0)
