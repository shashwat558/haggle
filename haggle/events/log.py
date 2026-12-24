import json
from pathlib import Path

from haggle.db.repo import Repo
from haggle.events.session import CallSession, apply, fold, start
from haggle.events.types import Event, EventAdapter, Started


class EventLog:
    def __init__(self, repo: Repo) -> None:
        self.repo = repo

    def load(self, call_id: str) -> list[Event]:
        return [EventAdapter.validate_python(r.payload) for r in self.repo.events(call_id)]

    def session(self, call_id: str) -> CallSession:
        return fold(self.load(call_id))

    def begin(self, event: Started) -> CallSession:
        if self.repo.events(event.call_id):
            raise ValueError(f"stream {event.call_id} already exists")
        self.repo.append_event(event.call_id, event.kind, event.model_dump(mode="json"))
        return start(event)

    def append(self, call_id: str, event: Event, session: CallSession | None = None) -> CallSession:
        current = session if session is not None else self.session(call_id)
        nxt = apply(current, event)
        self.repo.append_event(call_id, event.kind, event.model_dump(mode="json"))
        return nxt


def export_jsonl(events: list[Event], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        for e in events:
            f.write(json.dumps(e.model_dump(mode="json")) + "\n")


def import_jsonl(path: Path) -> list[Event]:
    with path.open() as f:
        return [EventAdapter.validate_json(line) for line in f if line.strip()]
