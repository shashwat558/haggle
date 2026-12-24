from typing import Any

from haggle.db.repo import Repo
from haggle.events.log import EventLog
from haggle.events.replay import replay
from haggle.events.types import Marked, ToolInvoked


def percentile(values: list[int], p: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(p * (len(ordered) - 1)))]


def call_report(repo: Repo, call_id: str) -> dict[str, Any]:
    call = repo.get_call(call_id)
    brief = repo.get_brief(call.brief_id)
    vendor = repo.get_vendor(call.vendor_id)
    events = EventLog(repo).load(call_id)
    marks = {e.name: e.ms for e in events if isinstance(e, Marked)}
    tool_ms = [e.latency_ms for e in events if isinstance(e, ToolInvoked)]
    tool_errors = [
        {"seq": e.seq, "name": e.name, "error": e.error}
        for e in events
        if isinstance(e, ToolInvoked) and not e.ok
    ]
    try:
        replay_ok: bool | None = replay(events).ok
    except Exception:
        replay_ok = None
    quotes = repo.quotes(call_id)
    final = quotes[-1] if quotes and call.outcome and call.outcome.value == "deal" else None
    duration_s = (call.ended_at - call.started_at).total_seconds() if call.ended_at else None
    return {
        "call": call.model_dump(mode="json"),
        "brief": brief.model_dump(mode="json"),
        "vendor": vendor.model_dump(mode="json"),
        "final_quote": final.model_dump(mode="json") if final else None,
        "first_quote_total": quotes[0].total if quotes else None,
        "transcript": [t.model_dump(mode="json") for t in repo.turns(call_id)],
        "tool_trace": [t.model_dump(mode="json") for t in repo.tool_calls(call_id)],
        "tool_errors": tool_errors,
        "decisions": [d.model_dump(mode="json") for d in repo.decisions(call_id)],
        "quotes": [q.model_dump(mode="json") for q in quotes],
        "latency": {
            "dial_ms": marks.get("dial_ms"),
            "first_audio_ms": marks.get("first_audio_ms"),
            "model_p50_ms": marks.get("model_p50_ms"),
            "tool_rtt_p50_ms": percentile(tool_ms, 0.5),
            "tool_rtt_p95_ms": percentile(tool_ms, 0.95),
        },
        "cost_usd": round(marks.get("cost_microusd", 0) / 1_000_000, 6),
        "duration_s": duration_s,
        "events": len(events),
        "replay_ok": replay_ok,
    }
