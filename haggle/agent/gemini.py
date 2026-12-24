import asyncio
import json
import time
from collections import deque
from dataclasses import dataclass, field
from itertools import count
from typing import Any

import httpx

from haggle.agent.model import ModelRefused, ModelReply, ToolUse

BASE = "https://generativelanguage.googleapis.com/v1beta"
REFUSAL_REASONS = {
    "SAFETY",
    "PROHIBITED_CONTENT",
    "BLOCKLIST",
    "SPII",
    "RECITATION",
    "IMAGE_SAFETY",
}


class GeminiError(Exception):
    pass


class RateLimiter:
    def __init__(self, per_minute: int, window_s: float = 60.0) -> None:
        self.per_minute = per_minute
        self.window_s = window_s
        self.stamps: deque[float] = deque()
        self.lock = asyncio.Lock()

    async def acquire(self) -> float:
        waited = 0.0
        async with self.lock:
            while True:
                now = time.monotonic()
                while self.stamps and now - self.stamps[0] >= self.window_s:
                    self.stamps.popleft()
                if len(self.stamps) < self.per_minute:
                    self.stamps.append(now)
                    return waited
                pause = self.window_s - (now - self.stamps[0]) + 0.05
                waited += pause
                await asyncio.sleep(pause)


_LIMITERS: dict[tuple[str, int], RateLimiter] = {}


def shared_limiter(model: str, per_minute: int) -> RateLimiter:
    key = (model, per_minute)
    if key not in _LIMITERS:
        _LIMITERS[key] = RateLimiter(per_minute)
    return _LIMITERS[key]


def _strip_schema(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: _strip_schema(v) for k, v in schema.items() if k != "additionalProperties"}
    if isinstance(schema, list):
        return [_strip_schema(v) for v in schema]
    return schema


def gemini_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    decls = [
        {
            "name": t["name"],
            "description": t["description"],
            "parameters": _strip_schema(t["input_schema"]),
        }
        for t in tools
    ]
    return [{"functionDeclarations": decls}]


def _result_payload(block: dict[str, Any]) -> dict[str, Any]:
    raw = block.get("content", "")
    try:
        value: Any = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        value = raw
    return {"error": value} if block.get("is_error") else {"result": value}


def to_contents(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    names: dict[str, str] = {}
    contents: list[dict[str, Any]] = []
    for m in messages:
        content = m["content"]
        if m["role"] == "assistant":
            role = "model"
            parts = [p for p in content if isinstance(p, dict)]
            for p in parts:
                fc = p.get("functionCall")
                if fc and fc.get("id"):
                    names[fc["id"]] = fc["name"]
        elif isinstance(content, str):
            role, parts = "user", [{"text": content}]
        else:
            role = "user"
            parts = []
            for block in content:
                tid = block["tool_use_id"]
                response = {
                    "name": names.get(tid, tid),
                    "id": tid,
                    "response": _result_payload(block),
                }
                parts.append({"functionResponse": response})
        if not parts:
            continue
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": list(parts)})
    return contents


@dataclass
class GeminiModel:
    api_key: str
    model: str = "gemini-3.5-flash-lite"
    thinking: str | None = "minimal"
    max_tokens: int = 2048
    price_in_per_mtok: float = 0.0
    price_out_per_mtok: float = 0.0
    timeout_s: float = 30.0
    http: httpx.AsyncClient | None = None
    requests_per_minute: int = 0
    _ids: Any = field(default_factory=lambda: count(1), init=False, repr=False)

    def request_body(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        config: dict[str, Any] = {"maxOutputTokens": self.max_tokens}
        if self.thinking:
            config["thinkingConfig"] = {"thinkingLevel": self.thinking}
        return {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": to_contents(messages),
            "tools": gemini_tools(tools),
            "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
            "generationConfig": config,
        }

    async def respond(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelReply:
        body = self.request_body(system, messages, tools)
        if self.requests_per_minute > 0:
            await shared_limiter(self.model, self.requests_per_minute).acquire()
        url = f"{BASE}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.api_key}
        if self.http is None:
            async with httpx.AsyncClient(timeout=self.timeout_s) as http:
                r = await http.post(url, headers=headers, json=body)
        else:
            r = await self.http.post(url, headers=headers, json=body, timeout=self.timeout_s)
        if r.status_code >= 400:
            raise GeminiError(f"{r.status_code}: {r.text[:300]}")
        return self.parse(r.json())

    def parse(self, data: dict[str, Any]) -> ModelReply:
        block = (data.get("promptFeedback") or {}).get("blockReason")
        if block:
            raise ModelRefused(f"prompt blocked: {block}")
        candidates = data.get("candidates") or []
        if not candidates:
            raise GeminiError("no candidates")
        cand = candidates[0]
        reason = cand.get("finishReason")
        if reason in REFUSAL_REASONS:
            raise ModelRefused(f"finish reason {reason}")
        parts: list[dict[str, Any]] = list((cand.get("content") or {}).get("parts") or [])
        if reason == "MALFORMED_FUNCTION_CALL" or (not parts and reason != "STOP"):
            raise GeminiError(f"unusable reply: {reason}")
        texts: list[str] = []
        uses: list[ToolUse] = []
        for p in parts:
            if p.get("thought"):
                continue
            fc = p.get("functionCall")
            if fc:
                if not fc.get("id"):
                    fc["id"] = f"gem_{next(self._ids)}"
                uses.append(ToolUse(fc["id"], fc["name"], dict(fc.get("args") or {})))
            elif isinstance(p.get("text"), str) and p["text"].strip():
                texts.append(p["text"].strip())
        texts = [" ".join(texts)] if texts else []
        usage = data.get("usageMetadata") or {}
        in_tokens = int(usage.get("promptTokenCount") or 0)
        out_tokens = int(usage.get("candidatesTokenCount") or 0) + int(
            usage.get("thoughtsTokenCount") or 0
        )
        cost = (in_tokens * self.price_in_per_mtok + out_tokens * self.price_out_per_mtok) / 1e6
        return ModelReply(
            texts=texts,
            tool_uses=uses,
            content=parts,
            stop_reason="tool_use" if uses else "end_turn",
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            cost_usd=cost,
            model=str(data.get("modelVersion") or self.model),
        )
