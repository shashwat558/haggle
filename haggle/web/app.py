import asyncio
import base64
import contextlib
import logging
import re
import struct
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from starlette.websockets import WebSocketDisconnect, WebSocketState

from haggle.agent.model import ChatModel
from haggle.agent.runtime import AgentRuntime, RuntimeConfig
from haggle.dashboard.report import call_report
from haggle.db.repo import NotFound, Repo
from haggle.db.schema import BriefRow, CallRow, QuoteRow
from haggle.db.session import Database
from haggle.domain.models import Brief, new_id
from haggle.speech.audio import FRAME_BYTES, pcm16_to_ulaw
from haggle.speech.base import SpeechProvider
from haggle.speech.silent import SilentSpeech
from haggle.talk import noise_threshold
from haggle.telephony.bridge import MediaBridge
from haggle.telephony.live import MemoryLive
from haggle.tools.app import create_app
from haggle.tools.client import ToolClient
from haggle.tools.contracts import CreateCall
from haggle.web.auth import check_password, hash_password, sign, unsign
from haggle.web.schema import UserRow, WebCallRow

log = logging.getLogger("haggle.web")

COOKIE = "haggle_session"
SESSION_TTL = 14 * 24 * 3600
TICKET_TTL = 120
TOOL_SECRET = new_id()
SILENCE = b"\xff" * FRAME_BYTES
CALIBRATION_FRAMES = 60
ECHO_TAIL_S = 0.35
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LANGUAGES = {"en": "English", "hinglish": "Hinglish"}


@dataclass
class WebConfig:
    secret: str
    origins: list[str] = field(default_factory=lambda: ["http://localhost:3000"])
    daily_call_limit: int = 8
    max_call_s: int = 300
    max_live_calls: int = 4
    allow_signup: bool = True
    secure_cookies: bool = False
    phone_ready: bool = False
    speech_name: str = "elevenlabs"
    model_name: str = "scripted"
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)


SpeechFactory = Callable[[str], SpeechProvider]
ModelFactory = Callable[[Brief], ChatModel]


class SignupIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=320)
    password: str = Field(min_length=8, max_length=200)


class LoginIn(BaseModel):
    email: str
    password: str


class CallIn(BaseModel):
    customer: str = Field(min_length=1, max_length=200)
    item: str = Field(min_length=2, max_length=300)
    quantity: int = Field(ge=1, le=100_000)
    budget_rupees: int = Field(ge=100, le=100_000_000)
    must_have_terms: list[str] = Field(default_factory=list, max_length=5)
    language: str = Field(default="en", pattern=r"^(en|hinglish)$")


def pcm_to_ulaw_frames(data: bytes) -> list[bytes]:
    usable = len(data) - len(data) % 2
    samples = list(struct.unpack(f"<{usable // 2}h", data[:usable]))
    ulaw = pcm16_to_ulaw(samples)
    return [ulaw[i : i + FRAME_BYTES] for i in range(0, len(ulaw), FRAME_BYTES)]


def public_user(row: UserRow) -> dict[str, Any]:
    return {"id": row.id, "email": row.email, "name": row.name}


