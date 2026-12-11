"""Configuración del servicio (variables de entorno; ver .env.example)."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Entorno. Las herramientas de dev nunca se activan en "production".
    app_env: str = "development"

    database_url: str = "sqlite+aiosqlite:///./ejoivoz.db"

    # Mismo secreto con el que eJoi-BE firma los JWT de acceso (HS256).
    jwt_secret: str = Field(min_length=16)
    # eJoi-BE: de ahí sale el companion del usuario (GET /companion/me).
    ejoi_be_url: str = "https://ejoi-be.onrender.com"
    ejoi_be_timeout_seconds: float = 20.0

    # Token compartido para que eJoi-BE avise altas/ediciones de companions.
    internal_api_token: str | None = None

    # URL pública de este servicio, para armar enlaces firmados de audio.
    public_base_url: str = "http://localhost:8000"
    # Firma de los enlaces de audio. Si falta, se deriva de jwt_secret.
    audio_url_secret: str | None = None
    audio_url_ttl_seconds: int = 3600

    elevenlabs_api_key: str | None = None
    elevenlabs_tts_model: str = "eleven_multilingual_v2"
    elevenlabs_voice_design_model: str = "eleven_multilingual_ttv_v2"

    enable_voice_dev_tools: bool = False

    # Llamadas (LiveKit).
    livekit_url: str | None = None
    livekit_api_key: str | None = None
    livekit_api_secret: str | None = None
    livekit_agent_name: str = "ejoi-voice"
    call_max_seconds: int = 600

    # Agente de llamadas.
    openai_api_key: str | None = None
    call_llm_model: str = "gpt-4.1-mini"
    call_stt_model: str = "gpt-4o-mini-transcribe"
    call_tts_model: str = "eleven_flash_v2_5"
    call_language: str = "es"

    cors_origins: list[str] = []

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def voice_dev_tools_enabled(self) -> bool:
        return self.enable_voice_dev_tools and not self.is_production

    @property
    def livekit_configured(self) -> bool:
        return bool(self.livekit_url and self.livekit_api_key and self.livekit_api_secret)

    @property
    def signing_secret(self) -> str:
        return self.audio_url_secret or f"audio:{self.jwt_secret}"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
