import math
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from haggle.speech.audio import ulaw_to_wav16k
from haggle.speech.base import Transcript

BASE = "https://api.elevenlabs.io/v1"


@dataclass
class ElevenLabsSpeech:
    api_key: str
    voice_id: str
    http: httpx.AsyncClient
    tts_model: str = "eleven_flash_v2_5"
    stt_model: str = "scribe_v2"
    name: str = "elevenlabs"
    stt_api_key: str | None = None
    output_format: str = "ulaw_8000"
    language_code: str | None = None
    voice_settings: dict[str, Any] | None = None

    def _body(self, text: str) -> dict[str, Any]:
        body: dict[str, Any] = {"text": text, "model_id": self.tts_model}
        if self.language_code:
            body["language_code"] = self.language_code
        if self.voice_settings:
            body["voice_settings"] = self.voice_settings
        return body

    async def synthesize(self, text: str) -> bytes:
        r = await self.http.post(
            f"{BASE}/text-to-speech/{self.voice_id}",
            params={"output_format": self.output_format},
            headers={"xi-api-key": self.api_key},
            json=self._body(text),
            timeout=15,
        )
        r.raise_for_status()
        return r.content

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        async with self.http.stream(
            "POST",
            f"{BASE}/text-to-speech/{self.voice_id}/stream",
            params={"output_format": self.output_format},
            headers={"xi-api-key": self.api_key},
            json=self._body(text),
            timeout=15,
        ) as r:
            if r.status_code >= 400:
                await r.aread()
                r.raise_for_status()
            async for chunk in r.aiter_bytes():
                if chunk:
                    yield chunk

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        r = await self.http.post(
            f"{BASE}/speech-to-text",
            headers={"xi-api-key": self.stt_api_key or self.api_key},
            data={"model_id": self.stt_model, "timestamps_granularity": "word"},
            files={"file": ("utterance.wav", ulaw_to_wav16k(ulaw_8k), "audio/wav")},
            timeout=15,
        )
        r.raise_for_status()
        body = r.json()
        return Transcript(
            text=str(body.get("text", "")).strip(),
            confidence=word_confidence(body.get("words") or []),
        )


def word_confidence(words: list[dict[str, object]]) -> float | None:
    probs: list[float] = []
    for w in words:
        lp = w.get("logprob")
        if w.get("type") == "word" and isinstance(lp, int | float):
            probs.append(math.exp(min(0.0, float(lp))))
    if not probs:
        return None
    return round(sum(probs) / len(probs), 3)
