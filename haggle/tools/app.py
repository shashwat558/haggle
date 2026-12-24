from collections.abc import Awaitable, Callable, Iterator
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from haggle.dashboard.report import call_report
from haggle.dashboard.views import call_page, calls_page
from haggle.db.repo import NotFound, Repo
from haggle.db.session import Database
from haggle.events.session import InvariantViolation
from haggle.policy import PolicyConfig
from haggle.settings import get_settings
from haggle.tools.contracts import (
    CloseIn,
    CreateCall,
    MarkIn,
    ToolRequest,
    ToolResponse,
    TransitionIn,
    TurnIn,
    TurnOut,
)
from haggle.tools.security import SIGNATURE_HEADER, TIMESTAMP_HEADER, verify
from haggle.tools.service import ToolService

KillSwitch = Callable[[], Awaitable[dict[str, Any]]]


def create_app(
    db: Database | None = None,
    secret: str | None = None,
    policy: PolicyConfig | None = None,
    kill_switch: KillSwitch | None = None,
) -> FastAPI:
    settings = get_settings()
    database = db or Database(settings.database_url)
    key = secret or settings.webhook_secret.get_secret_value()
    app = FastAPI(title="haggle tool server")
    app.state.db = database

    @app.middleware("http")
    async def require_signature(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path.startswith(("/tools", "/calls")) and request.method == "POST":
            body = await request.body()
            if not verify(
                body,
                key,
                request.headers.get(SIGNATURE_HEADER),
                request.headers.get(TIMESTAMP_HEADER),
            ):
                return JSONResponse({"detail": "bad signature"}, status_code=401)
        return await call_next(request)

    def service() -> Iterator[ToolService]:
        with database.session() as s:
            yield ToolService(Repo(s), policy)

    Svc = Annotated[ToolService, Depends(service)]

    def guarded(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except InvariantViolation as e:
            raise HTTPException(409, {"code": e.code, "message": str(e)}) from e
        except NotFound as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/tools/{name}")
    def tool(name: str, req: ToolRequest, svc: Svc) -> ToolResponse:
        return svc.invoke(name, req)

    @app.post("/calls")
    def create_call(req: CreateCall, svc: Svc) -> dict[str, str]:
        return {"call_id": svc.create_call(req).id}

    @app.post("/calls/{call_id}/turns")
    def turn(call_id: str, req: TurnIn, svc: Svc) -> TurnOut:
        result: TurnOut = guarded(lambda: svc.record_turn(call_id, req))
        return result

    @app.post("/calls/{call_id}/transition")
    def transition(call_id: str, req: TransitionIn, svc: Svc) -> dict[str, str]:
        s = guarded(lambda: svc.transition(call_id, req.to))
        return {"state": s.state.value}

    @app.post("/calls/{call_id}/marks")
    def mark(call_id: str, req: MarkIn, svc: Svc) -> dict[str, bool]:
        guarded(lambda: svc.mark(call_id, req.name, req.ms))
        return {"ok": True}

    @app.post("/calls/{call_id}/close")
    def close(call_id: str, req: CloseIn, svc: Svc) -> dict[str, str | None]:
        s = guarded(lambda: svc.close(call_id, req.outcome, req.reason))
        return {"state": s.state.value, "outcome": s.outcome.value if s.outcome else None}

    @app.get("/calls/{call_id}/session")
    def session(call_id: str, svc: Svc) -> dict[str, Any]:
        s = guarded(lambda: svc.session(call_id))
        return {
            "state": s.state.value,
            "disclosed": s.disclosed,
            "authorized_price": s.authorized_price,
            "vendor_offers": list(s.vendor_offers),
            "our_offers": list(s.our_offers),
            "outcome": s.outcome.value if s.outcome else None,
        }

    @app.get("/calls")
    def list_calls(limit: int = 100) -> list[dict[str, Any]]:
        with database.session() as s:
            return [c.model_dump(mode="json") for c in Repo(s).list_calls(limit)]

    @app.get("/calls/{call_id}/report")
    def report(call_id: str) -> dict[str, Any]:
        with database.session() as s:
            result: dict[str, Any] = guarded(lambda: call_report(Repo(s), call_id))
            return result

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/dashboard")

    @app.get("/dashboard", response_class=HTMLResponse)
    def dashboard(flash: str = "") -> str:
        with database.session() as s:
            return calls_page(Repo(s).list_calls(200), kill_switch is not None, flash)

    @app.get("/dashboard/calls/{call_id}", response_class=HTMLResponse)
    def dashboard_call(call_id: str) -> str:
        with database.session() as s:
            return call_page(guarded(lambda: call_report(Repo(s), call_id)))

    @app.post("/dashboard/kill")
    async def dashboard_kill() -> RedirectResponse:
        if kill_switch is None:
            raise HTTPException(404, "kill switch not configured")
        try:
            r = await kill_switch()
            msg = (
                f"Kill switch: hung up {r.get('hung_up')} of {r.get('targeted')} "
                f"in {r.get('elapsed_ms')} ms"
            )
        except Exception as e:
            msg = f"Kill switch failed: {e}"
        return RedirectResponse(f"/dashboard?flash={quote(msg)}", status_code=303)

    return app


def create_app_from_settings() -> FastAPI:
    import httpx

    from haggle.tools.security import signed_headers

    settings = get_settings()
    secret = settings.webhook_secret.get_secret_value()

    async def kill() -> dict[str, Any]:
        body = b"{}"
        async with httpx.AsyncClient(timeout=5) as http:
            r = await http.post(
                f"{settings.voice_server_url}/voice/kill",
                content=body,
                headers=signed_headers(body, secret),
            )
            r.raise_for_status()
            data: dict[str, Any] = r.json()
            return data

    return create_app(kill_switch=kill if settings.voice_server_url else None)
