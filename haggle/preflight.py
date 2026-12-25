import asyncio
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from haggle.agent.factory import DEFAULT_MODEL
from haggle.settings import Settings
from haggle.speech.audio import ulaw_to_wav16k

OK, WARN, FAIL = "ok", "warn", "fail"
PREMADE_HINT = "free ElevenLabs plans can't use library voices; try cjVigY5qzO86Huf0OWal (Eric)"


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


async def check_gemini(s: Settings, http: httpx.AsyncClient) -> Check:
    if s.agent_provider != "gemini":
        return Check("gemini", WARN, f"agent provider is {s.agent_provider}, skipped")
    if not s.gemini_api_key:
        return Check("gemini", FAIL, "set HAGGLE_GEMINI_KEY")
    model = s.agent_model or DEFAULT_MODEL["gemini"]
    r = await http.get(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}",
        headers={"x-goog-api-key": s.gemini_api_key.get_secret_value()},
    )
    if r.status_code == 200:
        rpm = s.agent_requests_per_minute
        note = f", capped at {rpm}/min" if rpm else ", no rate cap"
        return Check("gemini", OK, f"{model} available{note}")
    return Check("gemini", FAIL, f"{model}: HTTP {r.status_code} {r.text[:120]}")


async def check_speech(s: Settings, http: httpx.AsyncClient) -> Check:
    if s.speech_provider != "elevenlabs":
        ok = s.speech_provider == "sarvam" and s.sarvam_api_key is not None
        return Check("speech", OK if ok else FAIL, f"provider {s.speech_provider}")
    if not s.elevenlabs_api_key or not s.elevenlabs_voice_id:
        return Check("speech", FAIL, "set HAGGLE_ELEVENLABS_API_KEY and HAGGLE_ELEVENLABS_VOICE_ID")
    r = await http.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{s.elevenlabs_voice_id}",
        params={"output_format": "ulaw_8000"},
        headers={"xi-api-key": s.elevenlabs_api_key.get_secret_value()},
        json={"text": "Hi.", "model_id": "eleven_flash_v2_5"},
    )
    if r.status_code == 200:
        stt_key = s.elevenlabs_stt_api_key or s.elevenlabs_api_key
        heard = await http.post(
            "https://api.elevenlabs.io/v1/speech-to-text",
            headers={"xi-api-key": stt_key.get_secret_value()},
            data={"model_id": "scribe_v2"},
            files={"file": ("check.wav", ulaw_to_wav16k(r.content), "audio/wav")},
        )
        if heard.status_code == 401 and "speech_to_text" in heard.text:
            return Check(
                "speech",
                FAIL,
                "the transcription key lacks the Speech to Text permission; enable it or "
                "set HAGGLE_ELEVENLABS_STT_API_KEY to a key that has it",
            )
        if heard.status_code != 200:
            return Check("speech", FAIL, f"transcription HTTP {heard.status_code}")
        return Check("speech", OK, f"elevenlabs voice {s.elevenlabs_voice_id} speaks and hears")
    if r.status_code == 402 and "library voices" in r.text:
        return Check("speech", FAIL, f"voice {s.elevenlabs_voice_id}: {PREMADE_HINT}")
    if r.status_code == 401:
        return Check("speech", FAIL, "ElevenLabs rejected the API key")
    return Check("speech", FAIL, f"HTTP {r.status_code} {r.text[:120]}")


async def check_twilio(s: Settings, http: httpx.AsyncClient) -> Check:
    missing = [
        name
        for name, value in (
            ("HAGGLE_TWILIO_ACCOUNT_SID", s.twilio_account_sid),
            ("HAGGLE_TWILIO_AUTH_TOKEN", s.twilio_auth_token),
            ("HAGGLE_TWILIO_FROM_NUMBER", s.twilio_from_number),
        )
        if not value
    ]
    if missing:
        return Check("twilio", FAIL, "set " + ", ".join(missing))
    assert s.twilio_account_sid and s.twilio_auth_token and s.twilio_from_number
    base = f"https://api.twilio.com/2010-04-01/Accounts/{s.twilio_account_sid}"
    auth = (s.twilio_account_sid, s.twilio_auth_token.get_secret_value())
    params = {"PhoneNumber": s.twilio_from_number}
    r = await http.get(f"{base}/IncomingPhoneNumbers.json", params=params, auth=auth)
    if r.status_code == 401:
        return Check("twilio", FAIL, "Twilio rejected the account SID / auth token")
    if r.status_code != 200:
        return Check("twilio", FAIL, f"HTTP {r.status_code} {r.text[:120]}")
    if r.json().get("incoming_phone_numbers"):
        return Check("twilio", OK, f"account ok, from Twilio number {s.twilio_from_number}")
    v = await http.get(f"{base}/OutgoingCallerIds.json", params=params, auth=auth)
    if v.status_code == 200 and v.json().get("outgoing_caller_ids"):
        return Check("twilio", OK, f"account ok, from verified caller ID {s.twilio_from_number}")
    return Check(
        "twilio",
        FAIL,
        f"{s.twilio_from_number} is neither a Twilio number on this account nor a verified "
        "caller ID; verify it under Phone Numbers > Verified Caller IDs",
    )


