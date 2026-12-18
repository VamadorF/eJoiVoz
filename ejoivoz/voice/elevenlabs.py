"""Cliente de ElevenLabs para el banco de voces: TTS, Voice Design y crear voz desde preview."""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from .errors import VoiceProviderError

logger = logging.getLogger(__name__)

ELEVENLABS_BASE_URL = "https://api.elevenlabs.io"
DESIGN_TIMEOUT_SECONDS = 90.0
DEFAULT_TIMEOUT_SECONDS = 60.0


class ElevenLabsError(VoiceProviderError):
    """ElevenLabs falló o no está configurado."""


@dataclass(frozen=True)
class VoiceDesignPreview:
    generated_voice_id: str
    audio: bytes
    duration_secs: float


class ElevenLabsClient:
    def __init__(
        self,
        api_key: str | None,
        *,
        tts_model: str,
        design_model: str,
        base_url: str = ELEVENLABS_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._tts_model = tts_model
        self._design_model = design_model
        self._base_url = base_url
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    async def synthesize(self, text: str, voice_id: str, settings: dict[str, Any]) -> bytes:
        res = await self._post(
            f"/v1/text-to-speech/{voice_id}",
            {"text": text, "model_id": self._tts_model, "voice_settings": settings},
            params={"output_format": "mp3_44100_128"},
            accept="audio/mpeg",
            timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
        )
        return res.content

    async def design_previews(self, *, description: str, text: str) -> list[VoiceDesignPreview]:
        res = await self._post(
            "/v1/text-to-voice/design",
            {"voice_description": description, "model_id": self._design_model, "text": text},
            params={"output_format": "mp3_44100_128"},
            timeout_seconds=DESIGN_TIMEOUT_SECONDS,
        )
        previews = res.json().get("previews") or []
        return [
            VoiceDesignPreview(
                generated_voice_id=p["generated_voice_id"],
                audio=base64.b64decode(p["audio_base_64"]),
                duration_secs=float(p.get("duration_secs") or 0),
            )
            for p in previews
            if p.get("generated_voice_id") and p.get("audio_base_64")
        ]

    async def create_voice_from_preview(
        self,
        *,
        name: str,
        description: str,
        generated_voice_id: str,
        labels: dict[str, str] | None = None,
    ) -> str:
        res = await self._post(
            "/v1/text-to-voice",
            {
                "voice_name": name,
                "voice_description": description,
                "generated_voice_id": generated_voice_id,
                "labels": labels,
            },
            timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
        )
        voice_id = res.json().get("voice_id")
        if not voice_id:
            raise ElevenLabsError("ElevenLabs no devolvió voice_id.")
        return voice_id

    async def _post(
        self,
        path: str,
        body: dict[str, Any],
        *,
        timeout_seconds: float,
        params: dict[str, str] | None = None,
        accept: str = "application/json",
    ) -> httpx.Response:
        if not self._api_key:
            raise ElevenLabsError("ELEVENLABS_API_KEY no configurado.")
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=timeout_seconds, transport=self._transport
        ) as client:
            try:
                res = await client.post(
                    path,
                    json=body,
                    params=params,
                    headers={"xi-api-key": self._api_key, "Accept": accept},
                )
            except httpx.HTTPError as exc:
                logger.error("elevenlabs_request_failed path=%s error=%s", path, exc)
                raise ElevenLabsError("No se pudo contactar a ElevenLabs.") from exc
        if res.status_code >= 400:
            logger.error(
                "elevenlabs_error path=%s status=%s body=%s", path, res.status_code, res.text[:500]
            )
            raise ElevenLabsError(f"ElevenLabs respondió {res.status_code}.")
        return res
