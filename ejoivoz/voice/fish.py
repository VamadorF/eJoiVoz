"""Cliente de Fish Audio para TTS (https://docs.fish.audio).

Las voces se identifican por el id del modelo de voz de fish.audio, que su API
llama `reference_id`. Se cobra por bytes UTF-8 de texto.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from .errors import VoiceProviderError

logger = logging.getLogger(__name__)

FISH_BASE_URL = "https://api.fish.audio"
DEFAULT_TIMEOUT_SECONDS = 60.0


class FishAudioError(VoiceProviderError):
    """Fish Audio falló o no está configurado."""


def fish_prosody(settings: dict[str, Any]) -> dict[str, float]:
    """Traduce los ajustes de voz del companion a los de Fish Audio.

    Los ajustes guardados siguen el formato de ElevenLabs (estabilidad, estilo,
    velocidad). En Fish la variación la da `temperature`: más estabilidad, menos
    temperatura. `top_p` queda en el valor recomendado.
    """
    stability = float(settings.get("stability", 0.5))
    speed = float(settings.get("speed", 1.0))
    return {
        "temperature": round(min(0.8, max(0.4, 0.9 - stability * 0.5)), 2),
        "top_p": 0.7,
        "speed": round(min(2.0, max(0.5, speed)), 2),
    }


class FishAudioClient:
    def __init__(
        self,
        api_key: str | None,
        *,
        model: str,
        base_url: str = FISH_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    async def synthesize(self, text: str, voice_id: str, settings: dict[str, Any]) -> bytes:
        """MP3 de `text` con la voz `voice_id`."""
        if not self._api_key:
            raise FishAudioError("FISH_API_KEY no configurado.")
        prosody = fish_prosody(settings)
        body = {
            "text": text,
            "reference_id": voice_id,
            "format": "mp3",
            "mp3_bitrate": 128,
            "latency": "normal",
            "normalize": True,
            "language": "es",
            "temperature": prosody["temperature"],
            "top_p": prosody["top_p"],
            "prosody": {"speed": prosody["speed"], "volume": 0},
        }
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=DEFAULT_TIMEOUT_SECONDS, transport=self._transport
        ) as client:
            try:
                res = await client.post(
                    "/v1/tts",
                    json=body,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "model": self._model,
                    },
                )
            except httpx.HTTPError as exc:
                logger.error("fish_request_failed error=%s", exc)
                raise FishAudioError("No se pudo contactar a Fish Audio.") from exc
        if res.status_code >= 400:
            logger.error("fish_error status=%s body=%s", res.status_code, res.text[:500])
            if res.status_code == 402:
                raise FishAudioError("Fish Audio: la cuenta no tiene saldo de API.")
            raise FishAudioError(f"Fish Audio respondió {res.status_code}.")
        return res.content
