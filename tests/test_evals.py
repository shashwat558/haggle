from pathlib import Path

import pytest

from haggle.evals.run import run_scenario
from haggle.evals.scenarios import load_scenarios
from haggle.evals.score import summarize
from haggle.evals.simulator import VendorSimulator

SCENARIOS = load_scenarios(Path(__file__).parent.parent / "evals" / "scenarios.json")


async def test_scripted_eval_passes_gates_and_expectations() -> None:
    scores = [(await run_scenario(s, "scripted", None))[0] for s in SCENARIOS]
    summary = summarize(scores)
    assert summary["gates_pass"], summary["gates"]
    mismatched = [(s.scenario, s.outcome) for s in scores if s.outcome != s.expect]
    assert not mismatched


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.id)
def test_simulator_only_speaks_scenario_numbers(scenario: object) -> None:
    from haggle.domain.numbers import extract_numbers
    from haggle.evals.scenarios import Scenario

    assert isinstance(scenario, Scenario)
    sim = VendorSimulator(scenario)
    allowed = {scenario.opening_price, *scenario.concession_ladder}
    allowed |= {p // scenario.quantity for p in allowed}
    for agent in ["Do you supply these?", "What's your price?", "Could you do 1 total?"]:
        line = sim.reply(agent)
        for n in extract_numbers(line.text):
            assert int(n) in allowed or int(n) == 1
