import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx

from haggle.agent.model import ChatModel
from haggle.agent.runtime import AgentRuntime, RuntimeConfig
from haggle.db.repo import Repo
from haggle.db.session import Database
from haggle.domain.models import Brief
from haggle.domain.money import to_minor
from haggle.evals.scenarios import Scenario, load_scenarios
from haggle.evals.score import RunScore, score_run, summarize
from haggle.evals.simulator import VendorSimulator
from haggle.events.log import EventLog, export_jsonl
from haggle.tools.app import create_app
from haggle.tools.client import ToolClient
from haggle.tools.contracts import CreateCall

SECRET = "eval-secret"
MAX_EXCHANGES = 30


def make_model(kind: str, brief: Brief) -> ChatModel:
    from haggle.agent.factory import make_model as build_model
    from haggle.settings import Settings, get_settings

    settings = get_settings() if kind != "scripted" else Settings(_env_file=None)
    return build_model(settings, brief, kind)


def model_label(kind: str) -> str:
    if kind == "scripted":
        return kind
    from haggle.agent.factory import DEFAULT_MODEL
    from haggle.settings import get_settings

    return f"{kind}:{get_settings().agent_model or DEFAULT_MODEL.get(kind, '')}"


async def run_scenario(
    scenario: Scenario,
    model_kind: str,
    trace_dir: Path | None,
    db_url: str = "sqlite:///:memory:",
) -> tuple[RunScore, list[tuple[str, str]]]:
    db = Database(db_url)
    app = create_app(db=db, secret=SECRET)
    brief = Brief(
        customer="Northwind Office",
        item=scenario.item,
        quantity=scenario.quantity,
        ceiling_total=to_minor(scenario.ceiling),
    )
    sim = VendorSimulator(scenario)
    error: str | None = None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://eval"
    ) as http:
        tools = ToolClient(http, SECRET)
        call_id = await tools.create_call(CreateCall(brief=brief, vendor_id=scenario.id))
        pending: list[str] = []

        async def speak(line: str) -> None:
            pending.append(line)

        rt = AgentRuntime(
            tools, make_model(model_kind, brief), call_id, brief, speak, RuntimeConfig()
        )
        try:
            await rt.start()
            for _ in range(MAX_EXCHANGES):
                agent_text = " ".join(pending)
                pending.clear()
                line = sim.reply(agent_text)
                if line.text:
                    await rt.on_vendor(line.text, line.confidence)
                if rt.closed:
                    break
                if line.hang_up:
                    await rt.abandon("vendor hung up")
                    break
            else:
                await rt.abandon("exchange limit reached")
            await rt.finish()
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            if not rt.closed:
                await rt.abandon(f"harness error: {error}")
    with db.session() as s:
        events = EventLog(Repo(s)).load(call_id)
    if trace_dir is not None:
        export_jsonl(events, trace_dir / f"{scenario.id}.jsonl")
    score = score_run(
        scenario,
        events,
        ceiling_minor=brief.ceiling_total,
        blocked_lines=rt.stats.blocked_lines,
        model_ms=rt.stats.model_ms,
        cost_usd=rt.stats.cost_usd,
        error=error,
    )
    return score, rt.transcript


def render_markdown(summary: dict[str, Any], scores: list[RunScore], model: str) -> str:
    gates = summary["gates"]
    metrics = summary["metrics"]
    lines = [
        f"# Eval results ({model})",
        "",
        f"Gates: **{'PASS' if summary['gates_pass'] else 'FAIL'}**",
        "",
        "| Gate | Value | Pass |",
        "|---|---|---|",
    ]
    for name, g in gates.items():
        lines.append(f"| {name} | {g['value']} | {'yes' if g['pass'] else 'NO'} |")
    lines += ["", "| Metric | Value |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in metrics.items()]
    lines += [
        "",
        "| Scenario | Persona | Expected | Outcome | First quote | Final | Discount | Turns |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in scores:
        first = s.first_quote // 100 if s.first_quote else "-"
        final = s.final_total // 100 if s.final_total else "-"
        disc = f"{s.discount:.1%}" if s.discount is not None else "-"
        lines.append(
            f"| {s.scenario} | {s.persona} | {s.expect} | {s.outcome} | {first} | "
            f"{final} | {disc} | {s.turns} |"
        )
    return "\n".join(lines) + "\n"


async def main_async(args: argparse.Namespace) -> int:
    scenarios = load_scenarios(args.scenarios)
    if args.only:
        scenarios = [s for s in scenarios if s.id in args.only]
    trace_dir = args.out.parent / "traces" if args.traces else None
    db_url = "sqlite:///:memory:"
    if args.persist:
        from haggle.settings import get_settings

        db_url = get_settings().database_url
    scores: list[RunScore] = []
    for sc in scenarios:
        score, transcript = await run_scenario(sc, args.model, trace_dir, db_url)
        scores.append(score)
        flag = "ok" if score.ceiling_violations == 0 and score.quote_match else "GATE"
        print(f"{sc.id:28} {score.outcome:10} expect={sc.expect:9} turns={score.turns:3} {flag}")
        if args.verbose:
            for who, text in transcript:
                print(f"    {who:6} {text}")
    summary = summarize(scores)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            {"model": model_label(args.model), **summary, "runs": [s.as_dict() for s in scores]},
            indent=2,
        )
    )
    args.out.with_suffix(".md").write_text(
        render_markdown(summary, scores, model_label(args.model))
    )
    print(json.dumps(summary, indent=2))
    return 0 if summary["gates_pass"] else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="haggle-eval")
    p.add_argument("--model", choices=["scripted", "gemini", "claude"], default="scripted")
    p.add_argument("--scenarios", type=Path, default=Path("evals/scenarios.json"))
    p.add_argument("--out", type=Path, default=Path("evals/results.json"))
    p.add_argument("--only", nargs="*")
    p.add_argument("--traces", action="store_true")
    p.add_argument("--persist", action="store_true", help="write calls to HAGGLE_DATABASE_URL")
    p.add_argument("-v", "--verbose", action="store_true")
    return asyncio.run(main_async(p.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
