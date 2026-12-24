from pathlib import Path

from haggle.agent.scripted import ScriptedModel
from haggle.chat import Voice, run_chat
from haggle.db.repo import Repo
from haggle.db.session import Database
from haggle.domain.models import Brief
from haggle.events.log import EventLog
from haggle.events.replay import replay
from haggle.speech.base import Transcript

BRIEF = Brief(customer="Acme", item="office chairs", quantity=10, ceiling_total=5_000_000)


def lines(*items: str | None):  # type: ignore[no-untyped-def]
    queue = list(items)

    async def read() -> str | None:
        return queue.pop(0) if queue else None

    return read


class FakeSpeech:
    name = "fake"

    def __init__(self) -> None:
        self.said: list[str] = []

    async def synthesize(self, text: str) -> bytes:
        self.said.append(text)
        return b"\xff" * 160

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        return Transcript("", None)


async def test_console_chat_reaches_deal_and_persists(db: Database) -> None:
    out: list[str] = []
    result = await run_chat(
        BRIEF,
        ScriptedModel(BRIEF),
        db,
        lines("Yes, 60000 total.", "Best I can do is 45000 total.", "Fine, 41000 total."),
        out.append,
    )
    assert result.outcome == "deal" and result.final_total == 4_100_000
    assert out[0].startswith("agent  > Hi, this is an AI assistant")
    assert "41000" in out[-1]
    with db.session() as s:
        assert replay(EventLog(Repo(s)).load(result.call_id)).ok


async def test_quit_marks_abandoned(db: Database) -> None:
    result = await run_chat(BRIEF, ScriptedModel(BRIEF), db, lines("/quit"), lambda _: None)
    assert result.outcome == "abandoned" and result.final_total is None


async def test_voice_writes_one_wav_per_agent_line(db: Database, tmp_path: Path) -> None:
    speech = FakeSpeech()
    result = await run_chat(
        BRIEF,
        ScriptedModel(BRIEF),
        db,
        lines("We don't sell those, sorry."),
        lambda _: None,
        voice_for=lambda call_id: Voice(speech, tmp_path / call_id),
    )
    assert result.outcome == "failed"
    assert len(result.voice_files) == len(speech.said) >= 2
    assert all(p.read_bytes().startswith(b"RIFF") for p in result.voice_files)


class BrokenSpeech(FakeSpeech):
    async def synthesize(self, text: str) -> bytes:
        import httpx

        request = httpx.Request("POST", "https://tts.test")
        raise httpx.HTTPStatusError(
            "402", request=request, response=httpx.Response(402, text="paid plan", request=request)
        )


async def test_voice_failure_does_not_end_the_call(db: Database, tmp_path: Path) -> None:
    out: list[str] = []
    result = await run_chat(
        BRIEF,
        ScriptedModel(BRIEF),
        db,
        lines("We don't sell those, sorry."),
        out.append,
        voice_for=lambda call_id: Voice(BrokenSpeech(), tmp_path),
    )
    assert result.outcome == "failed"
    assert sum("voice off" in line for line in out) == 1
