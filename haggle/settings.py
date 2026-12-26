from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="HAGGLE_",
        extra="ignore",
        populate_by_name=True,
        str_strip_whitespace=True,
    )

    database_url: str = "sqlite:///./var/haggle.db"
    redis_url: str = "redis://localhost:6379/0"
    webhook_secret: SecretStr = SecretStr("dev-secret-change-me")
    anthropic_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("HAGGLE_GEMINI_API_KEY", "HAGGLE_GEMINI_KEY")
    )
    agent_provider: str = "gemini"
    agent_model: str | None = None
    agent_effort: str | None = None
    agent_price_in_per_mtok: float = 0.0
    agent_price_out_per_mtok: float = 0.0
    agent_requests_per_minute: int = 0
    model_timeout_s: float = 3.0
    stt_confidence_threshold: float = 0.6
    twilio_account_sid: str | None = None
    twilio_auth_token: SecretStr | None = None
    twilio_from_number: str | None = None
    public_base_url: str = "http://localhost:8001"
    tool_server_url: str = "http://localhost:8000"
    voice_server_url: str | None = "http://localhost:8001"
    speech_provider: str = "elevenlabs"
    elevenlabs_api_key: SecretStr | None = None
    elevenlabs_voice_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]+$")
    elevenlabs_tts_model: str = "eleven_turbo_v2_5"
    elevenlabs_stability: float = Field(default=0.45, ge=0, le=1)
    elevenlabs_similarity: float = Field(default=0.8, ge=0, le=1)
    elevenlabs_style: float = Field(default=0.2, ge=0, le=1)
    elevenlabs_speed: float = Field(default=1.0, ge=0.7, le=1.2)
    google_places_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("HAGGLE_GOOGLE_PLACES_KEY", "HAGGLE_GOOGLE_PLACES_API_KEY"),
    )
    agent_language: str = Field(default="en", pattern=r"^(en|hinglish)$")
    elevenlabs_stt_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "HAGGLE_ELEVENLABS_STT_API_KEY", "HAGGLE_ELEVENLABS_API_KEY_FOR_STT"
        ),
    )
    sarvam_api_key: SecretStr | None = None
    web_session_secret: SecretStr = SecretStr("dev-web-secret-change-me")
    web_origins: str = "http://localhost:3000"
    web_daily_call_limit: int = 8
    web_max_call_s: int = 300
    web_max_live_calls: int = 4
    web_allow_signup: bool = True
    web_secure_cookies: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