async def check_tunnel(s: Settings, http: httpx.AsyncClient) -> Check:
    url = urlparse(s.public_base_url)
    if url.scheme != "https" or url.hostname in (None, "localhost", "your-tunnel.example"):
        return Check(
            "tunnel", FAIL, "set HAGGLE_PUBLIC_BASE_URL to the https URL from `ngrok http 8001`"
        )
    try:
        r = await http.get(f"{s.public_base_url.rstrip('/')}/voice/live")
    except httpx.HTTPError as e:
        return Check("tunnel", FAIL, f"{s.public_base_url} unreachable: {type(e).__name__}")
    if r.status_code == 200:
        return Check("tunnel", OK, f"{s.public_base_url} reaches the voice server")
    return Check(
        "tunnel", WARN, f"{s.public_base_url} answers {r.status_code}; is `make voice` up?"
    )


async def check_tool_server(s: Settings, http: httpx.AsyncClient) -> Check:
    try:
        r = await http.get(f"{s.tool_server_url.rstrip('/')}/health")
    except httpx.HTTPError:
        return Check("tool server", FAIL, f"nothing at {s.tool_server_url}; run `make serve`")
    status = OK if r.status_code == 200 else FAIL
    return Check("tool server", status, f"{s.tool_server_url} HTTP {r.status_code}")


async def check_redis(s: Settings, http: httpx.AsyncClient) -> Check:
    import redis.asyncio as redis

    client = redis.from_url(s.redis_url, socket_connect_timeout=2)
    try:
        await client.ping()
    except Exception as e:
        hint = "docker run -d -p 6379:6379 redis:7-alpine"
        return Check("redis", FAIL, f"{s.redis_url}: {type(e).__name__}; try `{hint}`")
    finally:
        await client.aclose()  # type: ignore[attr-defined]
    return Check("redis", OK, s.redis_url)


async def check_database(s: Settings, http: httpx.AsyncClient) -> Check:
    from haggle.db.session import Database

    try:
        await asyncio.to_thread(Database, s.database_url)
    except Exception as e:
        return Check("database", FAIL, f"{type(e).__name__}: {e}")
    return Check("database", OK, s.database_url.split("@")[-1])


CHECKS: list[Callable[[Settings, httpx.AsyncClient], Awaitable[Check]]] = [
    check_gemini,
    check_speech,
    check_twilio,
    check_tunnel,
    check_tool_server,
    check_redis,
    check_database,
]


async def run_checks(s: Settings, http: httpx.AsyncClient) -> list[Check]:
    async def guarded(fn: Callable[[Settings, httpx.AsyncClient], Awaitable[Check]]) -> Check:
        name = fn.__name__.removeprefix("check_").replace("_", " ")
        try:
            return await fn(s, http)
        except httpx.HTTPError as e:
            return Check(name, FAIL, f"{type(e).__name__}: {e}")

    return list(await asyncio.gather(*(guarded(fn) for fn in CHECKS)))


def render(checks: list[Check]) -> str:
    mark = {OK: "✓", WARN: "!", FAIL: "✗"}
    width = max(len(c.name) for c in checks)
    lines = [f"{mark[c.status]} {c.name:<{width}}  {c.detail}" for c in checks]
    failed = [c.name for c in checks if c.status == FAIL]
    lines.append("")
    lines.append("ready for a live call" if not failed else "not ready: " + ", ".join(failed))
    return "\n".join(lines)


async def main_async() -> int:
    from haggle.settings import get_settings

    async with httpx.AsyncClient(timeout=20) as http:
        checks = await run_checks(get_settings(), http)
    print(render(checks))
    return 0 if all(c.status != FAIL for c in checks) else 1


def main() -> None:
    sys.exit(asyncio.run(main_async()))


if __name__ == "__main__":
    main()
