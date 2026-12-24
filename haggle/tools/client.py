import json
from typing import Any

import httpx

from haggle.domain.models import CallState, Outcome, Speaker
from haggle.tools.contracts import CreateCall, ToolResponse, TurnOut
from haggle.tools.security import signed_headers


class ToolServerError(Exception):
    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail

    @property
    def code(self) -> str:
        if isinstance(self.detail, dict):
            return str(self.detail.get("code", "error"))
        return "error"


class ToolClient:
    def __init__(self, http: httpx.AsyncClient, secret: str) -> None:
        self.http = http
        self.secret = secret

    async def _post(self, path: str, payload: dict[str, Any]) -> Any:
        body = json.dumps(payload).encode()
        r = await self.http.post(path, content=body, headers=signed_headers(body, self.secret))
        if r.status_code >= 400:
            detail = (
                r.json().get("detail")
                if r.headers.get("content-type", "").startswith("application/json")
                else r.text
            )
            raise ToolServerError(r.status_code, detail)
        return r.json()

    async def create_call(self, req: CreateCall) -> str:
        data = await self._post("/calls", req.model_dump(mode="json"))
        return str(data["call_id"])

    async def tool(self, call_id: str, seq: int, name: str, args: dict[str, Any]) -> ToolResponse:
        data = await self._post(f"/tools/{name}", {"call_id": call_id, "seq": seq, "args": args})
        return ToolResponse.model_validate(data)

    async def turn(
        self,
        call_id: str,
        seq: int,
        speaker: Speaker,
        text: str,
        *,
        disclosure: bool = False,
        stt_confidence: float | None = None,
        audio_ms: int = 0,
    ) -> TurnOut:
        data = await self._post(
            f"/calls/{call_id}/turns",
            {
                "seq": seq,
                "speaker": speaker.value,
                "text": text,
                "disclosure": disclosure,
                "stt_confidence": stt_confidence,
                "audio_ms": audio_ms,
            },
        )
        return TurnOut.model_validate(data)

    async def transition(self, call_id: str, to: CallState) -> None:
        await self._post(f"/calls/{call_id}/transition", {"to": to.value})

    async def mark(self, call_id: str, name: str, ms: int) -> None:
        await self._post(f"/calls/{call_id}/marks", {"name": name, "ms": ms})

    async def close(self, call_id: str, outcome: Outcome, reason: str) -> None:
        await self._post(f"/calls/{call_id}/close", {"outcome": outcome.value, "reason": reason})

    async def session(self, call_id: str) -> dict[str, Any]:
        r = await self.http.get(f"/calls/{call_id}/session")
        r.raise_for_status()
        data: dict[str, Any] = r.json()
        return data
