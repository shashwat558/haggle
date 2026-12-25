import httpx

from haggle.agent.guard import guard_speech
from haggle.agent.prompt import HINGLISH, lines_for, system_prompt
from haggle.agent.runtime import AgentRuntime, RuntimeConfig
from haggle.agent.scripted import ScriptedModel
from haggle.db.repo import Repo
from haggle.db.session import Database
from haggle.domain.models import Brief, Outcome
from haggle.events.log import EventLog
from haggle.events.replay import replay
from haggle.speech.elevenlabs import ElevenLabsSpeech
from haggle.tools.client import ToolClient
from haggle.tools.contracts import CreateCall

BRIEF = Brief(customer="Acme", item="office chairs", quantity=10, ceiling_total=50_000_00)


def test_guard_blocks_unauthorized_hindi_amounts() -> None:
    holding = HINGLISH.holding
    assert guard_speech("चालीस हज़ार कर दीजिए", 35_000_00, 10, holding=holding).text == holding
    assert guard_speech("डेढ़ लाख नहीं चलेगा", None, 10, holding=holding).text == holding
    assert guard_speech("पैंतीस हज़ार total कर दीजिए", 35_000_00, 10, holding=holding).ok
    assert guard_speech("जी, 10 chairs का best price बताइए", None, 10, holding=holding).ok


def test_hinglish_prompt_and_lines() -> None:
    prompt = system_prompt(BRIEF, "hinglish")
    assert "Devanagari" in prompt and "digits only" in prompt
    assert "AI assistant" in lines_for("hinglish").disclosure_for(BRIEF)
    assert "{PRICE}" in HINGLISH.deal_for(BRIEF)


async def test_hinglish_negotiation_reaches_deal(tools: ToolClient, db: Database) -> None:
    call_id = await tools.create_call(CreateCall(brief=BRIEF, vendor_id="v1"))
    spoken: list[str] = []

    async def speak(line: str) -> None:
        spoken.append(line)

    rt = AgentRuntime(
        tools, ScriptedModel(BRIEF), call_id, BRIEF, speak, RuntimeConfig(language="hinglish")
    )
    await rt.start()
    assert spoken[0].startswith("नमस्ते जी") and "AI assistant" in spoken[0]
    await rt.on_vendor("हाँ जी, सारे 10 chairs का कुल साठ हज़ार लगेगा")
    await rt.on_vendor("इतना नहीं हो पाएगा, total पैंतालीस हज़ार कर देंगे")
    offered = int("".join(c for c in spoken[-1] if c.isdigit()))
    await rt.on_vendor(f"ठीक है जी, total {offered} में दे देंगे")
    assert rt.closed and rt.outcome is Outcome.DEAL
    assert spoken[-1].startswith("बढ़िया जी") and str(offered) in spoken[-1]
    with db.session() as s:
        repo = Repo(s)
        assert [q.total for q in repo.quotes(call_id)][:2] == [60_000_00, 45_000_00]
        assert replay(EventLog(repo).load(call_id)).ok


async def test_tts_request_carries_language_and_voice_settings() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"\x00" * 960)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        speech = ElevenLabsSpeech(
            "k",
            "v",
            http,
            output_format="pcm_24000",
            language_code="hi",
            voice_settings={"stability": 0.45},
        )
        await speech.synthesize("नमस्ते")
    body = seen[0].read().decode()
    assert seen[0].url.params["output_format"] == "pcm_24000"
    assert '"language_code":"hi"' in body.replace(" ", "")
    assert '"stability":0.45' in body.replace(" ", "")
