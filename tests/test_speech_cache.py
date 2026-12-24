import httpx

from haggle.agent.prompt import HOLDING_LINE
from haggle.speech.base import Transcript
from haggle.speech.cache import FIXED_LINES, CachedSpeech


class CountingSpeech:
    name = "count"

    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[str] = []
        self.fail_on = fail_on

    async def synthesize(self, text: str) -> bytes:
        self.calls.append(text)
        if text == self.fail_on:
            raise httpx.ConnectError("down")
        return text.encode()

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        return Transcript("x", 1.0)


async def test_warm_then_fixed_lines_never_hit_the_provider() -> None:
    inner = CountingSpeech()
    cached = CachedSpeech(inner)
    assert await cached.warm() == len(FIXED_LINES)
    assert await cached.synthesize(HOLDING_LINE) == HOLDING_LINE.encode()
    assert inner.calls.count(HOLDING_LINE) == 1 and cached.hits == 1


async def test_lru_evicts_dynamic_lines_but_keeps_pinned() -> None:
    inner = CountingSpeech()
    cached = CachedSpeech(inner, max_entries=len(FIXED_LINES) + 2)
    await cached.warm()
    for i in range(5):
        await cached.synthesize(f"line {i}")
    await cached.synthesize(HOLDING_LINE)
    assert inner.calls.count(HOLDING_LINE) == 1
    await cached.synthesize("line 0")
    assert inner.calls.count("line 0") == 2


async def test_warm_survives_provider_errors() -> None:
    cached = CachedSpeech(CountingSpeech(fail_on=HOLDING_LINE))
    assert await cached.warm() == len(FIXED_LINES) - 1
    assert cached.name == "count"
