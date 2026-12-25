import argparse
import asyncio
import base64
import contextlib
import shutil
import struct
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx

from haggle.agent.model import ChatModel
from haggle.agent.runtime import AgentRuntime, RuntimeConfig
from haggle.db.repo import Repo
from haggle.db.session import Database
from haggle.domain.models import Brief
from haggle.domain.money import format_minor
from haggle.speech.audio import FRAME_BYTES, pack_pcm16, pcm16_to_ulaw, rms, ulaw_to_pcm16
from haggle.speech.base import SpeechProvider
from haggle.telephony.bridge import MediaBridge
from haggle.telephony.live import MemoryLive
from haggle.tools.app import create_app
from haggle.tools.client import ToolClient
from haggle.tools.contracts import CreateCall

SECRET = "talk-secret"
SILENCE = b"\xff" * FRAME_BYTES
RAW_PCM = ["-q", "-f", "S16_LE", "-r", "8000", "-c", "1", "-t", "raw"]


class Speaker(Protocol):
    async def play(self, audio: bytes) -> None: ...

    async def stop(self) -> None: ...


@dataclass
class TalkResult:
    call_id: str
    outcome: str
    final_total: int | None
    turn_ms: list[int]


@dataclass
class AplaySpeaker:
    rate: int = 8000
    proc: asyncio.subprocess.Process | None = None

    async def _ensure(self) -> asyncio.subprocess.Process:
        if self.proc is None or self.proc.returncode is not None:
            args = ["-q", "-f", "S16_LE", "-r", str(self.rate), "-c", "1", "-t", "raw"]
            self.proc = await asyncio.create_subprocess_exec(
                "aplay", *args, stdin=asyncio.subprocess.PIPE
            )
        return self.proc

    async def play(self, audio: bytes) -> None:
        proc = await self._ensure()
        assert proc.stdin is not None
        proc.stdin.write(audio if self.rate != 8000 else pack_pcm16(ulaw_to_pcm16(audio)))
        with contextlib.suppress(ConnectionResetError, BrokenPipeError):
            await proc.stdin.drain()

    async def stop(self) -> None:
        if self.proc is not None and self.proc.returncode is None:
            self.proc.kill()
            await self.proc.wait()
        self.proc = None


