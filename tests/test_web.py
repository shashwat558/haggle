import math
import struct
import time

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from haggle.agent.scripted import ScriptedModel
from haggle.db.session import Database
from haggle.domain.models import Brief
from haggle.speech.base import Transcript
from haggle.web.app import WebConfig, create_web_app, pcm_to_ulaw_frames
from haggle.web.auth import check_password, hash_password, sign, unsign

SECRET = "web-secret"
CALL = {
    "customer": "Acme",
    "item": "office chairs",
    "quantity": 10,
    "budget_rupees": 50000,
    "must_have_terms": ["delivery included"],
    "language": "en",
}


class FakeSpeech:
    name = "fake"

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.said: list[str] = []

    async def synthesize(self, text: str) -> bytes:
        self.said.append(text)
        return b"\x00\x00" * 480

    async def transcribe(self, ulaw_8k: bytes) -> Transcript:
        return Transcript(self.lines.pop(0) if self.lines else "", 0.95)


def make_client(speech: FakeSpeech | None = None, **overrides: object) -> TestClient:
    db = Database("sqlite:///:memory:")
    config = WebConfig(secret=SECRET, **overrides)  # type: ignore[arg-type]
    voice = speech or FakeSpeech([])

    def model(brief: Brief) -> ScriptedModel:
        return ScriptedModel(brief)

    return TestClient(create_web_app(db, config, lambda _: voice, model))


def signed_in(client: TestClient, email: str = "a@example.com") -> TestClient:
    r = client.post(
        "/api/auth/signup", json={"name": "Asha", "email": email, "password": "password123"}
    )
    assert r.status_code == 200, r.text
    return client


def pcm(level: int, frames: int) -> bytes:
    samples = [int(level * math.sin(i / 3)) for i in range(160 * frames)]
    return struct.pack(f"<{len(samples)}h", *samples)


def test_passwords_hash_and_verify() -> None:
    stored = hash_password("correct horse")
    assert stored.startswith("scrypt$") and "correct" not in stored
    assert check_password("correct horse", stored)
    assert not check_password("wrong", stored)
    assert not check_password("x", "garbage")


def test_tokens_expire_and_reject_tampering() -> None:
    token = sign({"uid": "u1"}, SECRET, 60, now=1000)
    assert unsign(token, SECRET, now=1010) == {"uid": "u1", "exp": 1060}
    assert unsign(token, SECRET, now=2000) is None
    assert unsign(token, "other", now=1010) is None
    assert unsign(token[:-2] + "xx", SECRET, now=1010) is None
    assert unsign(None, SECRET) is None


def test_signup_login_logout_flow() -> None:
    client = make_client()
    assert client.get("/api/auth/me").status_code == 401
    signed_in(client)
    assert client.get("/api/auth/me").json()["name"] == "Asha"
    dup = client.post(
        "/api/auth/signup", json={"name": "B", "email": "A@example.com", "password": "password123"}
    )
    assert dup.status_code == 409
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401
    bad = client.post("/api/auth/login", json={"email": "a@example.com", "password": "nope"})
    assert bad.status_code == 401
    ok = client.post("/api/auth/login", json={"email": "a@example.com", "password": "password123"})
    assert ok.status_code == 200 and client.get("/api/auth/me").status_code == 200


def test_signup_can_be_closed_and_validates_email() -> None:
    assert (
        make_client(allow_signup=False)
        .post("/api/auth/signup", json={"name": "x", "email": "x@y.io", "password": "password123"})
        .status_code
        == 403
    )
    r = make_client().post(
        "/api/auth/signup", json={"name": "x", "email": "nope", "password": "password123"}
    )
    assert r.status_code == 422


def test_config_says_phone_calls_are_off() -> None:
    data = make_client().get("/api/config").json()
    assert data["phone_calls"]["enabled"] is False and "Twilio" in data["phone_calls"]["reason"]
    assert data["calls_left_today"] is None


def test_calls_are_private_to_their_owner() -> None:
    owner = signed_in(make_client())
    call_id = owner.post("/api/calls", json=CALL).json()["call_id"]
    assert [c["id"] for c in owner.get("/api/calls").json()] == [call_id]
    detail = owner.get(f"/api/calls/{call_id}").json()
    assert detail["brief"]["ceiling_total"] == 5_000_000 and detail["event_log"][0]["kind"]
    owner.post("/api/auth/logout")
    signed_in(owner, "b@example.com")
    assert owner.get("/api/calls").json() == []
    assert owner.get(f"/api/calls/{call_id}").status_code == 404
    assert owner.post(f"/api/calls/{call_id}/ticket").status_code == 404


def test_daily_limit() -> None:
    client = signed_in(make_client(daily_call_limit=1))
    assert client.post("/api/calls", json=CALL).status_code == 200
    assert client.post("/api/calls", json=CALL).status_code == 429
    assert client.get("/api/config").json()["calls_left_today"] == 0


