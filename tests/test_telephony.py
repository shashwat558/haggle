import asyncio
import base64
import json
import math
from collections.abc import Iterator
from dataclasses import dataclass, field

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from haggle.agent.scripted import ScriptedModel
from haggle.db.repo import Repo
from haggle.db.session import Database
from haggle.domain.models import Brief, Outcome
from haggle.speech.audio import (
    Endpointer,
    pcm16_to_ulaw,
    ulaw_to_pcm16,
    ulaw_to_wav16k,
)
from haggle.speech.base import Transcript
from haggle.speech.elevenlabs import word_confidence
from haggle.telephony.live import MemoryLive, kill_all
from haggle.telephony.server import create_voice_app
from haggle.telephony.twilio_io import media_url, stream_twiml
from haggle.tools.app import create_app
from haggle.tools.client import ToolClient
from haggle.tools.contracts import CreateCall
from haggle.tools.security import signed_headers

SECRET = "voice-secret"
BRIEF = Brief(customer="Acme", item="office chairs", quantity=10, ceiling_total=50_000_00)
LOUD = pcm16_to_ulaw([int(8000 * math.sin(i / 3)) for i in range(160)])
QUIET = b"\xff" * 160


def test_ulaw_roundtrip_is_close() -> None:
    samples = [0, 100, -100, 1000, -1000, 8000, -8000, 30000, -30000]
    decoded = ulaw_to_pcm16(pcm16_to_ulaw(samples))
    for a, b in zip(samples, decoded, strict=True):
        assert abs(a - b) <= max(16, abs(a) * 0.07)


def test_wav_conversion_doubles_rate() -> None:
    wav = ulaw_to_wav16k(QUIET * 10)
    assert wav[:4] == b"RIFF" and len(wav) == 44 + 1600 * 2 * 2


def test_endpointer_segments_speech() -> None:
    ep = Endpointer()
    out = [ep.feed(f) for f in [QUIET] * 5 + [LOUD] * 20 + [QUIET] * 40]
    utterances = [u for u in out if u]
    assert len(utterances) == 1 and len(utterances[0]) >= 20 * 160
    assert [ep.feed(f) for f in [LOUD] * 2 + [QUIET] * 40] == [None] * 42


def test_word_confidence_from_logprobs() -> None:
    words = [
        {"type": "word", "logprob": 0.0},
        {"type": "spacing", "logprob": -9},
        {"type": "word", "logprob": math.log(0.5)},
    ]
    assert word_confidence(words) == 0.75
    assert word_confidence([]) is None


def test_twiml_points_stream_at_media_socket() -> None:
    url = media_url("https://abc.example", "c1")
    assert url == "wss://abc.example/voice/media/c1"
    assert 'url="wss://abc.example/voice/media/c1"' in stream_twiml(url)


async def test_kill_switch_hangs_up_everything_within_two_seconds() -> None:
    reg = MemoryLive({f"c{i}": f"CA{i}" for i in range(20)})
    hung: list[str] = []

    async def hangup(sid: str) -> None:
        await asyncio.sleep(0.2)
        hung.append(sid)

    report = await kill_all(reg, hangup)
    assert report.hung_up == 20 and report.within_budget
    assert reg.calls == {} and reg.kills == 1


async def test_kill_switch_respects_budget_when_hangup_stalls() -> None:
    reg = MemoryLive({"fast": "CA1", "stuck": "CA2"})

    async def hangup(sid: str) -> None:
        if sid == "CA2":
            await asyncio.sleep(30)

    report = await kill_all(reg, hangup)
    assert report.within_budget and report.failed == ("stuck",)


@dataclass
class FakeSpeech:
    lines: list[str]
    name: str = "fake"
    synthesized: list[str] = field(default_factory=list)

    async def synthesize(self, text: str) -> bytes:
        self.synthesized.append(text)
        return QUIET * 2

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        return Transcript(self.lines.pop(0), 0.95)


@dataclass
class Rig:
    client: TestClient
    db: Database
    speech: FakeSpeech
    registry: MemoryLive
    hung: list[str]
    tools: ToolClient