def noise_threshold(frames: list[bytes], floor: float = 500.0, factor: float = 3.0) -> float:
    levels = sorted(rms(ulaw_to_pcm16(f)) for f in frames)
    if not levels:
        return floor
    return max(floor, levels[len(levels) // 2] * factor)


async def calibrate(mic: AsyncIterator[bytes], frames: int = 75, skip: int = 25) -> float:
    taken: list[bytes] = []
    async for frame in mic:
        taken.append(frame)
        if len(taken) >= frames:
            break
    return noise_threshold(taken[skip:])


async def arecord_frames(device: str = "default") -> AsyncIterator[bytes]:
    proc = await asyncio.create_subprocess_exec(
        "arecord", "-D", device, *RAW_PCM, stdout=asyncio.subprocess.PIPE
    )
    assert proc.stdout is not None
    try:
        while True:
            raw = await proc.stdout.readexactly(FRAME_BYTES * 2)
            yield pcm16_to_ulaw(list(struct.unpack(f"<{FRAME_BYTES}h", raw)))
    except asyncio.IncompleteReadError:
        return
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


@dataclass
class Printer:
    write: Callable[[str], None]
    shown: int = 0
    runtime: AgentRuntime | None = field(default=None, repr=False)

    def flush(self) -> None:
        if self.runtime is None:
            return
        for who, text in self.runtime.transcript[self.shown :]:
            self.write(f"{who:6} > {text}")
        self.shown = len(self.runtime.transcript)


async def run_talk(
    brief: Brief,
    model: ChatModel,
    speech: SpeechProvider,
    db: Database,
    mic: AsyncIterator[bytes],
    speaker: Speaker,
    write: Callable[[str], None] = print,
    config: RuntimeConfig | None = None,
    half_duplex: bool = True,
    threshold: float | None = None,
    out_rate: int = 8000,
) -> TalkResult:
    app = create_app(db=db, secret=SECRET)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://talk"
    ) as http:
        tools = ToolClient(http, SECRET)
        call_id = await tools.create_call(CreateCall(brief=brief, vendor_id="microphone"))
        printer = Printer(write)

        async def send(message: dict[str, Any]) -> None:
            if message["event"] == "media":
                await speaker.play(base64.b64decode(message["media"]["payload"]))
            elif message["event"] == "clear":
                await speaker.stop()
            printer.flush()

        async def make_runtime(speak: Callable[[str], Awaitable[None]]) -> AgentRuntime:
            rt = AgentRuntime(tools, model, call_id, brief, speak, config or RuntimeConfig())
            printer.runtime = rt
            return rt

        async def no_hangup(_: str) -> None:
            return None

        bridge = MediaBridge(
            call_id=call_id,
            send=send,
            speech=speech,
            tools=tools,
            registry=MemoryLive(),
            hangup=no_hangup,
            make_runtime=make_runtime,
            out_bytes_per_s=out_rate if out_rate == 8000 else out_rate * 2,
            out_frame=FRAME_BYTES if out_rate == 8000 else out_rate * 2 // 50,
        )
        if threshold is not None:
            bridge.endpointer.threshold = threshold
        await bridge.handle({"event": "start", "start": {"streamSid": "local"}})
        try:
            async for frame in mic:
                if bridge.finished:
                    break
                if half_duplex and bridge._agent_playing():
                    frame = SILENCE
                await bridge.handle(
                    {"event": "media", "media": {"payload": base64.b64encode(frame).decode()}}
                )
                printer.flush()
            if bridge.tasks:
                await asyncio.gather(*list(bridge.tasks), return_exceptions=True)
            if not bridge.finished:
                await bridge.on_disconnect("microphone closed")
        except (KeyboardInterrupt, asyncio.CancelledError):
            await bridge.on_disconnect("vendor hung up (talk)")
        printer.flush()
        await speaker.stop()
    with db.session() as s:
        repo = Repo(s)
        call = repo.get_call(call_id)
        quotes = repo.quotes(call_id)
    outcome = call.outcome.value if call.outcome else "open"
    final = quotes[-1].total if quotes and outcome == "deal" else None
    return TalkResult(call_id, outcome, final, list(bridge.turn_ms))


async def main_async(args: argparse.Namespace) -> int:
    from haggle.agent.factory import make_model
    from haggle.agent.prompt import lines_for
    from haggle.settings import get_settings
    from haggle.speech.cache import CachedSpeech
    from haggle.speech.factory import make_speech

    for tool in ("arecord", "aplay"):
        if shutil.which(tool) is None:
            print(f"{tool} not found (install alsa-utils)")
            return 1
    settings = get_settings()
    brief = Brief.model_validate_json(Path(args.brief).read_text())
    db = Database(settings.database_url)
    async with httpx.AsyncClient(timeout=30) as model_http, httpx.AsyncClient() as speech_http:
        out_rate = 8000 if args.phone_quality else 24000
        fmt = "ulaw_8000" if out_rate == 8000 else f"pcm_{out_rate}"
        speech = CachedSpeech(
            make_speech(settings, speech_http, output_format=fmt),
            pinned=lines_for(settings.agent_language).fixed,
        )
        print("warming up the voice...")
        await speech.warm()
        mic = arecord_frames(args.device)
        print("measuring room noise, stay quiet for a second...")
        threshold = args.threshold or await calibrate(mic)
        if threshold > 20000:
            print(
                "the mic is clipping or the room is loud; lower the input volume (turn off "
                "mic boost) in sound settings, keep quiet while it measures, or pass "
                "ARGS='--threshold 3000'"
            )
            return 1
        print(f"speech threshold {threshold:.0f}")
        print(
            f"You are the vendor for {brief.quantity} {brief.item}. Speak after the agent "
            "finishes; use headphones if you can. Ctrl-C hangs up.\n"
        )
        result = await run_talk(
            brief,
            make_model(settings, brief, args.model, http=model_http),
            speech,
            db,
            mic,
            AplaySpeaker(rate=out_rate),
            config=RuntimeConfig(
                model_timeout_s=settings.model_timeout_s,
                stt_threshold=settings.stt_confidence_threshold,
                language=settings.agent_language,
            ),
            half_duplex=not args.full_duplex,
            threshold=threshold,
            out_rate=out_rate,
        )
    final = format_minor(result.final_total) if result.final_total is not None else "-"
    print(f"\noutcome {result.outcome}, final total {final}")
    if result.turn_ms:
        ordered = sorted(result.turn_ms)
        print(f"silence after you stopped: p50 {ordered[len(ordered) // 2]} ms")
    print(f"call {result.call_id}  (make replay CALL={result.call_id})")
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description="Talk to the agent through your mic and speakers")
    p.add_argument("--brief", default="examples/brief.json")
    p.add_argument("--model", choices=["gemini", "claude", "scripted"], default=None)
    p.add_argument("--device", default="default", help="ALSA capture device, e.g. pipewire")
    p.add_argument("--threshold", type=float, default=None, help="skip noise calibration")
    p.add_argument("--phone-quality", action="store_true", help="play 8 kHz audio like a call")
    p.add_argument(
        "--full-duplex", action="store_true", help="keep the mic open while the agent speaks"
    )
    with contextlib.suppress(KeyboardInterrupt):
        sys.exit(asyncio.run(main_async(p.parse_args())))


if __name__ == "__main__":
    main()
