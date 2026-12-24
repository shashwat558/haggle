import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from haggle.events.log import EventLog, import_jsonl
from haggle.events.session import CallSession, apply, start
from haggle.events.types import Decided, Event, Started
from haggle.policy import NegotiationState, PolicyConfig, next_move


@dataclass(frozen=True)
class Mismatch:
    seq: int
    field: str
    recorded: object
    replayed: object


@dataclass(frozen=True)
class ReplayResult:
    session: CallSession
    decisions: int
    mismatches: tuple[Mismatch, ...]

    @property
    def ok(self) -> bool:
        return not self.mismatches


def replay(events: list[Event], config: PolicyConfig | None = None) -> ReplayResult:
    if not events or not isinstance(events[0], Started):
        raise ValueError("stream must begin with started")
    session = start(events[0])
    mismatches: list[Mismatch] = []
    decisions = 0
    for event in events[1:]:
        if isinstance(event, Decided):
            decisions += 1
            if (event.vendor_offers, event.our_offers) != (
                session.vendor_offers,
                session.our_offers,
            ):
                mismatches.append(
                    Mismatch(
                        event.seq,
                        "inputs",
                        (event.vendor_offers, event.our_offers),
                        (session.vendor_offers, session.our_offers),
                    )
                )
            move = next_move(
                NegotiationState(
                    session.brief.ceiling_total,
                    session.brief.quantity,
                    session.vendor_offers,
                    session.our_offers,
                ),
                config,
            )
            for name, recorded, replayed in (
                ("action", event.action, move.action),
                ("authorized_price", event.authorized_price, move.authorized_price),
                ("max_concession", event.max_concession, move.max_concession),
            ):
                if recorded != replayed:
                    mismatches.append(Mismatch(event.seq, name, recorded, replayed))
        session = apply(session, event)
    return ReplayResult(session, decisions, tuple(mismatches))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="haggle-replay")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--call", help="call id in the database")
    src.add_argument("--file", type=Path, help="JSONL event stream")
    args = parser.parse_args(argv)
    if args.file:
        events = import_jsonl(args.file)
    else:
        from haggle.db.repo import Repo
        from haggle.db.session import Database
        from haggle.settings import get_settings

        db = Database(get_settings().database_url)
        with db.session() as db_session:
            events = EventLog(Repo(db_session)).load(args.call)
    result = replay(events)
    final = result.session
    print(
        f"call {final.call_id}: state={final.state} outcome={final.outcome} "
        f"decisions={result.decisions}"
    )
    for m in result.mismatches:
        print(f"  MISMATCH seq={m.seq} {m.field}: recorded={m.recorded} replayed={m.replayed}")
    print("replay OK" if result.ok else "replay FAILED")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
