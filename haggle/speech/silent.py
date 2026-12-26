from haggle.speech.base import Transcript


class SilentSpeech:
    name = "silent"

    def __init__(self, bytes_per_s: int = 48000) -> None:
        self.gap = b"\x00" * (bytes_per_s // 5)

    async def synthesize(self, text: str) -> bytes:
        return self.gap

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        return Transcript("", 0.0)
