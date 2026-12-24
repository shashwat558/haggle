import asyncio
import contextlib
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx

from haggle.agent.prompt import CLARIFY_LINE, FAIL_LINE, GOODBYE_LINE, HOLDING_LINE, WALK_AWAY_LINE
from haggle.speech.base import SpeechProvider, StreamingSpeech, Transcript

FIXED_LINES = (HOLDING_LINE, CLARIFY_LINE, FAIL_LINE, GOODBYE_LINE, WALK_AWAY_LINE)


@dataclass
class CachedSpeech:
    inner: SpeechProvider
    max_entries: int = 64
    pinned: tuple[str, ...] = FIXED_LINES
    hits: int = 0
    misses: int = 0
    name: str = ""
    _audio: OrderedDict[str, bytes] = field(default_factory=OrderedDict)

    def __post_init__(self) -> None:
        self.name = self.name or self.inner.name

    async def warm(self) -> int:
        warmed = 0
        for line in self.pinned:
            with contextlib.suppress(httpx.HTTPError):
                await self.synthesize(line)
                warmed += 1
        return warmed

    async def synthesize(self, text: str) -> bytes:
        if text in self._audio:
            self.hits += 1
            self._audio.move_to_end(text)
            return self._audio[text]
        self.misses += 1
        audio = await self.inner.synthesize(text)
        self._store(text, audio)
        return audio

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        if text in self._audio or not isinstance(self.inner, StreamingSpeech):
            yield await self.synthesize(text)
            return
        self.misses += 1
        parts: list[bytes] = []
        async for chunk in self.inner.stream(text):
            parts.append(chunk)
            yield chunk
        self._store(text, b"".join(parts))

    def _store(self, text: str, audio: bytes) -> None:
        self._audio[text] = audio
        self._audio.move_to_end(text)
        while len(self._audio) > self.max_entries:
            oldest = next(k for k in self._audio if k not in self.pinned)
            del self._audio[oldest]

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        return await self.inner.transcribe(ulaw_8k)


def warm_in_background(speech: CachedSpeech) -> asyncio.Task[int]:
    return asyncio.create_task(speech.warm())
