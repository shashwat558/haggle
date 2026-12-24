from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from haggle.db.session import Database
from haggle.evals.run import run_scenario
from haggle.evals.scenarios import load_scenarios
from haggle.tools.app import create_app

SCENARIOS = {
    s.id: s for s in load_scenarios(Path(__file__).parent.parent / "evals" / "scenarios.json")
}


async def test_report_and_dashboard(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/h.db"
    await run_scenario(SCENARIOS["chairs-hardball"], "scripted", None, url)
    kills: list[int] = []

    async def kill() -> dict[str, Any]:
        kills.append(1)
        return {"hung_up": 0, "targeted": 0, "elapsed_ms": 1}

    client = TestClient(create_app(db=Database(url), secret="x", kill_switch=kill))
    calls = client.get("/calls").json()
    assert len(calls) == 1
    call_id = calls[0]["id"]
    report = client.get(f"/calls/{call_id}/report").json()
    assert report["call"]["outcome"] == "deal"
    assert report["replay_ok"] is True
    assert [d["action"] for d in report["decisions"]][-1] == "accept"
    assert report["final_quote"]["total"] <= report["brief"]["ceiling_total"]
    assert report["transcript"][0]["speaker"] == "agent"
    assert report["tool_trace"] and report["latency"]["tool_rtt_p50_ms"] >= 0

    listing = client.get("/dashboard")
    assert listing.status_code == 200 and call_id[:8] in listing.text
    detail = client.get(f"/dashboard/calls/{call_id}")
    assert "Policy decisions" in detail.text and "AI assistant" in detail.text
    r = client.post("/dashboard/kill", follow_redirects=False)
    assert r.status_code == 303 and kills == [1]
    assert client.get("/calls/nope/report").status_code == 404