def create_web_app(
    db: Database,
    config: WebConfig,
    make_speech: SpeechFactory,
    make_model: ModelFactory,
) -> FastAPI:
    app = FastAPI(title="haggle web")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    tool_app = create_app(db=db, secret=TOOL_SECRET)
    tool_http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=tool_app), base_url="http://tools", timeout=30
    )
    tools = ToolClient(tool_http, TOOL_SECRET)
    live: dict[str, MediaBridge] = {}
    app.state.live = live

    def user_from(token: str | None) -> UserRow | None:
        claims = unsign(token, config.secret)
        if not claims or claims.get("purpose") != "session":
            return None
        with db.session() as s:
            return s.get(UserRow, claims.get("uid"))

    def current_user(request: Request) -> UserRow:
        user = user_from(request.cookies.get(COOKIE))
        if user is None:
            raise HTTPException(401, "log in first")
        return user

    User = Annotated[UserRow, Depends(current_user)]

    def set_session(response: Response, user: UserRow) -> None:
        token = sign({"uid": user.id, "purpose": "session"}, config.secret, SESSION_TTL)
        response.set_cookie(
            COOKIE,
            token,
            max_age=SESSION_TTL,
            httponly=True,
            samesite="lax",
            secure=config.secure_cookies,
            path="/",
        )

    def calls_today(user_id: str) -> int:
        since = datetime.now(UTC) - timedelta(days=1)
        with db.session() as s:
            return int(
                s.scalar(
                    select(func.count())
                    .select_from(WebCallRow)
                    .where(WebCallRow.user_id == user_id, WebCallRow.created_at >= since)
                )
                or 0
            )

    def owned(user: UserRow, call_id: str) -> WebCallRow:
        with db.session() as s:
            row = s.get(WebCallRow, call_id)
        if row is None or row.user_id != user.id:
            raise HTTPException(404, "no such call")
        return row

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/config")
    def site_config(request: Request) -> dict[str, Any]:
        user = user_from(request.cookies.get(COOKIE))
        return {
            "phone_calls": {
                "enabled": False,
                "configured": config.phone_ready,
                "reason": "No Twilio balance or phone number yet, so the web app uses your "
                "browser microphone as the vendor's phone line.",
            },
            "languages": LANGUAGES,
            "model": config.model_name,
            "speech": config.speech_name,
            "signup_open": config.allow_signup,
            "limits": {
                "calls_per_day": config.daily_call_limit,
                "max_call_seconds": config.max_call_s,
                "live_calls": config.max_live_calls,
            },
            "live_now": len(live),
            "calls_left_today": (
                max(0, config.daily_call_limit - calls_today(user.id)) if user else None
            ),
        }

    @app.post("/api/auth/signup")
    def signup(body: SignupIn, response: Response) -> dict[str, Any]:
        if not config.allow_signup:
            raise HTTPException(403, "sign-ups are closed")
        email = body.email.strip().lower()
        if not EMAIL.match(email):
            raise HTTPException(422, "enter a valid email")
        with db.session() as s:
            if s.scalar(select(UserRow).where(UserRow.email == email)) is not None:
                raise HTTPException(409, "an account with this email already exists")
            user = UserRow(
                id=new_id(),
                email=email,
                name=body.name.strip(),
                password_hash=hash_password(body.password),
                created_at=datetime.now(UTC),
            )
            s.add(user)
        set_session(response, user)
        return public_user(user)

    @app.post("/api/auth/login")
    def login(body: LoginIn, response: Response) -> dict[str, Any]:
        with db.session() as s:
            user = s.scalar(select(UserRow).where(UserRow.email == body.email.strip().lower()))
        if user is None or not check_password(body.password, user.password_hash):
            raise HTTPException(401, "wrong email or password")
        set_session(response, user)
        return public_user(user)

    @app.post("/api/auth/logout")
    def logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(user: User) -> dict[str, Any]:
        return public_user(user)

    @app.post("/api/calls")
    async def new_call(body: CallIn, user: User) -> dict[str, Any]:
        if calls_today(user.id) >= config.daily_call_limit:
            raise HTTPException(429, f"limit of {config.daily_call_limit} calls a day reached")
        brief = Brief(
            customer=body.customer.strip(),
            item=body.item.strip(),
            quantity=body.quantity,
            ceiling_total=body.budget_rupees * 100,
            must_have_terms=tuple(t.strip() for t in body.must_have_terms if t.strip()),
        )
        call_id = await tools.create_call(
            CreateCall(
                brief=brief,
                vendor_id="browser",
                vendor_name="Browser microphone",
                vendor_phone="none (web)",
            )
        )
        with db.session() as s:
            s.add(
                WebCallRow(
                    call_id=call_id,
                    user_id=user.id,
                    language=body.language,
                    model=config.model_name,
                    created_at=datetime.now(UTC),
                )
            )
        return {"call_id": call_id}

    @app.get("/api/calls")
    def list_calls(user: User) -> list[dict[str, Any]]:
        with db.session() as s:
            rows = s.execute(
                select(WebCallRow, CallRow, BriefRow)
                .join(CallRow, CallRow.id == WebCallRow.call_id)
                .join(BriefRow, BriefRow.id == CallRow.brief_id)
                .where(WebCallRow.user_id == user.id)
                .order_by(WebCallRow.created_at.desc())
                .limit(200)
            ).all()
            out = []
            for web, call, brief in rows:
                totals = list(
                    s.scalars(
                        select(QuoteRow.total)
                        .where(QuoteRow.call_id == call.id)
                        .order_by(QuoteRow.source_turn)
                    )
                )
                out.append(
                    {
                        "id": call.id,
                        "item": brief.item,
                        "quantity": brief.quantity,
                        "customer": brief.customer,
                        "ceiling_total": brief.ceiling_total,
                        "state": call.state,
                        "outcome": call.outcome,
                        "started_at": call.started_at.isoformat(),
                        "first_quote": totals[0] if totals else None,
                        "final_total": totals[-1] if totals and call.outcome == "deal" else None,
                        "language": web.language,
                        "live": call.id in live,
                    }
                )
        return out

    @app.get("/api/calls/{call_id}")
    def call_detail(call_id: str, user: User) -> dict[str, Any]:
        web = owned(user, call_id)
        with db.session() as s:
            repo = Repo(s)
            try:
                report = call_report(repo, call_id)
            except NotFound as e:
                raise HTTPException(404, "no such call") from e
            events = [
                {"position": e.position, "kind": e.kind, "payload": e.payload, "at": e.at}
                for e in repo.events(call_id)
            ]
        report["event_log"] = events
        report["language"] = web.language
        report["model"] = web.model
        report["live"] = call_id in live
        return report

    @app.post("/api/calls/{call_id}/ticket")
    def ticket(call_id: str, user: User) -> dict[str, Any]:
        owned(user, call_id)
        token = sign(
            {"call": call_id, "uid": user.id, "purpose": "talk"}, config.secret, TICKET_TTL
        )
        return {"ticket": token, "path": f"/ws/talk/{call_id}"}

    @app.post("/api/calls/{call_id}/hangup")
    async def hangup(call_id: str, user: User) -> dict[str, bool]:
        owned(user, call_id)
        bridge = live.get(call_id)
        if bridge is not None:
            await bridge.on_disconnect("vendor hung up (web)")
        return {"ok": True}

    @app.websocket("/ws/talk/{call_id}")
    async def talk(ws: WebSocket, call_id: str, ticket: str = "") -> None:
        claims = unsign(ticket, config.secret)
        if not claims or claims.get("purpose") != "talk" or claims.get("call") != call_id:
            await ws.close(code=4401, reason="bad ticket")
            return
        with db.session() as s:
            web = s.get(WebCallRow, call_id)
            call = s.get(CallRow, call_id)
        if web is None or call is None or web.user_id != claims.get("uid"):
            await ws.close(code=4404, reason="no such call")
            return
        if call.state != "dial" or call.outcome is not None or call_id in live:
            await ws.close(code=4409, reason="this call has already run")
            return
        if len(live) >= config.max_live_calls:
            await ws.close(code=4429, reason="too many live calls, try again in a minute")
            return
        await ws.accept()
        session = TalkSession(ws, call_id, web.language, tools, db, config, make_speech, make_model)
        live[call_id] = session.bridge
        try:
            await session.run()
        finally:
            live.pop(call_id, None)

    @app.on_event("shutdown")
    async def close_clients() -> None:
        await asyncio.gather(
            *(b.on_disconnect("server shutdown") for b in list(live.values())),
            return_exceptions=True,
        )
        await tool_http.aclose()

    return app


