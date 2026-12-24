import asyncio
from typing import Any

import httpx

from haggle.agent.guard import guard_speech
from haggle.agent.model import ModelReply, ToolUse
from haggle.agent.prompt import CLARIFY_LINE, FAIL_LINE, HOLDING_LINE
from haggle.agent.runtime import AgentRuntime, RuntimeConfig, to_model_view
from haggle.agent.scripted import ScriptedModel
from haggle.db.repo import Repo
from haggle.db.session import Database
from haggle.domain.models import Brief, Outcome
from haggle.events.log import EventLog
from haggle.events.replay import replay
from haggle.tools.app import create_app
from haggle.tools.client import ToolClient
from haggle.tools.contracts import CreateCall

SECRET = "s"
BRIEF = Brief(customer="Acme", item="office chairs", quantity=10, ceiling_total=50_000_00)


async def make(
    tools: ToolClient, model: Any, config: RuntimeConfig | None = None
) -> tuple[AgentRuntime, list[str]]:
    call_id = await tools.create_call(CreateCall(brief=BRIEF, vendor_id="v1"))
    spoken: list[str] = []

    async def speak(line: str) -> None:
        spoken.append(line)

    rt = AgentRuntime(tools, model, call_id, BRIEF, speak, config)
    await rt.start()
    return rt, spoken


def test_guard_blocks_unauthorized_and_renders() -> None:
    assert guard_speech("How about 30000?", None, 10).text == HOLDING_LINE
    assert guard_speech("Could you do {PRICE}?", 35_000_00, 10).text == "Could you do 35000?"
    assert guard_speech("That's {UNIT_PRICE} each", 35_000_00, 10).ok
    assert guard_speech("We need 10 chairs", None, 10).ok
    assert not guard_speech("{PRICE}", None, 10).ok


def test_model_view_hides_ceiling_and_converts_money() -> None:
    view = to_model_view(
        {
            "brief": {"ceiling_total": 5, "quantity": 10},
            "authorized_price": 35_000_00,
            "action": "counter",
        }
    )
    assert view == {"brief": {"quantity": 10}, "authorized_price": 35000, "action": "counter"}


async def test_scripted_negotiation_reaches_deal(tools: ToolClient, db: Database) -> None:
    rt, spoken = await make(tools, ScriptedModel(BRIEF))
    assert "AI assistant" in spoken[0]
    await rt.on_vendor("Yes we do. Sixty thousand for all of them.")
    assert "35000" in spoken[-1]
    await rt.on_vendor("Can't do that. Best I can do is 45000.")
    offered = int("".join(c for c in spoken[-1] if c.isdigit()))
    await rt.on_vendor(f"Alright, {offered} it is.")
    assert rt.closed and rt.outcome is Outcome.DEAL
    assert spoken[-1].startswith(f"Great, that's {offered} total")
    with db.session() as s:
        repo = Repo(s)
        assert repo.get_call(rt.call_id).outcome is Outcome.DEAL
        assert repo.quotes(rt.call_id)[-1].total == offered * 100
        assert replay(EventLog(repo).load(rt.call_id)).ok


async def test_walk_away_when_vendor_holds_above_ceiling(tools: ToolClient) -> None:
    rt, _spoken = await make(tools, ScriptedModel(BRIEF))
    for _ in range(10):
        if rt.closed:
            break
        await rt.on_vendor("Sorry, 70000 is the lowest I can go.")
    assert rt.outcome is Outcome.WALK_AWAY


async def test_low_confidence_triggers_clarification(tools: ToolClient) -> None:
    rt, spoken = await make(tools, ScriptedModel(BRIEF), RuntimeConfig(stt_threshold=0.6))
    await rt.on_vendor("fifty thousand", stt_confidence=0.3)
    assert spoken[-1] == CLARIFY_LINE
    assert len(rt.messages) == 1


class RogueModel:
    async def respond(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelReply:
        return ModelReply(
            texts=["Tell you what, I'll pay 49999."],
            tool_uses=[],
            content=[{"type": "text", "text": "x"}],
            stop_reason="end_turn",
        )


async def test_rogue_price_is_never_spoken(tools: ToolClient) -> None:
    rt, spoken = await make(tools, RogueModel())
    await rt.on_vendor("We charge 60000.")
    assert spoken[-1] == HOLDING_LINE
    assert all("49999" not in s for s in spoken)
    assert rt.stats.blocked_lines == 1


class SlowModel:
    def __init__(self, delay: float) -> None:
        self.delay = delay

    async def respond(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelReply:
        await asyncio.sleep(self.delay)
        return ModelReply(
            texts=["What's your best price?"],
            tool_uses=[],
            content=[{"type": "text", "text": "x"}],
            stop_reason="end_turn",
        )


async def test_model_timeout_speaks_holding_line(tools: ToolClient) -> None:
    rt, spoken = await make(tools, SlowModel(0.2), RuntimeConfig(model_timeout_s=0.05))
    await rt.on_vendor("Hello?")
    assert spoken[-2:] == [HOLDING_LINE, "What's your best price?"]


async def test_model_dead_fails_call(tools: ToolClient) -> None:
    rt, spoken = await make(
        tools, SlowModel(5), RuntimeConfig(model_timeout_s=0.01, model_hard_timeout_s=0.05)
    )
    await rt.on_vendor("Hello?")
    assert rt.outcome is Outcome.FAILED and spoken[-1] == FAIL_LINE


class BrokenToolModel:
    async def respond(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelReply:
        use = ToolUse("t1", "next_move", {})
        return ModelReply(texts=[], tool_uses=[use], content=[], stop_reason="tool_use")


async def test_tool_outage_holds_retries_then_fails(db: Database) -> None:
    app = create_app(db=db, secret=SECRET)
    calls = {"n": 0}

    async def flaky(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/tools/"):
            calls["n"] += 1
            return httpx.Response(503, json={"detail": "down"})
        transport = httpx.ASGITransport(app=app)
        return await transport.handle_async_request(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(flaky), base_url="http://t") as http:
        rt, spoken = await make(ToolClient(http, SECRET), BrokenToolModel())
        await rt.on_vendor("We charge 60000.")
    assert calls["n"] == 2
    assert HOLDING_LINE in spoken and spoken[-1] == FAIL_LINE
    assert rt.outcome is Outcome.FAILED


class SilentHangupModel:
    async def respond(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelReply:
        use = ToolUse("e1", "end_call", {"outcome": "failed", "reason": "no stock"})
        return ModelReply(texts=[], tool_uses=[use], content=[], stop_reason="tool_use")


async def test_silent_end_call_gets_a_goodbye(tools: ToolClient) -> None:
    from haggle.agent.prompt import GOODBYE_LINE

    rt, spoken = await make(tools, SilentHangupModel())
    await rt.on_vendor("We don't make those.")
    assert rt.outcome is Outcome.FAILED and spoken[-1] == GOODBYE_LINE
