import json
from typing import Any

import httpx
import pytest

from haggle.agent.factory import make_model
from haggle.agent.gemini import GeminiError, GeminiModel, gemini_tools, to_contents
from haggle.agent.model import ModelRefused
from haggle.agent.prompt import TOOLS
from haggle.agent.runtime import AgentRuntime, RuntimeConfig
from haggle.domain.models import Brief, Outcome
from haggle.settings import Settings
from haggle.tools.client import ToolClient

BRIEF = Brief(customer="Acme", item="office chairs", quantity=10, ceiling_total=5_000_000)


def reply(parts: list[dict[str, Any]], reason: str = "STOP") -> dict[str, Any]:
    return {
        "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": reason}],
        "usageMetadata": {
            "promptTokenCount": 1000,
            "candidatesTokenCount": 20,
            "thoughtsTokenCount": 30,
        },
        "modelVersion": "gemini-test",
    }


def call(name: str, args: dict[str, Any], cid: str | None = None) -> dict[str, Any]:
    fc: dict[str, Any] = {"name": name, "args": args}
    if cid:
        fc["id"] = cid
    return {"functionCall": fc, "thoughtSignature": f"sig-{name}"}


def test_tool_schemas_drop_additional_properties() -> None:
    decls = gemini_tools(TOOLS)[0]["functionDeclarations"]
    assert [d["name"] for d in decls] == [t["name"] for t in TOOLS]
    assert "additionalProperties" not in json.dumps(decls)
    assert "strict" not in json.dumps(decls)


def test_history_round_trips_calls_and_results() -> None:
    model_parts = [call("next_move", {}, "c1")]
    messages = [
        {"role": "user", "content": "(You said) hello"},
        {"role": "user", "content": "Vendor: 60000"},
        {"role": "assistant", "content": model_parts},
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "c1", "content": '{"a": 1}'}],
        },
        {"role": "assistant", "content": [{"text": "How about forty?"}]},
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "c1", "is_error": True, "content": "{}"}
            ],
        },
    ]
    contents = to_contents(messages)
    assert [c["role"] for c in contents] == ["user", "model", "user", "model", "user"]
    assert len(contents[0]["parts"]) == 2
    assert contents[1]["parts"][0]["thoughtSignature"] == "sig-next_move"
    fr = contents[2]["parts"][0]["functionResponse"]
    assert fr == {"name": "next_move", "id": "c1", "response": {"result": {"a": 1}}}
    assert contents[4]["parts"][0]["functionResponse"]["response"] == {"error": {}}


def test_parse_assigns_ids_skips_thoughts_and_costs() -> None:
    m = GeminiModel(api_key="k", price_in_per_mtok=1.0, price_out_per_mtok=10.0)
    r = m.parse(reply([{"text": "hmm", "thought": True}, {"text": "Sure."}, call("next_move", {})]))
    assert r.texts == ["Sure."]
    assert r.tool_uses[0].name == "next_move" and r.tool_uses[0].id.startswith("gem_")
    assert r.content[2]["functionCall"]["id"] == r.tool_uses[0].id
    assert r.input_tokens == 1000 and r.output_tokens == 50
    assert r.cost_usd == pytest.approx((1000 * 1.0 + 50 * 10.0) / 1e6)
    assert r.model == "gemini-test"


def test_refusals_and_malformed_calls() -> None:
    m = GeminiModel(api_key="k")
    with pytest.raises(ModelRefused):
        m.parse({"promptFeedback": {"blockReason": "SAFETY"}})
    with pytest.raises(ModelRefused):
        m.parse(reply([], "PROHIBITED_CONTENT"))
    with pytest.raises(GeminiError):
        m.parse(reply([], "MALFORMED_FUNCTION_CALL"))
    with pytest.raises(GeminiError):
        m.parse({"candidates": []})


async def test_request_shape_and_http_error() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 2:
            return httpx.Response(429, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json=reply([{"text": "Hello."}]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        m = GeminiModel(api_key="secret", model="gemini-x", thinking="minimal", http=http)
        r = await m.respond("sys", [{"role": "user", "content": "hi"}], TOOLS)
        assert r.texts == ["Hello."]
        with pytest.raises(GeminiError, match="429"):
            await m.respond("sys", [{"role": "user", "content": "hi"}], TOOLS)
    req = seen[0]
    assert req.url.path.endswith("/models/gemini-x:generateContent")
    assert req.headers["x-goog-api-key"] == "secret"
    body = json.loads(req.content)
    assert body["systemInstruction"]["parts"][0]["text"] == "sys"
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}
    assert body["toolConfig"]["functionCallingConfig"]["mode"] == "AUTO"


def test_factory_picks_provider_and_defaults() -> None:
    s = Settings(_env_file=None, gemini_api_key="k")
    m = make_model(s, BRIEF)
    assert isinstance(m, GeminiModel)
    assert (m.model, m.thinking) == ("gemini-3.5-flash-lite", "minimal")
    with pytest.raises(RuntimeError, match="GEMINI"):
        make_model(Settings(_env_file=None), BRIEF)


def test_env_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HAGGLE_GEMINI_KEY", "from-env")
    s = Settings(_env_file=None)
    assert s.gemini_api_key is not None
    assert s.gemini_api_key.get_secret_value() == "from-env"


async def test_runtime_negotiates_through_gemini_wire_format(tools: ToolClient) -> None:
    script = iter(
        [
            reply(
                [
                    call(
                        "record_quote",
                        {"unit_price": 6000, "quantity": 10, "inclusions": [], "terms": ""},
                        "q1",
                    )
                ]
            ),
            reply([call("next_move", {}, "n1")]),
            reply([{"text": "Could you do {PRICE} for all ten?"}]),
        ]
    )
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=next(script))

    spoken: list[str] = []

    async def speak(line: str) -> None:
        spoken.append(line)

    from haggle.tools.contracts import CreateCall

    call_id = await tools.create_call(CreateCall(brief=BRIEF, vendor_id="v"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        rt = AgentRuntime(
            tools, GeminiModel(api_key="k", http=http), call_id, BRIEF, speak, RuntimeConfig()
        )
        await rt.start()
        await rt.on_vendor("We can do 60,000 for all ten.")
    assert rt.outcome is not Outcome.FAILED
    assert spoken[-1] == "Could you do 35000 for all ten?"
    last = bodies[-1]["contents"]
    sigs = [p.get("thoughtSignature") for c in last for p in c["parts"]]
    assert "sig-record_quote" in sigs and "sig-next_move" in sigs
    responses = [p["functionResponse"] for c in last for p in c["parts"] if "functionResponse" in p]
    assert [r["name"] for r in responses] == ["record_quote", "next_move"]


def test_text_parts_join_into_one_utterance() -> None:
    r = GeminiModel(api_key="k").parse(
        reply([{"text": "Could you state the total once"}, {"text": "more please?"}])
    )
    assert r.texts == ["Could you state the total once more please?"]


async def test_rate_limiter_waits_for_window() -> None:
    from haggle.agent.gemini import RateLimiter

    lim = RateLimiter(2, window_s=0.2)
    assert await lim.acquire() == 0 and await lim.acquire() == 0
    assert await lim.acquire() > 0