class TalkSession:
    def __init__(
        self,
        ws: WebSocket,
        call_id: str,
        language: str,
        tools: ToolClient,
        db: Database,
        config: WebConfig,
        make_speech: SpeechFactory,
        make_model: ModelFactory,
    ) -> None:
        self.ws = ws
        self.call_id = call_id
        self.language = language
        self.tools = tools
        self.db = db
        self.config = config
        self.make_model = make_model
        self.speech = make_speech(language)
        self.sent_events = 0
        self.status = ""
        self.closed = False
        self.write_lock = asyncio.Lock()
        self.pending: set[asyncio.Task[None]] = set()
        self.bridge = MediaBridge(
            call_id=call_id,
            send=self.on_bridge,
            speech=self.speech,
            tools=tools,
            registry=MemoryLive(),
            hangup=self.no_hangup,
            make_runtime=self.make_runtime,
            out_bytes_per_s=48000,
            out_frame=960,
        )

    async def no_hangup(self, _: str) -> None:
        return None

    async def make_runtime(self, speak: Callable[[str], Awaitable[None]]) -> AgentRuntime:
        with self.db.session() as s:
            repo = Repo(s)
            brief = repo.get_brief(repo.get_call(self.call_id).brief_id)
        runtime = self.config.runtime
        cfg = RuntimeConfig(
            model_timeout_s=runtime.model_timeout_s,
            stt_threshold=runtime.stt_threshold,
            language=self.language,
        )
        return AgentRuntime(self.tools, self.make_model(brief), self.call_id, brief, speak, cfg)

    async def json(self, message: dict[str, Any]) -> None:
        if self.closed or self.ws.application_state != WebSocketState.CONNECTED:
            return
        async with self.write_lock:
            with contextlib.suppress(Exception):
                await self.ws.send_json(message)

    async def on_bridge(self, message: dict[str, Any]) -> None:
        event = message.get("event")
        if event == "media":
            if self.closed or self.ws.application_state != WebSocketState.CONNECTED:
                return
            async with self.write_lock:
                with contextlib.suppress(Exception):
                    await self.ws.send_bytes(base64.b64decode(message["media"]["payload"]))
        elif event == "clear":
            await self.json({"type": "clear"})

    def agent_playing(self) -> bool:
        return time.perf_counter() < self.bridge.playing_until + ECHO_TAIL_S

    def current_status(self) -> str:
        b = self.bridge
        if b.finished:
            return "ended"
        if self.agent_playing():
            return "speaking"
        if b.lock.locked() or b.tasks:
            return "thinking"
        if b.endpointer.started:
            return "hearing"
        return "listening"

    async def push_updates(self) -> None:
        with self.db.session() as s:
            rows = Repo(s).events(self.call_id)[self.sent_events :]
            fresh = [
                {
                    "type": "event",
                    "position": r.position,
                    "kind": r.kind,
                    "payload": r.payload,
                    "at": r.at.isoformat(),
                }
                for r in rows
            ]
        self.sent_events += len(fresh)
        for item in fresh:
            await self.json(item)
        status = self.current_status()
        if status != self.status:
            self.status = status
            await self.json({"type": "status", "status": status})

    async def ticker(self, started: float) -> None:
        while not self.closed:
            await self.push_updates()
            if time.perf_counter() - started > self.config.max_call_s and not self.bridge.finished:
                await self.json({"type": "notice", "text": "Time limit reached, hanging up."})
                await self.bridge.on_disconnect("web time limit")
            idle = not self.bridge.tasks and not self.pending
            if self.bridge.finished and idle and not self.agent_playing():
                return
            await asyncio.sleep(0.25)

    async def calibrate(self) -> float:
        await self.json({"type": "status", "status": "calibrating"})
        frames: list[bytes] = []
        while len(frames) < CALIBRATION_FRAMES:
            msg = await self.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect()
            if msg.get("bytes"):
                frames.extend(pcm_to_ulaw_frames(msg["bytes"]))
        threshold = min(noise_threshold(frames[15:]), 6000.0)
        await self.json({"type": "calibrated", "threshold": round(threshold)})
        return threshold

    async def run(self) -> None:
        ticker: asyncio.Task[None] | None = None
        try:
            hello = await self.ws.receive_json()
            mode = hello.get("mode", "voice")
            if mode == "voice":
                self.bridge.endpointer.threshold = await self.calibrate()
            started = time.perf_counter()
            ticker = asyncio.create_task(self.ticker(started))
            await self.bridge.handle({"event": "start", "start": {"streamSid": "web"}})
            while not self.bridge.finished:
                recv = asyncio.ensure_future(self.ws.receive())
                await asyncio.wait({recv, ticker}, return_when=asyncio.FIRST_COMPLETED)
                if not recv.done():
                    recv.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await recv
                    break
                msg = recv.result()
                if msg.get("type") == "websocket.disconnect":
                    break
                data = msg.get("bytes")
                if data:
                    if mode != "voice":
                        continue
                    for frame in pcm_to_ulaw_frames(data):
                        if self.agent_playing():
                            frame = SILENCE
                        payload = base64.b64encode(frame).decode()
                        await self.bridge.handle({"event": "media", "media": {"payload": payload}})
                    continue
                text = msg.get("text")
                if not text:
                    continue
                cmd = _parse(text)
                if cmd.get("type") == "say":
                    task = asyncio.create_task(self.bridge.vendor_text(str(cmd.get("text", ""))))
                    self.pending.add(task)
                    task.add_done_callback(self.pending.discard)
                elif cmd.get("type") == "hangup":
                    break
            if self.pending:
                await asyncio.gather(*self.pending, return_exceptions=True)
            if self.bridge.tasks:
                await asyncio.gather(*list(self.bridge.tasks), return_exceptions=True)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if not self.bridge.finished:
                await self.bridge.on_disconnect("vendor hung up (web)")
            if ticker is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(ticker, timeout=15)
            await self.push_updates()
            await self.json({"type": "ended", "call_id": self.call_id})
            self.closed = True
            with contextlib.suppress(Exception):
                await self.ws.close()