@pytest.fixture
def rig() -> Iterator[Rig]:
    db = Database("sqlite:///:memory:")
    tool_app = create_app(db=db, secret=SECRET)
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=tool_app), base_url="http://t")
    tools = ToolClient(http, SECRET)
    speech = FakeSpeech([])
    registry = MemoryLive()
    hung: list[str] = []

    async def hangup(sid: str) -> None:
        hung.append(sid)

    app = create_voice_app(
        tools=tools,
        speech=speech,
        make_model=ScriptedModel,
        registry=registry,
        hangup=hangup,
        secret=SECRET,
        public_base_url="https://voice.example",
    )
    with TestClient(app) as client:
        yield Rig(client, db, speech, registry, hung, tools)


def create_call(rig: Rig) -> str:
    return rig.client.portal.call(
        rig.tools.create_call,  # type: ignore[union-attr]
        CreateCall(brief=BRIEF, vendor_id="v1"),
    )


def send_frames(ws: WebSocketTestSession, chunk: list[bytes]) -> None:
    for f in chunk:
        ws.send_text(
            json.dumps({"event": "media", "media": {"payload": base64.b64encode(f).decode()}})
        )


def wait_mark(ws: WebSocketTestSession) -> None:
    while ws.receive_json()["event"] != "mark":
        pass


def outcome(rig: Rig, call_id: str) -> Outcome | None:
    with rig.db.session() as s:
        return Repo(s).get_call(call_id).outcome


def test_voice_call_end_to_end(rig: Rig) -> None:
    call_id = create_call(rig)
    rig.speech.lines = [
        "Yes we do, 60000 for all of them.",
        "Best I can do is 45000.",
        "Okay, 41000 works.",
    ]
    with rig.client.websocket_connect(f"/voice/media/{call_id}") as ws:
        ws.send_text(
            json.dumps({"event": "start", "start": {"streamSid": "MZ1", "callSid": "CA1"}})
        )
        wait_mark(ws)
        assert "AI assistant" in rig.speech.synthesized[0]
        assert rig.registry.calls == {call_id: "CA1"}
        for _ in range(3):
            send_frames(ws, [LOUD] * 20 + [QUIET] * 40)
            wait_mark(ws)
        for _ in range(50):
            if rig.hung:
                break
            rig.client.portal.call(asyncio.sleep, 0.05)  # type: ignore[union-attr]
    assert outcome(rig, call_id) is Outcome.DEAL
    assert rig.hung == ["CA1"] and rig.registry.calls == {}
    assert "41000" in rig.speech.synthesized[-1]


def test_telephony_drop_marks_abandoned(rig: Rig) -> None:
    call_id = create_call(rig)
    with rig.client.websocket_connect(f"/voice/media/{call_id}") as ws:
        ws.send_text(
            json.dumps({"event": "start", "start": {"streamSid": "MZ2", "callSid": "CA2"}})
        )
        wait_mark(ws)
    for _ in range(200):
        if outcome(rig, call_id) is not None and not rig.registry.calls:
            break
        rig.client.portal.call(asyncio.sleep, 0.05)  # type: ignore[union-attr]
    assert outcome(rig, call_id) is Outcome.ABANDONED
    assert rig.registry.calls == {}
    with rig.db.session() as s:
        assert Repo(s).quotes(call_id) == []


def test_no_answer_status_closes_call(rig: Rig) -> None:
    call_id = create_call(rig)
    r = rig.client.post(f"/voice/status/{call_id}", data={"CallStatus": "no-answer"})
    assert r.status_code == 200
    assert outcome(rig, call_id) is Outcome.ABANDONED


def test_kill_endpoint_requires_signature_and_hangs_up(rig: Rig) -> None:
    rig.registry.calls = {"a": "CA9"}
    assert rig.client.post("/voice/kill", content=b"{}").status_code == 401
    body = b"{}"
    r = rig.client.post("/voice/kill", content=body, headers=signed_headers(body, SECRET))
    assert r.json()["hung_up"] == 1 and r.json()["within_budget"]
    assert rig.hung == ["CA9"]
