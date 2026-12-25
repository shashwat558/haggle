import argparse
import asyncio
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from haggle.agent.model import ChatModel
from haggle.agent.runtime import AgentRuntime, RuntimeConfig
from haggle.db.repo import Repo
from haggle.db.session import Database
from haggle.domain.models import Brief
from haggle.domain.money import format_minor
from haggle.speech.audio import ulaw_to_pcm16, wav_bytes
from haggle.speech.base import SpeechProvider
from haggle.tools.app import create_app
from haggle.tools.client import ToolClient
from haggle.tools.contracts import CreateCall

SECRET = "console-secret"
QUIT = {"/quit", "/bye", "/hangup", "quit", "exit"}

ReadLine = Callable[[], Awaitable[str | None]]
Write = Callable[[str], None]


@dataclass
class Voice:
    speech: SpeechProvider
    out_dir: Path
    play: bool = False
    files: list[Path] = field(default_factory=list)

    async def say(self, text: str) -> None:
        audio = await self.speech.synthesize(text)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        path = self.out_dir / f"{len(self.files) + 1:02d}.wav"
        path.write_bytes(wav_bytes(ulaw_to_pcm16(audio), 8000))
        self.files.append(path)
        player = shutil.which("aplay")
        if self.play and player:
            await asyncio.to_thread(subprocess.run, [player, "-q", str(path)], check=False)


@dataclass
class ChatResult:
    call_id: str
    outcome: str
    final_total: int | None
    voice_files: list[Path]


async def run_chat(
    brief: Brief,
    model: ChatModel,
    db: Database,
    read_line: ReadLine,
    write: Write,
    voice_for: Callable[[str], Voice | None] = lambda call_id: None,
    config: RuntimeConfig | None = None,
) -> ChatResult:
    app = create_app(db=db, secret=SECRET)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://console"
    ) as http:
        tools = ToolClient(http, SECRET)
        call_id = await tools.create_call(CreateCall(brief=brief, vendor_id="console"))
        voice = voice_for(call_id)
        voice_ok = voice is not None

        async def speak(line: str) -> None:
            nonlocal voice_ok
            write(f"agent  > {line}")
            if voice is not None and voice_ok:
                try:
                    await voice.say(line)
                except httpx.HTTPError as e:
                    voice_ok = False
                    detail = e.response.text[:200] if isinstance(e, httpx.HTTPStatusError) else e
                    write(f"(voice off: {detail})")

        rt = AgentRuntime(tools, model, call_id, brief, speak, config or RuntimeConfig())
        await rt.start()
        while not rt.closed:
            line = await read_line()
            if line is None or line.strip().lower() in QUIT:
                await rt.abandon("vendor hung up (console)")
                break
            if line.strip():
                await rt.on_vendor(line.strip())
        await rt.finish()
    with db.session() as s:
        repo = Repo(s)
        call = repo.get_call(call_id)
        quotes = repo.quotes(call_id)
    outcome = call.outcome.value if call.outcome else "open"
    final = quotes[-1].total if quotes and outcome == "deal" else None
    return ChatResult(call_id, outcome, final, voice.files if voice else [])


async def _stdin_line() -> str | None:
    try:
        return await asyncio.to_thread(input, "vendor > ")
    except EOFError:
        return None


async def main_async(args: argparse.Namespace) -> int:
    from haggle.agent.factory import make_model
    from haggle.settings import get_settings
    from haggle.speech.factory import make_speech

    settings = get_settings()
    brief = Brief.model_validate_json(Path(args.brief).read_text())
    db = Database(settings.database_url)
    async with httpx.AsyncClient(timeout=30) as model_http, httpx.AsyncClient() as speech_http:
        model = make_model(settings, brief, args.model, http=model_http)

        def voice_for(call_id: str) -> Voice | None:
            if not (args.voice or args.play):
                return None
            speech = make_speech(settings, speech_http)
            return Voice(speech, Path(args.audio_dir) / call_id, play=args.play)

        print(
            f"You are the vendor for {brief.quantity} {brief.item}. "
            f"Agent model: {args.model or settings.agent_provider}. Type /quit to hang up.\n"
        )
        result = await run_chat(
            brief,
            model,
            db,
            _stdin_line,
            print,
            voice_for,
            RuntimeConfig(
                model_timeout_s=settings.model_timeout_s, language=settings.agent_language
            ),
        )
    final = format_minor(result.final_total) if result.final_total is not None else "-"
    print(f"\noutcome {result.outcome}, final total {final}")
    print(f"call {result.call_id}")
    print(f"  replay:    make replay CALL={result.call_id}")
    print(f"  dashboard: make serve, then http://localhost:8000/dashboard/calls/{result.call_id}")
    if result.voice_files:
        print(f"  audio:     {result.voice_files[0].parent}")
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description="Play the vendor against the real agent")
    p.add_argument("--brief", default="examples/brief.json")
    p.add_argument("--model", choices=["gemini", "claude", "scripted"], default=None)
    p.add_argument("--voice", action="store_true", help="save each agent line as a wav")
    p.add_argument("--play", action="store_true", help="save and play each line aloud")
    p.add_argument("--audio-dir", default="var/chat")
    sys.exit(asyncio.run(main_async(p.parse_args())))


if __name__ == "__main__":
    main()
