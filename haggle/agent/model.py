from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic

PRICES_PER_MTOK = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}


@dataclass(frozen=True)
class ToolUse:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class ModelReply:
    texts: list[str]
    tool_uses: list[ToolUse]
    content: list[Any]
    stop_reason: str | None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    model: str = ""


class ModelRefused(Exception):
    pass


class ChatModel(Protocol):
    async def respond(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelReply: ...


@dataclass
class AnthropicModel:
    model: str = "claude-opus-5-5"
    effort: str = "low"
    max_tokens: int = 2048
    api_key: str | None = None
    client: anthropic.AsyncAnthropic = field(init=False)

    def __post_init__(self) -> None:
        self.client = anthropic.AsyncAnthropic(api_key=self.api_key, max_retries=1)

    async def respond(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelReply:
        response = await self.client.beta.messages.create(  # type: ignore[call-overload]
            model=self.model,
            max_tokens=self.max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            tools=tools,
            messages=messages,
            output_config={"effort": self.effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason == "refusal":
            raise ModelRefused(str(getattr(response, "stop_details", None)))
        texts = [b.text for b in response.content if b.type == "text" and b.text.strip()]
        uses = [
            ToolUse(b.id, b.name, dict(b.input)) for b in response.content if b.type == "tool_use"
        ]
        usage = response.usage
        in_price, out_price = PRICES_PER_MTOK.get(
            response.model, PRICES_PER_MTOK.get(self.model, (0, 0))
        )
        in_tokens = (usage.input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
        cost = (
            in_tokens * in_price
            + (usage.cache_read_input_tokens or 0) * in_price * 0.1
            + usage.output_tokens * out_price
        ) / 1_000_000
        return ModelReply(
            texts=texts,
            tool_uses=uses,
            content=list(response.content),
            stop_reason=response.stop_reason,
            input_tokens=in_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=cost,
            model=response.model,
        )
