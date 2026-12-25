import asyncio
import math
from collections.abc import AsyncIterator

from haggle.agent.scripted import ScriptedModel
from haggle.db.session import Database
from haggle.domain.models import Brief
from haggle.speech.audio import pack_pcm16, pcm16_to_ulaw
from haggle.speech.base import Transcript
from haggle.talk import run_talk

BRIEF = Brief(customer="Acme", item="office chairs", quantity=10, ceiling_total=5_000_000)
LOUD = pcm16_to_ulaw([int(8000 * math.sin(i / 3)) for i in range(160)])
QUIET = b"\xff" * 160


class FakeSpeech:
    name = "fake"

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.said: list[str] = []

    async def synthesize(self, text: str) -> bytes:
        self.said.append(text)
        return QUIET * 2

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        return Transcript(self.lines.pop(0), 0.95)


class FakeSpeaker:
    def __init__(self) -> None:
        self.played = 0
        self.stops = 0

    async def play(self, audio: bytes) -> None:
        self.played += len(audio)

    async def stop(self) -> None:
        self.stops += 1


async def mic(utterances: int) -> AsyncIterator[bytes]:
    for _ in range(utterances):
        await asyncio.sleep(0.2)
        for frame in [LOUD] * 20 + [QUIET] * 40:
            yield frame
    for _ in range(50):
        yield QUIET
        await asyncio.sleep(0.01)


async def test_talk_runs_the_real_bridge_to_a_deal(db: Database) -> None:
    speech = FakeSpeech(["Yes, 60000 total.", "Best is 45000 total.", "Fine, 41000 total."])
    speaker = FakeSpeaker()
    out: list[str] = []
    result = await run_talk(BRIEF, ScriptedModel(BRIEF), speech, db, mic(3), speaker, out.append)
    assert result.outcome == "deal" and result.final_total == 4_100_000
    assert speaker.played > 0 and "AI assistant" in speech.said[0]
    assert any(line.startswith("vendor > Yes, 60000") for line in out)
    assert len(result.turn_ms) == 3


async def test_mic_ending_mid_call_abandons(db: Database) -> None:
    async def empty() -> AsyncIterator[bytes]:
        return
        yield b""

    result = await run_talk(
        BRIEF, ScriptedModel(BRIEF), FakeSpeech([]), db, empty(), FakeSpeaker(), lambda _: None
    )
    assert result.outcome == "abandoned"


async def test_half_duplex_mutes_the_mic_while_the_agent_plays(db: Database) -> None:
    class LongSpeech(FakeSpeech):
        async def synthesize(self, text: str) -> bytes:
            self.said.append(text)
            return QUIET * 400

    async def instant_mic() -> AsyncIterator[bytes]:
        for frame in [LOUD] * 20 + [QUIET] * 40:
            yield frame

    speech = LongSpeech(["Yes, 60000 total."])
    result = await run_talk(
        BRIEF, ScriptedModel(BRIEF), speech, db, instant_mic(), FakeSpeaker(), lambda _: None
    )
    assert speech.lines == ["Yes, 60000 total."] and result.turn_ms == []


def test_noise_threshold_scales_with_room_noise() -> None:
    from haggle.talk import noise_threshold

    hum = pcm16_to_ulaw([int(1500 * math.sin(i / 3)) for i in range(160)])
    assert noise_threshold([QUIET] * 50) == 500
    assert 2500 < noise_threshold([hum] * 50) < 3500
    assert noise_threshold([]) == 500


def test_a_single_click_does_not_inflate_the_threshold() -> None:
    from haggle.talk import noise_threshold

    click = pcm16_to_ulaw(pack_pcm16([30000] * 160))
    assert noise_threshold([QUIET] * 45 + [click] * 5) == 500
