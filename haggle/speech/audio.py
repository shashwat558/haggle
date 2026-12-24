import io
import math
import struct
import wave
from dataclasses import dataclass, field

FRAME_BYTES = 160
SAMPLE_RATE = 8000
BIAS = 0x84
CLIP = 32635


def _decode_byte(b: int) -> int:
    b = ~b & 0xFF
    sign = b & 0x80
    exponent = (b >> 4) & 0x07
    mantissa = b & 0x0F
    sample = ((mantissa << 3) + BIAS) << exponent
    sample -= BIAS
    return -sample if sign else sample


ULAW_TABLE = tuple(_decode_byte(i) for i in range(256))


def ulaw_to_pcm16(data: bytes) -> list[int]:
    return [ULAW_TABLE[b] for b in data]


def pcm16_to_ulaw(samples: list[int]) -> bytes:
    out = bytearray()
    for s in samples:
        sign = 0x80 if s < 0 else 0
        s = min(abs(s), CLIP) + BIAS
        exponent = max(0, min(7, int(math.log2(s)) - 7))
        mantissa = (s >> (exponent + 3)) & 0x0F
        out.append(~(sign | (exponent << 4) | mantissa) & 0xFF)
    return bytes(out)


def upsample_2x(samples: list[int]) -> list[int]:
    out: list[int] = []
    for i, s in enumerate(samples):
        nxt = samples[i + 1] if i + 1 < len(samples) else s
        out.extend((s, (s + nxt) // 2))
    return out


def pack_pcm16(samples: list[int]) -> bytes:
    return struct.pack(f"<{len(samples)}h", *samples)


def wav_bytes(samples: list[int], rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pack_pcm16(samples))
    return buf.getvalue()


def ulaw_to_wav16k(data: bytes) -> bytes:
    return wav_bytes(upsample_2x(ulaw_to_pcm16(data)), 16000)


def rms(samples: list[int]) -> float:
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def frames(data: bytes, size: int = FRAME_BYTES) -> list[bytes]:
    return [data[i : i + size] for i in range(0, len(data), size)]


@dataclass
class Endpointer:
    threshold: float = 500.0
    start_frames: int = 3
    end_frames: int = 35
    min_frames: int = 10
    max_frames: int = 1500
    speaking: bool = False
    voiced_run: int = 0
    silent_run: int = 0
    buffer: bytearray = field(default_factory=bytearray)
    preroll: list[bytes] = field(default_factory=list)

    def feed(self, frame: bytes) -> bytes | None:
        loud = rms(ulaw_to_pcm16(frame)) >= self.threshold
        if not self.speaking:
            self.preroll = [*self.preroll[-(self.start_frames + 5) :], frame]
            self.voiced_run = self.voiced_run + 1 if loud else 0
            if self.voiced_run >= self.start_frames:
                self.speaking = True
                self.silent_run = 0
                self.buffer = bytearray(b"".join(self.preroll))
            return None
        self.buffer.extend(frame)
        self.silent_run = 0 if loud else self.silent_run + 1
        count = len(self.buffer) // FRAME_BYTES
        if self.silent_run >= self.end_frames or count >= self.max_frames:
            utterance = bytes(self.buffer)
            self.reset()
            return utterance if count >= self.min_frames else None
        return None

    @property
    def started(self) -> bool:
        return self.speaking

    def reset(self) -> None:
        self.speaking = False
        self.voiced_run = 0
        self.silent_run = 0
        self.buffer = bytearray()
        self.preroll = []
