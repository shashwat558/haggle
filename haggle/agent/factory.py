import httpx

from haggle.agent.model import AnthropicModel, ChatModel
from haggle.agent.scripted import ScriptedModel
from haggle.domain.models import Brief
from haggle.settings import Settings

DEFAULT_MODEL = {"gemini": "gemini-3.5-flash-lite", "claude": "claude-opus-5-5"}
DEFAULT_EFFORT = {"gemini": "minimal", "claude": "low"}


def provider_name(settings: Settings, kind: str | None = None) -> str:
    return kind or settings.agent_provider


def make_model(
    settings: Settings,
    brief: Brief,
    kind: str | None = None,
    http: httpx.AsyncClient | None = None,
) -> ChatModel:
    from haggle.agent.gemini import GeminiModel

    provider = provider_name(settings, kind)
    if provider == "scripted":
        return ScriptedModel(brief)
    model = settings.agent_model or DEFAULT_MODEL.get(provider, "")
    effort = settings.agent_effort or DEFAULT_EFFORT.get(provider)
    if provider == "gemini":
        if not settings.gemini_api_key:
            raise RuntimeError("HAGGLE_GEMINI_KEY needed for the gemini provider")
        return GeminiModel(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=model,
            thinking=effort or None,
            price_in_per_mtok=settings.agent_price_in_per_mtok,
            price_out_per_mtok=settings.agent_price_out_per_mtok,
            http=http,
            requests_per_minute=settings.agent_requests_per_minute,
        )
    if provider == "claude":
        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        return AnthropicModel(model=model, effort=effort or "low", api_key=key)
    raise RuntimeError(f"unknown agent provider {provider}")
