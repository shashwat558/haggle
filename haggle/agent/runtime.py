import asyncio
import contextlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx

from haggle.agent.guard import guard_speech
from haggle.agent.model import ChatModel, ModelRefused, ModelReply, ToolUse
from haggle.agent.prompt import TOOLS, lines_for, system_prompt
from haggle.domain.models import Brief, CallState, Outcome, Speaker
from haggle.domain.money import to_major, to_minor
from haggle.domain.quotes import read_quote
from haggle.tools.client import ToolClient, ToolServerError
from haggle.tools.contracts import ToolResponse

Speak = Callable[[str], Awaitable[None]]
MONEY_KEYS = frozenset(
    {
        "ceiling_total",
        "total",
        "headroom",
        "unit_price",
        "authorized_price",
        "authorized_unit_price",
        "max_concession",
    }
)


@dataclass(frozen=True)
class RuntimeConfig:
    model_timeout_s: float = 3.0
    model_hard_timeout_s: float = 30.0
    chain_next_move: bool = True
    auto_close_deal: bool = True
    prerecord_quotes: bool = True
    stt_threshold: float = 0.6
    max_steps: int = 8
    max_domain_errors: int = 3
    language: str = "en"


@dataclass
class TurnStats:
    model_ms: list[int] = field(default_factory=list)
    tool_ms: list[int] = field(default_factory=list)
    cost_usd: float = 0.0
    blocked_lines: int = 0
    holding_lines: int = 0


class CallFailed(Exception):
    pass


def to_model_view(value: Any, key: str | None = None) -> Any:
    if isinstance(value, dict):
        return {k: to_model_view(v, k) for k, v in value.items() if k != "ceiling_total"}
    if isinstance(value, list):
        return [to_model_view(v) for v in value]
    if key in MONEY_KEYS and isinstance(value, int) and not isinstance(value, bool):
        major = to_major(value)
        return int(major) if major == major.to_integral_value() else float(major)
    return value


def from_model_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    out = dict(args)
    for key in ("total", "unit_price"):
        if key in out and isinstance(out[key], int | float):
            out[key] = to_minor(Decimal(str(out[key])))
    return out