def receive_until_ended(ws: object, limit: int = 400) -> list[dict[str, object]]:
    seen: list[dict[str, object]] = []
    for _ in range(limit):
        msg = ws.receive()  # type: ignore[attr-defined]
        if msg.get("type") == "websocket.close":
            break
        if msg.get("text"):
            import json

            data = json.loads(msg["text"])
            seen.append(data)
            if data.get("type") == "ended":
                break
    return seen


def test_text_mode_negotiates_to_a_deal_and_streams_db_events() -> None:
    client = signed_in(make_client())
    call_id = client.post("/api/calls", json=CALL).json()["call_id"]
    ticket = client.post(f"/api/calls/{call_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/ws/talk/{call_id}?ticket={ticket}") as ws:
        ws.send_json({"mode": "text"})
        for line in ["Yes, 60000 total.", "Best is 45000 total.", "Fine, 41000 total."]:
            time.sleep(0.4)
            ws.send_json({"type": "say", "text": line})
        seen = receive_until_ended(ws)
    kinds = {m["kind"] for m in seen if m["type"] == "event"}
    assert {"started", "spoke", "decided", "vendor_offered", "closed"} <= kinds
    assert seen[-1]["type"] == "ended"
    detail = client.get(f"/api/calls/{call_id}").json()
    assert detail["call"]["outcome"] == "deal"
    assert detail["final_quote"]["total"] == 4_100_000
    listed = client.get("/api/calls").json()[0]
    assert listed["final_total"] == 4_100_000 and listed["first_quote"] == 6_000_000


def test_voice_mode_calibrates_then_hears_the_vendor() -> None:
    speech = FakeSpeech(["Yes, 60000 total."])
    client = signed_in(make_client(speech))
    call_id = client.post("/api/calls", json=CALL).json()["call_id"]
    ticket = client.post(f"/api/calls/{call_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/ws/talk/{call_id}?ticket={ticket}") as ws:
        ws.send_json({"mode": "voice"})
        ws.send_bytes(pcm(200, 60))
        time.sleep(1.0)
        ws.send_bytes(pcm(9000, 20) + pcm(0, 40))
        time.sleep(1.0)
        ws.send_json({"type": "hangup"})
        seen = receive_until_ended(ws)
    calibrated = [m for m in seen if m["type"] == "calibrated"]
    assert calibrated and 500 <= calibrated[0]["threshold"] <= 6000  # type: ignore[operator]
    spoke = [m["payload"] for m in seen if m.get("kind") == "spoke"]
    assert any(p["speaker"] == "vendor" and "60000" in p["text"] for p in spoke)  # type: ignore[index,operator]
    assert client.get(f"/api/calls/{call_id}").json()["call"]["outcome"] == "abandoned"


def test_socket_rejects_bad_or_reused_tickets() -> None:
    client = signed_in(make_client())
    call_id = client.post("/api/calls", json=CALL).json()["call_id"]
    with (
        pytest.raises(WebSocketDisconnect) as bad,
        client.websocket_connect(f"/ws/talk/{call_id}?ticket=forged") as ws,
    ):
        ws.receive_json()
    assert bad.value.code == 4401
    ticket = client.post(f"/api/calls/{call_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/ws/talk/{call_id}?ticket={ticket}") as ws:
        ws.send_json({"mode": "text"})
        ws.send_json({"type": "hangup"})
        receive_until_ended(ws)
    again = client.post(f"/api/calls/{call_id}/ticket").json()["ticket"]
    with (
        pytest.raises(WebSocketDisconnect) as used,
        client.websocket_connect(f"/ws/talk/{call_id}?ticket={again}") as ws,
    ):
        ws.receive_json()
    assert used.value.code == 4409


def test_pcm_frames_convert_to_ulaw() -> None:
    frames = pcm_to_ulaw_frames(pcm(1000, 3) + b"\x01")
    assert len(frames) == 3 and all(len(f) == 160 for f in frames)


def test_silent_speech_still_negotiates_by_text() -> None:
    from haggle.speech.silent import SilentSpeech

    db = Database("sqlite:///:memory:")
    silent = SilentSpeech()
    app = create_web_app(db, WebConfig(secret=SECRET), lambda _: silent, ScriptedModel)
    client = signed_in(TestClient(app))
    call_id = client.post("/api/calls", json=CALL).json()["call_id"]
    ticket = client.post(f"/api/calls/{call_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/ws/talk/{call_id}?ticket={ticket}") as ws:
        ws.send_json({"mode": "text"})
        for line in ["Yes, 60000 total.", "Best is 45000 total.", "Fine, 41000 total."]:
            time.sleep(0.4)
            ws.send_json({"type": "say", "text": line})
        receive_until_ended(ws)
    assert client.get(f"/api/calls/{call_id}").json()["call"]["outcome"] == "deal"
