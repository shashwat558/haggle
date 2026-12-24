import base64
from dataclasses import dataclass

import httpx

from haggle.speech.audio import ulaw_to_wav16k
from haggle.speech.base import Transcript

BASE = "https://api.sarvam.ai"


@dataclass
class SarvamSpeech:
    api_key: str
    http: httpx.AsyncClient
    language_code: str = "en-IN"
    tts_model: str = "bulbul:v4-flash"
    stt_model: str = "saaras:v4"
    speaker: str | None = None
    name: str = "sarvam"

    async def synthesize(self, text: str) -> bytes:
        body: dict[str, object] = {
            "text": text,
            "language_code": self.language_code,
            "model": self.tts_model,
            "speech_sample_rate": 8000,
            "output_audio_codec": "mulaw",
        }
        if self.speaker:
            body["speaker"] = self.speaker
        r = await self.http.post(
            f"{BASE}/text-to-speech",
            json=body,
            headers={"api-subscription-key": self.api_key},
            timeout=15,
        )
        r.raise_for_status()
        return b"".join(base64.b64decode(a) for a in r.json()["audios"])

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        r = await self.http.post(
            f"{BASE}/speech-to-text",
            headers={"api-subscription-key": self.api_key},
            data={"model": self.stt_model, "language_code": self.language_code},
            files={"file": ("utterance.wav", ulaw_to_wav16k(ulaw_8k), "audio/wav")},
            timeout=15,
        )
        r.raise_for_status()
        return Transcript(text=str(r.json().get("transcript", "")).strip(), confidence=None)
