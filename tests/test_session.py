from pathlib import Path

import pytest

from haggle.db.repo import Repo
from haggle.db.session import Database
from haggle.domain.models import Action, Brief, Call, CallState, Outcome, Speaker, Vendor
from haggle.events.log import EventLog, export_jsonl, import_jsonl
from haggle.events.replay import replay
from haggle.events.session import CallSession, InvariantViolation, apply, fold, start
from haggle.events.types import (
    Closed,
    Decided,
    Event,
    OfferMade,
    Spoke,
    Started,
    Transitioned,
    VendorOffered,
)
from haggle.policy import next_move

BRIEF = Brief(id="b1", customer="Acme", item="chair", quantity=10, ceiling_total=50_000_00)


def decide(s: CallSession, seq: int) -> Decided:
    m = next_move(s.negotiation)
    return Decided(
        seq=seq,
        vendor_offers=s.vendor_offers,
        our_offers=s.our_offers,
        action=m.action,
        authorized_price=m.authorized_price,
        max_concession=m.max_concession,
        reason=m.reason,
    )


def run(events: list[Event]) -> CallSession:
    return fold([Started(call_id="c1", vendor_id="v1", brief=BRIEF), *events])


def happy_path() -> list[Event]:
    events: list[Event] = [Started(call_id="c1", vendor_id="v1", brief=BRIEF)]
    s = start(events[0])  # type: ignore[arg-type]

    def push(e: Event) -> None:
        nonlocal s
        s = apply(s, e)
        events.append(e)

    push(Transitioned(to=CallState.DISCLOSE))
    push(Spoke(seq=1, speaker=Speaker.AGENT, text="AI assistant for Acme", disclosure=True))
    push(Transitioned(to=CallState.QUALIFY))
    push(Transitioned(to=CallState.OPEN))
    push(decide(s, 2))
    push(Spoke(seq=3, speaker=Speaker.VENDOR, text="60,000 total", amounts=(60_000_00,)))
    push(VendorOffered(seq=3, unit_price=6_000_00, quantity=10, total=60_000_00, quote_id="q1"))
    push(Transitioned(to=CallState.NEGOTIATE))
    push(decide(s, 4))
    assert s.last_decision is not None and s.last_decision.action is Action.COUNTER
    anchor = s.authorized_price
    assert anchor is not None
    push(OfferMade(seq=4, total=anchor))
    push(Spoke(seq=4, speaker=Speaker.AGENT, text="could you do it", amounts=(anchor,)))
    push(Spoke(seq=5, speaker=Speaker.VENDOR, text="fine", amounts=(anchor,)))
    push(VendorOffered(seq=5, unit_price=anchor // 10, quantity=10, total=anchor, quote_id="q2"))
    push(decide(s, 6))
    assert s.last_decision is not None and s.last_decision.action is Action.ACCEPT
    push(Transitioned(to=CallState.CONFIRM))
    push(Spoke(seq=7, speaker=Speaker.VENDOR, text="final", amounts=(anchor,)))
    push(Spoke(seq=8, speaker=Speaker.AGENT, text="repeat", amounts=(anchor,)))
    push(Closed(outcome=Outcome.DEAL, reason="agreed"))
    return events


def test_happy_path_closes_as_deal() -> None:
    s = fold(happy_path())
    assert s.state is CallState.CLOSE and s.outcome is Outcome.DEAL


def test_price_before_disclosure_rejected() -> None:
    with pytest.raises(InvariantViolation) as e:
        run(
            [
                Transitioned(to=CallState.DISCLOSE),
                Spoke(seq=1, speaker=Speaker.AGENT, text="5000?", amounts=(5_000_00,)),
            ]
        )
    assert e.value.code == "disclosure"


def test_qualify_requires_disclosure() -> None:
    with pytest.raises(InvariantViolation):
        run([Transitioned(to=CallState.DISCLOSE), Transitioned(to=CallState.QUALIFY)])


def test_unauthorized_price_rejected() -> None:
    events = happy_path()[:12]
    with pytest.raises(InvariantViolation) as e:
        fold([*events, Spoke(seq=9, speaker=Speaker.AGENT, text="x", amounts=(1_234_00,))])
    assert e.value.code == "unauthorized_price"


def test_skip_states_rejected() -> None:
    with pytest.raises(InvariantViolation):
        run([Transitioned(to=CallState.NEGOTIATE)])


def test_confirm_requires_accept() -> None:
    events = happy_path()
    idx = next(i for i, e in enumerate(events) if isinstance(e, OfferMade))
    with pytest.raises(InvariantViolation) as e:
        fold([*events[: idx + 1], Transitioned(to=CallState.CONFIRM)])
    assert e.value.code == "confirm"


def test_deal_requires_repeat_back() -> None:
    events = happy_path()
    with pytest.raises(InvariantViolation) as e:
        fold([*events[:-2], events[-1]])
    assert e.value.code == "confirm"


def test_deal_requires_quote_match() -> None:
    events = happy_path()
    idx = max(i for i, e in enumerate(events) if isinstance(e, VendorOffered))
    tampered = list(events)
    tampered[idx] = VendorOffered(
        seq=5, unit_price=3_400_00, quantity=10, total=34_000_00, quote_id="q2"
    )
    with pytest.raises(InvariantViolation):
        fold(tampered)


def test_walk_away_closes_from_any_state() -> None:
    s = run([Closed(outcome=Outcome.ABANDONED, reason="no answer")])
    assert s.outcome is Outcome.ABANDONED
    with pytest.raises(InvariantViolation):
        run([Closed(outcome=Outcome.DEAL, reason="x")])


def test_replay_matches_and_detects_tampering() -> None:
    events = happy_path()
    assert replay(events).ok
    idx = next(
        i for i, e in enumerate(events) if isinstance(e, Decided) and e.action is Action.COUNTER
    )
    d = events[idx]
    assert isinstance(d, Decided)
    events[idx] = d.model_copy(update={"reason": d.reason, "max_concession": 999})
    result = replay(events)
    assert not result.ok
    assert result.mismatches[0].field == "max_concession"


def test_jsonl_round_trip(tmp_path: Path) -> None:
    events = happy_path()
    path = tmp_path / "c1.jsonl"
    export_jsonl(events, path)
    assert import_jsonl(path) == events


def test_event_log_persists(db: Database) -> None:
    with db.session() as s:
        r = Repo(s)
        r.add_brief(BRIEF)
        r.add_vendor(Vendor(id="v1", name="V", phone="+1"))
        r.add_call(Call(id="c1", brief_id="b1", vendor_id="v1"))
        log = EventLog(r)
        events = happy_path()
        sess = log.begin(events[0])  # type: ignore[arg-type]
        for e in events[1:]:
            sess = log.append("c1", e, sess)
    with db.session() as s:
        log = EventLog(Repo(s))
        assert log.load("c1") == events
        assert log.session("c1").outcome is Outcome.DEAL
        with pytest.raises(InvariantViolation):
            log.append("c1", Transitioned(to=CallState.OPEN))


def test_vendor_agreeing_statement_counts_once_agent_repeats() -> None:
    events = happy_path()
    without_restatement = [e for e in events if not (isinstance(e, Spoke) and e.seq == 7)]
    s = fold(without_restatement)
    assert s.outcome is Outcome.DEAL


def test_agreeing_statement_alone_cannot_close() -> None:
    events = happy_path()
    trimmed = [e for e in events if not (isinstance(e, Spoke) and e.seq in (7, 8))]
    with pytest.raises(InvariantViolation) as e:
        fold(trimmed)
    assert e.value.code == "confirm"
