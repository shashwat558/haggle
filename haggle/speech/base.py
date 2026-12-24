from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class Transcript:
    text: str
    confidence: float | None


class SpeechProvider(Protocol):
    name: str

    async def synthesize(self, text: str) -> bytes: ...

    async def transcribe(self, ulaw_8k: bytes) -> Transcript: ...


@runtime_checkable
class StreamingSpeech(Protocol):
    def stream(self, text: str) -> AsyncIterator[bytes]: ...
