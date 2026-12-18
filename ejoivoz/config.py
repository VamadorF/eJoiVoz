"""Configuración del servicio (variables de entorno; ver .env.example)."""

import secrets
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Entorno. Las herramientas de dev nunca se activan en "production".
    app_env: str = "development"

    database_url: str = "sqlite+aiosqlite:///./ejoivoz.db"

    # Mismo secreto con el que eJoi-BE firma los JWT de acceso (HS256). Opcional: si falta,
    # cada token se valida preguntándole a eJoi-BE (GET /companion/me), que es quien lo firma.
    jwt_secret: str | None = Field(default=None, min_length=16)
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

    # Proveedor de TTS activo: fish | elevenlabs. Define qué voces del banco se asignan.
    tts_provider: Literal["fish", "elevenlabs"] = "fish"

    # Fish Audio (https://fish.audio). s3-pro es el modelo recomendado; con saldo de API
    # en cero responde 402: para probar sin saldo usar s3-pro-free.
    fish_api_key: str | None = None
    fish_tts_model: str = "s3-pro"

    elevenlabs_api_key: str | None = None
    elevenlabs_tts_model: str = "eleven_multilingual_v2"
    elevenlabs_voice_design_model: str = "eleven_multilingual_ttv_v2"

    enable_voice_dev_tools: bool = False

    # Llamadas en vivo: Fish Audio Converse (escucha, turnos y voz) + LLM de OpenAI.
    openai_api_key: str | None = None
    call_llm_model: str = "gpt-4.1-mini"
    call_language: str = "es"
    call_max_seconds: int = 600

    cors_origins: list[str] = []

    @field_validator(
        "jwt_secret",
        "internal_api_token",
        "audio_url_secret",
        "elevenlabs_api_key",
        "fish_api_key",
        "openai_api_key",
        mode="before",
    )
    @classmethod
    def _empty_env_is_unset(cls, value):
        # `CLAVE=` vacío en el .env cuenta como no definida.
        return None if value == "" else value

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def voice_dev_tools_enabled(self) -> bool:
        return self.enable_voice_dev_tools and not self.is_production

    def tts_configured(self, provider: str) -> bool:
        """Hay clave para hablar con ese proveedor de voz."""
        keys = {"fish": self.fish_api_key, "elevenlabs": self.elevenlabs_api_key}
        return bool(keys.get(provider))

    @property
    def calls_configured(self) -> bool:
        return bool(self.fish_api_key and self.openai_api_key)

    @property
    def signing_secret(self) -> str:
        if self.audio_url_secret:
            return self.audio_url_secret
        if self.jwt_secret:
            return f"audio:{self.jwt_secret}"
        # Sin secretos configurados: firma válida solo mientras viva este proceso.
        return _PROCESS_SIGNING_SECRET


_PROCESS_SIGNING_SECRET = secrets.token_hex(32)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