def _parse(text: str) -> dict[str, Any]:
    import json

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def build_from_settings() -> FastAPI:
    from haggle.agent.factory import DEFAULT_MODEL
    from haggle.agent.factory import make_model as build_model
    from haggle.agent.prompt import lines_for
    from haggle.settings import get_settings
    from haggle.speech.cache import CachedSpeech, warm_in_background
    from haggle.speech.factory import make_speech as build_speech

    settings = get_settings()
    db = Database(settings.database_url)
    speech_http = httpx.AsyncClient(timeout=30)
    model_http = httpx.AsyncClient(timeout=30)
    provider = settings.agent_provider
    if provider == "gemini" and not settings.gemini_api_key:
        provider = "scripted"
    model_name = (
        "scripted" if provider == "scripted" else settings.agent_model or DEFAULT_MODEL[provider]
    )
    voices: dict[str, CachedSpeech] = {}
    warmups: list[asyncio.Task[int]] = []

    speech_name = settings.speech_provider
    try:
        build_speech(settings, speech_http, output_format="pcm_24000")
    except RuntimeError as e:
        log.warning("voice disabled, typed calls only: %s", e)
        speech_name = "silent"

    def make_speech(language: str) -> SpeechProvider:
        if speech_name == "silent":
            return SilentSpeech()
        if language not in voices:
            local = settings.model_copy(update={"agent_language": language})
            voices[language] = CachedSpeech(
                build_speech(local, speech_http, output_format="pcm_24000"),
                pinned=lines_for(language).fixed,
            )
            warmups.append(warm_in_background(voices[language]))
        return voices[language]

    def make_model(brief: Brief) -> ChatModel:
        return build_model(settings, brief, provider, http=model_http)

    config = WebConfig(
        secret=settings.web_session_secret.get_secret_value(),
        origins=[o.strip() for o in settings.web_origins.split(",") if o.strip()],
        daily_call_limit=settings.web_daily_call_limit,
        max_call_s=settings.web_max_call_s,
        max_live_calls=settings.web_max_live_calls,
        allow_signup=settings.web_allow_signup,
        secure_cookies=settings.web_secure_cookies,
        phone_ready=bool(
            settings.twilio_account_sid
            and settings.twilio_auth_token
            and settings.twilio_from_number
        ),
        speech_name=speech_name,
        model_name=model_name,
        runtime=RuntimeConfig(
            model_timeout_s=settings.model_timeout_s,
            stt_threshold=settings.stt_confidence_threshold,
            language=settings.agent_language,
        ),
    )
    app = create_web_app(db, config, make_speech, make_model)

    @app.on_event("startup")
    async def warm() -> None:
        for language in LANGUAGES:
            make_speech(language)

    return app
