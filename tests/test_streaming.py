import base64
from collections.abc import AsyncIterator
from typing import Any

import httpx

from haggle.speech.audio import FRAME_BYTES
from haggle.speech.base import Transcript
from haggle.speech.cache import CachedSpeech
from haggle.speech.elevenlabs import ElevenLabsSpeech
from haggle.telephony.bridge import MediaBridge
from haggle.telephony.live import MemoryLive


class StreamingFake:
    name = "stream"

    def __init__(self, sizes: list[int]) -> None:
        self.sizes = sizes
        self.streamed = 0

    async def synthesize(self, text: str) -> bytes:
        return b"\xff" * sum(self.sizes)

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        self.streamed += 1
        for n in self.sizes:
            yield b"\xff" * n

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        return Transcript("", None)


class Marks:
    def __init__(self) -> None:
        self.marks: list[tuple[str, int]] = []

    async def mark(self, call_id: str, name: str, value: int) -> None:
        self.marks.append((name, value))


async def test_cache_streams_once_then_serves_whole() -> None:
    inner = StreamingFake([100, 250, 7])
    cached = CachedSpeech(inner, pinned=())
    first = [c async for c in cached.stream("hello")]
    assert [len(c) for c in first] == [100, 250, 7]
    again = [c async for c in cached.stream("hello")]
    assert [len(c) for c in again] == [357] and inner.streamed == 1


async def test_bridge_sends_whole_frames_as_audio_arrives_and_times_the_turn() -> None:
    sent: list[dict[str, Any]] = []

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    marks = Marks()

    async def hangup(sid: str) -> None:
        return None

    async def make_runtime(speak: Any) -> Any:
        raise AssertionError("not used")

    bridge = MediaBridge(
        call_id="c1",
        send=send,
        speech=StreamingFake([100, 250, 7]),
        tools=marks,  # type: ignore[arg-type]
        registry=MemoryLive(),
        hangup=hangup,
        make_runtime=make_runtime,
    )
    bridge.turn_started = 0.0
    await bridge.speak("hi")
    payloads = [base64.b64decode(m["media"]["payload"]) for m in sent if m["event"] == "media"]
    sizes = [len(p) for p in payloads]
    assert sum(sizes) == 357
    assert all(n % FRAME_BYTES == 0 for n in sizes[:-1])
    assert sent[-1]["event"] == "mark"
    names = [n for n, _ in marks.marks]
    assert names == ["first_audio_ms", "turn_ms"] and len(bridge.turn_ms) == 1


async def test_elevenlabs_stream_uses_stream_endpoint() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"\x7f" * 480)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        speech = ElevenLabsSpeech("key", "voice1", http)
        audio = b"".join([c async for c in speech.stream("Hello")])
    assert audio == b"\x7f" * 480
    assert seen[0].url.path == "/v1/text-to-speech/voice1/stream"
    assert seen[0].url.params["output_format"] == "ulaw_8000"


async def test_elevenlabs_stream_raises_on_error() -> None:
    import pytest

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"detail": "paid plan"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        speech = ElevenLabsSpeech("key", "voice1", http)
        with pytest.raises(httpx.HTTPStatusError):
            [c async for c in speech.stream("Hello")]


async def test_transcription_can_use_its_own_key() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen[request.url.path] = request.headers["xi-api-key"]
        if request.url.path.endswith("speech-to-text"):
            return httpx.Response(200, json={"text": "hi", "words": []})
        return httpx.Response(200, content=b"\xff" * 160)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        speech = ElevenLabsSpeech("tts-key", "voice1", http, stt_api_key="stt-key")
        await speech.synthesize("Hello")
        await speech.transcribe(b"\xff" * 1600)
    assert seen["/v1/text-to-speech/voice1"] == "tts-key"
    assert seen["/v1/speech-to-text"] == "stt-key"


def test_settings_read_the_stt_key_alias(monkeypatch: object) -> None:
    import pytest

    from haggle.settings import Settings

    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    monkeypatch.setenv("HAGGLE_ELEVENLABS_API_KEY_FOR_STT", "abc")
    key = Settings(_env_file=None).elevenlabs_stt_api_key
    assert key is not None and key.get_secret_value() == "abc"
