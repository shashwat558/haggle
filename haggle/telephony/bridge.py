import asyncio
import base64
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from haggle.agent.runtime import AgentRuntime
from haggle.speech.audio import FRAME_BYTES, Endpointer, frames
from haggle.speech.base import SpeechProvider, StreamingSpeech
from haggle.telephony.live import Hangup, LiveRegistry
from haggle.tools.client import ToolClient

Send = Callable[[dict[str, Any]], Awaitable[None]]
RuntimeFactory = Callable[[Callable[[str], Awaitable[None]]], Awaitable[AgentRuntime]]


@dataclass
class MediaBridge:
    call_id: str
    send: Send
    speech: SpeechProvider
    tools: ToolClient
    registry: LiveRegistry
    hangup: Hangup
    make_runtime: RuntimeFactory
    endpointer: Endpointer = field(default_factory=Endpointer)
    stream_sid: str | None = None
    call_sid: str | None = None
    runtime: AgentRuntime | None = None
    started_at: float = 0.0
    first_audio_sent: bool = False
    playing_until: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    tasks: set[asyncio.Task[None]] = field(default_factory=set)
    finished: bool = False
    turn_started: float | None = None
    turn_ms: list[int] = field(default_factory=list)
    out_bytes_per_s: int = 8000
    out_frame: int = FRAME_BYTES

    async def handle(self, message: dict[str, Any]) -> None:
        event = message.get("event")
        if event == "start":
            await self._on_start(message["start"])
        elif event == "media" and self.runtime is not None:
            await self._on_media(base64.b64decode(message["media"]["payload"]))
        elif event == "stop":
            await self.on_disconnect("telephony stream stopped")

    async def _on_start(self, start: dict[str, Any]) -> None:
        self.stream_sid = start.get("streamSid")
        self.call_sid = start.get("callSid")
        self.started_at = time.perf_counter()
        if self.call_sid:
            await self.registry.add(self.call_id, self.call_sid)
        self.runtime = await self.make_runtime(self.speak)
        await self.runtime.start()

    async def _on_media(self, payload: bytes) -> None:
        for frame in frames(payload, FRAME_BYTES):
            was_speaking = self.endpointer.started
            utterance = self.endpointer.feed(frame)
            if not was_speaking and self.endpointer.started and self._agent_playing():
                await self._clear()
            if utterance is not None:
                self.turn_started = time.perf_counter()
                task = asyncio.create_task(self._process(utterance))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)

    async def _process(self, utterance: bytes) -> None:
        async with self.lock:
            runtime = self.runtime
            if runtime is None or runtime.closed:
                return
            transcript = await self.speech.transcribe(utterance)
            if not transcript.text:
                return
            audio_ms = len(utterance) * 1000 // 8000
            await runtime.on_vendor(transcript.text, transcript.confidence, audio_ms)
            if runtime.closed:
                await self._finish()

    async def vendor_text(self, text: str) -> None:
        async with self.lock:
            runtime = self.runtime
            if runtime is None or runtime.closed or not text.strip():
                return
            self.turn_started = time.perf_counter()
            await runtime.on_vendor(text.strip(), 1.0, 0)
            if runtime.closed:
                await self._finish()

    async def speak(self, line: str) -> None:
        if isinstance(self.speech, StreamingSpeech):
            chunks = self.speech.stream(line)
        else:
            chunks = self._whole(line)
        pending = b""
        sent = 0
        async for chunk in chunks:
            if sent == 0 and not pending:
                await self._on_first_audio()
            pending += chunk
            usable = len(pending) - len(pending) % self.out_frame
            if usable:
                await self._send_audio(pending[:usable])
                sent += usable
                pending = pending[usable:]
        if pending:
            await self._send_audio(pending)
            sent += len(pending)
        now = time.perf_counter()
        self.playing_until = max(self.playing_until, now) + sent / self.out_bytes_per_s
        await self.send(
            {
                "event": "mark",
                "streamSid": self.stream_sid,
                "mark": {"name": f"line-{int(now * 1000)}"},
            }
        )

    async def _whole(self, line: str) -> AsyncIterator[bytes]:
        yield await self.speech.synthesize(line)

    async def _on_first_audio(self) -> None:
        now = time.perf_counter()
        if not self.first_audio_sent:
            self.first_audio_sent = True
            await self._mark("first_audio_ms", int((now - self.started_at) * 1000))
        if self.turn_started is not None:
            ms = int((now - self.turn_started) * 1000)
            self.turn_started = None
            self.turn_ms.append(ms)
            await self._mark("turn_ms", ms)

    async def _mark(self, name: str, value: int) -> None:
        with contextlib.suppress(Exception):
            await self.tools.mark(self.call_id, name, value)

    async def _send_audio(self, audio: bytes) -> None:
        for chunk in frames(audio, self.out_frame * 25):
            await self.send(
                {
                    "event": "media",
                    "streamSid": self.stream_sid,
                    "media": {"payload": base64.b64encode(chunk).decode()},
                }
            )

    def _agent_playing(self) -> bool:
        return time.perf_counter() < self.playing_until

    async def _clear(self) -> None:
        self.playing_until = 0.0
        await self.send({"event": "clear", "streamSid": self.stream_sid})

    async def _finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        remaining = self.playing_until - time.perf_counter()
        if remaining > 0:
            await asyncio.sleep(min(remaining, 10))
        if self.runtime is not None:
            await self.runtime.finish()
        if self.call_sid:
            with contextlib.suppress(Exception):
                await self.hangup(self.call_sid)
        await self.registry.remove(self.call_id)

    async def on_disconnect(self, reason: str) -> None:
        for t in list(self.tasks):
            t.cancel()
        if self.runtime is not None and not self.runtime.closed:
            await self.runtime.abandon(reason)
        if not self.finished:
            self.finished = True
            if self.runtime is not None:
                await self.runtime.finish()
            await self.registry.remove(self.call_id)

    async def kill(self) -> None:
        await self.on_disconnect("kill switch")
