import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect

from haggle.agent.model import ChatModel
from haggle.agent.runtime import AgentRuntime, RuntimeConfig
from haggle.domain.models import Brief, Outcome
from haggle.speech.base import SpeechProvider
from haggle.telephony.bridge import MediaBridge
from haggle.telephony.live import Hangup, LiveRegistry, kill_all
from haggle.telephony.twilio_io import media_url, stream_twiml
from haggle.tools.client import ToolClient, ToolServerError
from haggle.tools.security import SIGNATURE_HEADER, TIMESTAMP_HEADER, verify

DROP_STATUSES = {
    "busy": Outcome.ABANDONED,
    "no-answer": Outcome.ABANDONED,
    "canceled": Outcome.ABANDONED,
    "failed": Outcome.FAILED,
    "completed": Outcome.ABANDONED,
}
Validator = Callable[[str, dict[str, str], str | None], bool]


def create_voice_app(
    *,
    tools: ToolClient,
    speech: SpeechProvider,
    make_model: Callable[[Brief], ChatModel],
    registry: LiveRegistry,
    hangup: Hangup,
    secret: str,
    public_base_url: str,
    runtime_config: RuntimeConfig | None = None,
    validate_twilio: Validator | None = None,
) -> FastAPI:
    app = FastAPI(title="haggle voice")
    bridges: dict[str, MediaBridge] = {}
    cleanups: set[asyncio.Future[None]] = set()

    async def check_twilio(request: Request) -> dict[str, str]:
        form = {k: str(v) for k, v in (await request.form()).items()}
        if validate_twilio is not None:
            url = public_base_url.rstrip("/") + request.url.path
            if not validate_twilio(url, form, request.headers.get("X-Twilio-Signature")):
                raise HTTPException(403, "bad twilio signature")
        return form

    async def kill_local() -> None:
        await asyncio.gather(*(b.kill() for b in list(bridges.values())), return_exceptions=True)

    app.state.kill_local = kill_local
    app.state.bridges = bridges

    @app.post("/voice/twiml/{call_id}")
    async def twiml(call_id: str, request: Request) -> Response:
        await check_twilio(request)
        await tools.mark(call_id, "answered", 0)
        return Response(
            stream_twiml(media_url(public_base_url, call_id)), media_type="application/xml"
        )

    @app.post("/voice/status/{call_id}")
    async def status(call_id: str, request: Request) -> dict[str, str]:
        form = await check_twilio(request)
        call_status = form.get("CallStatus", "")
        outcome = DROP_STATUSES.get(call_status)
        if outcome is not None and call_id not in bridges:
            with contextlib.suppress(ToolServerError):
                await tools.close(call_id, outcome, f"telephony status {call_status}")
        return {"status": call_status}

    @app.websocket("/voice/media/{call_id}")
    async def media(ws: WebSocket, call_id: str) -> None:
        await ws.accept()

        async def send(msg: dict[str, Any]) -> None:
            await ws.send_text(json.dumps(msg))

        async def make_runtime(speak: Callable[[str], Awaitable[None]]) -> AgentRuntime:
            brief_resp = await tools.tool(call_id, 0, "get_brief", {})
            if not brief_resp.ok or brief_resp.result is None:
                raise RuntimeError(f"no brief for {call_id}")
            brief = Brief.model_validate(brief_resp.result["brief"])
            return AgentRuntime(tools, make_model(brief), call_id, brief, speak, runtime_config)

        bridge = MediaBridge(
            call_id=call_id,
            send=send,
            speech=speech,
            tools=tools,
            registry=registry,
            hangup=hangup,
            make_runtime=make_runtime,
        )
        bridges[call_id] = bridge
        try:
            while True:
                await bridge.handle(json.loads(await ws.receive_text()))
                if bridge.finished:
                    break
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            bridges.pop(call_id, None)
            cleanup = asyncio.ensure_future(bridge.on_disconnect("telephony drop"))
            cleanups.add(cleanup)
            cleanup.add_done_callback(cleanups.discard)
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(cleanup)
            with contextlib.suppress(Exception):
                await ws.close()

    @app.post("/voice/kill")
    async def kill(request: Request) -> dict[str, Any]:
        body = await request.body()
        if not verify(
            body,
            secret,
            request.headers.get(SIGNATURE_HEADER),
            request.headers.get(TIMESTAMP_HEADER),
        ):
            raise HTTPException(401, "bad signature")
        report = await kill_all(registry, hangup, kill_local)
        return {
            "targeted": report.targeted,
            "hung_up": report.hung_up,
            "failed": list(report.failed),
            "elapsed_ms": report.elapsed_ms,
            "within_budget": report.within_budget,
        }

    @app.get("/voice/live")
    async def live() -> dict[str, Any]:
        return {"calls": await registry.all(), "local": sorted(bridges)}

    return app


def build_from_settings() -> FastAPI:
    from haggle.agent.factory import make_model as build_model
    from haggle.agent.prompt import lines_for
    from haggle.settings import get_settings
    from haggle.speech.cache import CachedSpeech, warm_in_background
    from haggle.speech.factory import make_speech
    from haggle.telephony.live import RedisLive
    from haggle.telephony.twilio_io import Twilio

    settings = get_settings()
    secret = settings.webhook_secret.get_secret_value()
    tool_http = httpx.AsyncClient(base_url=settings.tool_server_url, timeout=10)
    speech_http = httpx.AsyncClient(timeout=20)
    twilio = Twilio(settings)
    registry = RedisLive(settings.redis_url)
    model_http = httpx.AsyncClient(timeout=30)

    def make_model(brief: Brief) -> ChatModel:
        return build_model(settings, brief, http=model_http)

    speech = CachedSpeech(
        make_speech(settings, speech_http), pinned=lines_for(settings.agent_language).fixed
    )
    app = create_voice_app(
        tools=ToolClient(tool_http, secret),
        speech=speech,
        make_model=make_model,
        registry=registry,
        hangup=twilio.hangup,
        secret=secret,
        public_base_url=settings.public_base_url,
        runtime_config=RuntimeConfig(
            model_timeout_s=settings.model_timeout_s,
            stt_threshold=settings.stt_confidence_threshold,
            language=settings.agent_language,
        ),
        validate_twilio=twilio.valid,
    )

    @app.on_event("startup")
    async def subscribe_kill() -> None:
        app.state.kill_listener = asyncio.create_task(
            registry.listen_for_kill(app.state.kill_local)
        )
        app.state.speech_warmup = warm_in_background(speech)

    return app
