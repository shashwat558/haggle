import argparse
import asyncio
import sys
import time
from pathlib import Path

import httpx

from haggle.agent.prompt import lines_for
from haggle.domain.models import Brief
from haggle.settings import get_settings
from haggle.speech.audio import ulaw_to_pcm16, wav_bytes
from haggle.speech.base import StreamingSpeech
from haggle.speech.factory import make_speech

DEFAULT_LINE = "We can do forty two thousand five hundred for all ten units."


async def run(provider: str | None, brief: Brief, line: str, out: Path) -> int:
    settings = get_settings()
    async with httpx.AsyncClient() as http:
        speech = make_speech(settings, http, provider)
        print(f"provider {speech.name}")
        for text in (lines_for(settings.agent_language).disclosure_for(brief), line):
            t0 = time.perf_counter()
            audio = await speech.synthesize(text)
            tts_ms = round((time.perf_counter() - t0) * 1000)
            t1 = time.perf_counter()
            heard = await speech.transcribe(audio)
            stt_ms = round((time.perf_counter() - t1) * 1000)
            print(f"said   {text}")
            print(f"heard  {heard.text}  (confidence {heard.confidence})")
            print(f"tts {tts_ms} ms, {len(audio)} bytes ulaw 8k; stt {stt_ms} ms")
            if isinstance(speech, StreamingSpeech):
                t2 = time.perf_counter()
                first_ms = None
                async for _ in speech.stream(text):
                    if first_ms is None:
                        first_ms = round((time.perf_counter() - t2) * 1000)
                total_ms = round((time.perf_counter() - t2) * 1000)
                print(f"stream first audio {first_ms} ms, complete {total_ms} ms")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(wav_bytes(ulaw_to_pcm16(audio), 8000))
        print(f"wrote {out}")
    return 0


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--provider", default=None)
    p.add_argument("--brief", default="examples/brief.json")
    p.add_argument("--line", default=DEFAULT_LINE)
    p.add_argument("--out", default="var/speech-check.wav")
    a = p.parse_args()
    try:
        code = asyncio.run(
            run(
                a.provider,
                Brief.model_validate_json(Path(a.brief).read_text()),
                a.line,
                Path(a.out),
            )
        )
    except httpx.HTTPStatusError as e:
        print(f"{e.response.status_code} from {e.request.url.host}: {e.response.text[:300]}")
        code = 1
    except RuntimeError as e:
        print(e)
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