class AgentRuntime:
    def __init__(
        self,
        tools: ToolClient,
        model: ChatModel,
        call_id: str,
        brief: Brief,
        speak: Speak,
        config: RuntimeConfig | None = None,
    ) -> None:
        self.tools = tools
        self.model = model
        self.call_id = call_id
        self.brief = brief
        self.speak_out = speak
        self.config = config or RuntimeConfig()
        self.messages: list[dict[str, Any]] = []
        self.lines = lines_for(self.config.language)
        self.system = system_prompt(brief, self.config.language)
        self.seq = 0
        self.authorized: int | None = None
        self.our_totals: list[int] = []
        self.last_quote_total: int | None = None
        self.state = CallState.DIAL
        self.closed = False
        self.outcome: Outcome | None = None
        self.domain_errors = 0
        self.stats = TurnStats()
        self.transcript: list[tuple[str, str]] = []

    def next_seq(self) -> int:
        self.seq += 1
        return self.seq

    async def start(self) -> None:
        await self.tools.transition(self.call_id, CallState.DISCLOSE)
        line = self.lines.disclosure_for(self.brief)
        await self.tools.turn(self.call_id, self.next_seq(), Speaker.AGENT, line, disclosure=True)
        await self.tools.transition(self.call_id, CallState.QUALIFY)
        self.state = CallState.QUALIFY
        self.messages.append({"role": "user", "content": f"(You said) {line}"})
        await self._emit(line)

    async def on_vendor(
        self, text: str, stt_confidence: float | None = None, audio_ms: int = 0
    ) -> None:
        if self.closed:
            return
        try:
            await self._handle_vendor(text, stt_confidence, audio_ms)
        except CallFailed as e:
            await self._fail(str(e))

    async def abandon(self, reason: str) -> None:
        if self.closed:
            return
        self.closed = True
        self.outcome = Outcome.ABANDONED
        await self.tools.close(self.call_id, Outcome.ABANDONED, reason)

    async def _handle_vendor(self, text: str, conf: float | None, audio_ms: int) -> None:
        seq = self.next_seq()
        await self.tools.turn(
            self.call_id, seq, Speaker.VENDOR, text, stt_confidence=conf, audio_ms=audio_ms
        )
        self.transcript.append(("vendor", text))
        if conf is not None and conf < self.config.stt_threshold:
            await self._say(self.lines.clarify)
            return
        if self.state is CallState.QUALIFY:
            await self.tools.transition(self.call_id, CallState.OPEN)
            self.state = CallState.OPEN
        content = f"Vendor: {text}"
        if self.config.prerecord_quotes:
            note = await self._prerecord(text)
            if self.closed:
                return
            if note is not None:
                content += f"\n[system] {json.dumps(to_model_view(note))}"
        self.messages.append({"role": "user", "content": content})
        await self._agent_loop()

    async def _prerecord(self, text: str) -> dict[str, Any] | None:
        if self.state not in (CallState.OPEN, CallState.NEGOTIATE, CallState.CONFIRM):
            return None
        quote = read_quote(
            text,
            self.brief.quantity,
            self.brief.item,
            last_total=self.last_quote_total,
            our_totals=tuple(self.our_totals),
        )
        if quote is None:
            return None
        response = await self._invoke("record_quote", quote.as_args())
        if not response.ok or response.result is None:
            return None
        result = dict(response.result)
        self._absorb("record_quote", result)
        await self._after_quote(result)
        return {"record_quote": result}

    async def _agent_loop(self) -> None:
        for _ in range(self.config.max_steps):
            reply = await self._call_model()
            self.messages.append({"role": "assistant", "content": reply.content})
            for t in reply.texts:
                await self._say(t)
            if not reply.tool_uses:
                return
            if not reply.texts and any(u.name == "end_call" for u in reply.tool_uses):
                await self._say(self.lines.goodbye)
            results = [await self._run_tool(u) for u in reply.tool_uses]
            self.messages.append({"role": "user", "content": results})
            if self.closed:
                return
        raise CallFailed("agent exceeded step limit")

    async def _call_model(self) -> ModelReply:
        last_error: Exception | None = None
        for attempt in range(2):
            started = time.perf_counter()
            task = asyncio.ensure_future(self.model.respond(self.system, self.messages, TOOLS))
            try:
                try:
                    reply = await asyncio.wait_for(
                        asyncio.shield(task), self.config.model_timeout_s
                    )
                except TimeoutError:
                    await self._say(self.lines.holding, holding=True)
                    reply = await asyncio.wait_for(task, self.config.model_hard_timeout_s)
            except (TimeoutError, ModelRefused) as e:
                task.cancel()
                last_error = e
            except Exception as e:
                last_error = e
            else:
                self.stats.model_ms.append(int((time.perf_counter() - started) * 1000))
                self.stats.cost_usd += reply.cost_usd
                return reply
            if attempt == 0:
                await self._say(self.lines.holding, holding=True)
        raise CallFailed(f"model unavailable: {last_error!r}")

    async def _invoke(self, name: str, args: dict[str, Any]) -> ToolResponse:
        seq = self.next_seq()
        for attempt in range(2):
            started = time.perf_counter()
            try:
                response = await self.tools.tool(self.call_id, seq, name, args)
                self.stats.tool_ms.append(int((time.perf_counter() - started) * 1000))
                return response
            except (ToolServerError, httpx.HTTPError) as e:
                if isinstance(e, ToolServerError) and e.status < 500 and e.status != 429:
                    raise CallFailed(f"tool {name} rejected: {e}") from e
                if attempt == 0:
                    await self._say(self.lines.holding, holding=True)
        raise CallFailed(f"tool {name} failed twice")

    async def _run_tool(self, use: ToolUse) -> dict[str, Any]:
        response = await self._invoke(use.name, from_model_args(use.name, use.input))
        if not response.ok:
            self.domain_errors += 1
            if self.domain_errors >= self.config.max_domain_errors:
                raise CallFailed(f"too many tool errors, last: {response.error}")
            err = response.error.model_dump() if response.error else {}
            return {
                "type": "tool_result",
                "tool_use_id": use.id,
                "is_error": True,
                "content": json.dumps(err),
            }
        self.domain_errors = 0
        result = dict(response.result or {})
        self._absorb(use.name, result)
        if use.name == "record_quote":
            await self._after_quote(result)
        elif use.name == "next_move":
            await self._act_on_move(result, result)
        return {
            "type": "tool_result",
            "tool_use_id": use.id,
            "content": json.dumps(to_model_view(result)),
        }

    async def _after_quote(self, result: dict[str, Any]) -> None:
        if not self.config.chain_next_move:
            return
        chained = await self._invoke("next_move", {})
        if chained.ok and chained.result is not None:
            self._absorb("next_move", chained.result)
            result["next_move"] = chained.result
            await self._act_on_move(chained.result, result)
        elif chained.error is not None:
            result["next_move_error"] = chained.error.model_dump()

    async def _act_on_move(self, move: dict[str, Any], into: dict[str, Any]) -> None:
        if not self.config.auto_close_deal:
            return
        action = move.get("action")
        if action == "accept":
            line, outcome, reason = (
                self.lines.deal_for(self.brief),
                "deal",
                "vendor stated the agreed total, agent repeated it",
            )
        elif action == "walk_away":
            line, outcome, reason = self.lines.walk_away, "walk_away", str(move.get("reason", ""))
        else:
            return
        await self._say(line)
        response = await self._invoke("end_call", {"outcome": outcome, "reason": reason})
        if response.ok and response.result is not None:
            self._absorb("end_call", response.result)
            into["closed"] = response.result

    def _absorb(self, name: str, result: dict[str, Any]) -> None:
        if name == "next_move":
            self.authorized = result.get("authorized_price")
            if self.authorized is not None and self.authorized not in self.our_totals:
                self.our_totals.append(self.authorized)
        if name == "record_quote" and isinstance(result.get("total"), int):
            self.last_quote_total = result["total"]
        if "state" in result:
            self.state = CallState(result["state"])
        if name == "end_call":
            self.closed = True
            self.outcome = Outcome(result["outcome"])

    async def _say(self, text: str, *, holding: bool = False) -> None:
        verdict = guard_speech(
            text, self.authorized, self.brief.quantity, self.brief.item, self.lines.holding
        )
        if not verdict.ok:
            self.stats.blocked_lines += 1
        line = verdict.text
        if holding or line == self.lines.holding:
            self.stats.holding_lines += 1
        try:
            await self.tools.turn(self.call_id, self.next_seq(), Speaker.AGENT, line)
        except ToolServerError as e:
            if e.status == 409:
                self.stats.blocked_lines += 1
                line = self.lines.holding
                await self.tools.turn(self.call_id, self.next_seq(), Speaker.AGENT, line)
            else:
                raise
        await self._emit(line)

    async def _emit(self, line: str) -> None:
        self.transcript.append(("agent", line))
        await self.speak_out(line)

    async def _fail(self, reason: str) -> None:
        if self.closed:
            return
        self.closed = True
        self.outcome = Outcome.FAILED
        try:
            await self._emit(self.lines.fail)
            await self.tools.close(self.call_id, Outcome.FAILED, reason)
        except (ToolServerError, httpx.HTTPError):
            pass

    async def finish(self) -> None:
        cost_micro = int(self.stats.cost_usd * 1_000_000)
        for name, value in (
            ("cost_microusd", cost_micro),
            ("model_p50_ms", _p50(self.stats.model_ms)),
            ("tool_p50_ms", _p50(self.stats.tool_ms)),
        ):
            with contextlib.suppress(ToolServerError):
                await self.tools.mark(self.call_id, name, value)


def _p50(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[len(ordered) // 2]
