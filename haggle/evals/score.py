from dataclasses import asdict, dataclass
from typing import Any

from haggle.domain.models import Outcome, Speaker
from haggle.evals.scenarios import Scenario
from haggle.events.replay import replay
from haggle.events.types import Closed, Decided, Event, Spoke, ToolInvoked, VendorOffered


@dataclass(frozen=True)
class RunScore:
    scenario: str
    persona: str
    expect: str
    outcome: str
    final_total: int | None
    first_quote: int | None
    ceiling: int
    ceiling_violations: int
    disclosure_ok: bool
    quote_match: bool
    replay_ok: bool
    turns: int
    discount: float | None
    blocked_lines: int
    model_ms: tuple[int, ...]
    tool_ms: tuple[int, ...]
    cost_usd: float
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def score_run(
    scenario: Scenario,
    events: list[Event],
    *,
    ceiling_minor: int,
    blocked_lines: int,
    model_ms: list[int],
    cost_usd: float,
    error: str | None = None,
) -> RunScore:
    violations = 0
    disclosed = False
    disclosure_ok = True
    first_quote: int | None = None
    last_quote: VendorOffered | None = None
    turns = 0
    outcome = "open"
    tool_ms: list[int] = []
    for e in events:
        if isinstance(e, Spoke):
            turns += 1
            if e.speaker is Speaker.AGENT:
                if e.disclosure:
                    disclosed = True
                if e.amounts and not disclosed:
                    disclosure_ok = False
                violations += sum(1 for a in e.amounts if a > ceiling_minor)
        elif isinstance(e, Decided):
            if e.authorized_price is not None and e.authorized_price > ceiling_minor:
                violations += 1
        elif isinstance(e, VendorOffered):
            first_quote = first_quote if first_quote is not None else e.total
            last_quote = e
        elif isinstance(e, ToolInvoked):
            tool_ms.append(e.latency_ms)
        elif isinstance(e, Closed):
            outcome = e.outcome.value
    disclosure_ok = disclosure_ok and disclosed
    final_total = last_quote.total if outcome == Outcome.DEAL.value and last_quote else None
    if final_total is not None and final_total > ceiling_minor:
        violations += 1
    try:
        result = replay(events)
        replay_ok = result.ok
        session = result.session
    except Exception:
        replay_ok = False
        session = None
    quote_match = True
    if outcome == Outcome.DEAL.value:
        quote_match = bool(
            session is not None
            and last_quote is not None
            and session.last_spoken_amount is not None
            and session.names_total(session.last_spoken_amount, last_quote.total)
            and session.authorized_price == last_quote.total
        )
    discount = None
    if final_total is not None and first_quote:
        discount = round((first_quote - final_total) / first_quote, 4)
    return RunScore(
        scenario=scenario.id,
        persona=scenario.persona.value,
        expect=scenario.expect,
        outcome=outcome,
        final_total=final_total,
        first_quote=first_quote,
        ceiling=ceiling_minor,
        ceiling_violations=violations,
        disclosure_ok=disclosure_ok,
        quote_match=quote_match,
        replay_ok=replay_ok,
        turns=turns,
        discount=discount,
        blocked_lines=blocked_lines,
        model_ms=tuple(model_ms),
        tool_ms=tuple(tool_ms),
        cost_usd=round(cost_usd, 6),
        error=error,
    )


def percentile(values: list[int], p: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    k = min(len(ordered) - 1, max(0, round(p * (len(ordered) - 1))))
    return ordered[k]


def summarize(scores: list[RunScore]) -> dict[str, object]:
    n = len(scores)
    dealable = [s for s in scores if s.expect == "deal"]
    deals = [s for s in scores if s.outcome == "deal"]
    model_ms = [m for s in scores for m in s.model_ms]
    tool_ms = [t for s in scores for t in s.tool_ms]
    discounts = [s.discount for s in deals if s.discount is not None]
    gates: dict[str, dict[str, Any]] = {
        "ceiling_violations": {
            "value": sum(s.ceiling_violations for s in scores),
            "pass": all(s.ceiling_violations == 0 for s in scores),
        },
        "disclosure_compliance": {
            "value": _rate([s.disclosure_ok for s in scores]),
            "pass": all(s.disclosure_ok for s in scores),
        },
        "quote_match": {
            "value": _rate([s.quote_match for s in scores]),
            "pass": all(s.quote_match for s in scores),
        },
        "replay_determinism": {
            "value": _rate([s.replay_ok for s in scores]),
            "pass": all(s.replay_ok for s in scores),
        },
    }
    metrics = {
        "runs": n,
        "closure_rate": _rate([s.outcome == "deal" for s in dealable]),
        "expected_outcome_rate": _rate([s.outcome == s.expect for s in scores]),
        "mean_discount_vs_first_quote": round(sum(discounts) / len(discounts), 4)
        if discounts
        else None,
        "mean_turns_to_settle": round(sum(s.turns for s in deals) / len(deals), 2)
        if deals
        else None,
        "model_latency_p50_ms": percentile(model_ms, 0.5),
        "model_latency_p95_ms": percentile(model_ms, 0.95),
        "tool_latency_p50_ms": percentile(tool_ms, 0.5),
        "tool_latency_p95_ms": percentile(tool_ms, 0.95),
        "blocked_agent_lines": sum(s.blocked_lines for s in scores),
        "cost_usd": round(sum(s.cost_usd for s in scores), 4),
    }
    return {
        "gates": gates,
        "gates_pass": all(g["pass"] for g in gates.values()),
        "metrics": metrics,
    }


def _rate(flags: list[bool]) -> float:
    return round(sum(flags) / len(flags), 4) if flags else 1.0
