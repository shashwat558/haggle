import httpx

from haggle.preflight import (
    FAIL,
    OK,
    WARN,
    check_gemini,
    check_speech,
    check_tunnel,
    check_twilio,
    render,
    run_checks,
)
from haggle.settings import Settings


def client(handler) -> httpx.AsyncClient:  # type: ignore[no-untyped-def]
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[arg-type]


async def test_missing_credentials_name_the_variables() -> None:
    async with client(lambda r: httpx.Response(500)) as http:
        s = settings()
        assert "HAGGLE_GEMINI_KEY" in (await check_gemini(s, http)).detail
        assert "ELEVENLABS" in (await check_speech(s, http)).detail
        tw = await check_twilio(s, http)
        assert tw.status == FAIL and "HAGGLE_TWILIO_ACCOUNT_SID" in tw.detail
        assert "ngrok" in (await check_tunnel(s, http)).detail


async def test_library_voice_on_free_plan_suggests_premade() -> None:
    body = {"detail": {"message": "Free users cannot use library voices via the API."}}
    async with client(lambda r: httpx.Response(402, json=body)) as http:
        c = await check_speech(settings(elevenlabs_api_key="k", elevenlabs_voice_id="v"), http)
    assert c.status == FAIL and "cjVigY5qzO86Huf0OWal" in c.detail


async def test_twilio_number_must_belong_to_account() -> None:
    seen: list[httpx.Request] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        if "OutgoingCallerIds" in r.url.path:
            return httpx.Response(200, json={"outgoing_caller_ids": []})
        return httpx.Response(200, json={"incoming_phone_numbers": []})

    s = settings(twilio_account_sid="AC1", twilio_auth_token="t", twilio_from_number="+15550001111")
    async with client(handler) as http:
        c = await check_twilio(s, http)
    assert c.status == FAIL and "verified caller ID" in c.detail
    assert seen[0].url.params["PhoneNumber"] == "+15550001111"
    assert seen[0].headers["authorization"].startswith("Basic ")


async def test_gemini_ok_and_tunnel_warns_without_voice_server() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        return httpx.Response(200 if "googleapis" in r.url.host else 404)

    s = settings(gemini_api_key="k", public_base_url="https://abc.ngrok.app")
    async with client(handler) as http:
        assert (await check_gemini(s, http)).status == OK
        assert (await check_tunnel(s, http)).status == WARN


async def test_run_checks_never_raises_and_renders() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=r)

    s = settings(redis_url="redis://127.0.0.1:1/0", database_url="sqlite:///:memory:")
    async with client(handler) as http:
        checks = await run_checks(s, http)
    assert {c.name for c in checks} >= {"gemini", "speech", "twilio", "redis", "database"}
    text = render(checks)
    assert text.splitlines()[-1].startswith("not ready:")
    assert any(c.name == "database" and c.status == OK for c in checks)


async def test_verified_caller_id_is_accepted_as_from_number() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        if "OutgoingCallerIds" in r.url.path:
            return httpx.Response(200, json={"outgoing_caller_ids": [{"phone_number": "+9198"}]})
        return httpx.Response(200, json={"incoming_phone_numbers": []})

    s = settings(twilio_account_sid="AC1", twilio_auth_token="t", twilio_from_number="+9198")
    async with client(handler) as http:
        c = await check_twilio(s, http)
    assert c.status == OK and "verified caller ID" in c.detail


async def test_key_without_transcription_permission_fails() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("speech-to-text"):
            return httpx.Response(401, json={"detail": {"message": "missing speech_to_text"}})
        return httpx.Response(200, content=b"\xff" * 800)

    async with client(handler) as http:
        c = await check_speech(settings(elevenlabs_api_key="k", elevenlabs_voice_id="v"), http)
    assert c.status == FAIL and "Speech to Text" in c.detail


def test_settings_strip_stray_whitespace() -> None:
    assert settings(twilio_from_number="\t").twilio_from_number == ""
