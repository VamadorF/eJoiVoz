"""Agente de llamadas de eJoi (LiveKit Agents).

El API (`POST /v1/calls`) despacha este agente a la sala con la metadata del
companion: voz de ElevenLabs, ajustes e instrucciones. El agente escucha
(Silero VAD + detector de turnos), permite interrupciones y responde con la
voz del companion.

Arranque:
    python -m agent.worker download-files   # una vez: modelos locales
    python -m agent.worker dev              # desarrollo
    python -m agent.worker start            # producción
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    JobProcess,
    cli,
    inference,
)
from livekit.plugins import elevenlabs, openai, silero
from pydantic_settings import BaseSettings, SettingsConfigDict

from ejoivoz.calls import CallMetadata

logger = logging.getLogger("ejoivoz.agent")

AGENT_NAME = os.getenv("LIVEKIT_AGENT_NAME", "ejoi-voice")
GOODBYE_GRACE_SECONDS = 8


class AgentSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openai_api_key: str | None = None
    elevenlabs_api_key: str | None = None
    call_llm_model: str = "gpt-4.1-mini"
    call_stt_model: str = "gpt-4o-mini-transcribe"
    call_tts_model: str = "eleven_flash_v2_5"
    call_language: str = "es"


def greeting_instructions(metadata: CallMetadata) -> str:
    return (
        "La persona acaba de llamarte. Contesta con un saludo breve y cálido, "
        f"como {metadata.companion_name or 'su eJoi'} contestaría una llamada de alguien cercano, "
        "y deja que hable."
    )


def build_session_kwargs(metadata: CallMetadata, cfg: AgentSettings, vad: Any) -> dict[str, Any]:
    """Pipeline de la llamada: STT → LLM → TTS con la voz del companion.

    Turnos: Silero VAD + detector de turnos (fin semántico de la idea).
    Interrupciones adaptativas: distingue interrupciones reales de asentimientos.
    """
    settings = metadata.voice_settings
    voice_settings = elevenlabs.VoiceSettings(
        stability=float(settings.get("stability", 0.5)),
        similarity_boost=float(settings.get("similarity_boost", 0.8)),
        style=float(settings.get("style", 0.45)),
        speed=float(settings.get("speed", 1.0)),
        use_speaker_boost=bool(settings.get("use_speaker_boost", True)),
    )
    api_keys: dict[str, Any] = {}
    if cfg.openai_api_key:
        api_keys["api_key"] = cfg.openai_api_key
    tts_kwargs: dict[str, Any] = {}
    if cfg.elevenlabs_api_key:
        tts_kwargs["api_key"] = cfg.elevenlabs_api_key

    return {
        "stt": openai.STT(model=cfg.call_stt_model, language=cfg.call_language, **api_keys),
        "llm": openai.LLM(model=cfg.call_llm_model, temperature=0.8, **api_keys),
        "tts": elevenlabs.TTS(
            voice_id=metadata.voice_id,
            model=cfg.call_tts_model,
            voice_settings=voice_settings,
            language=cfg.call_language,
            **tts_kwargs,
        ),
        "vad": vad,
        "turn_handling": {
            "turn_detection": inference.TurnDetector(),
            "endpointing": {"mode": "dynamic"},
            "interruption": {"mode": "adaptive", "resume_false_interruption": True},
        },
    }


def prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load()


server = AgentServer(setup_fnc=prewarm)


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    metadata = CallMetadata.from_json(ctx.job.metadata)
    cfg = AgentSettings()
    logger.info("call_started call_id=%s companion_id=%s", metadata.call_id, metadata.companion_id)

    session = AgentSession(**build_session_kwargs(metadata, cfg, ctx.proc.userdata["vad"]))
    await session.start(agent=Agent(instructions=metadata.instructions), room=ctx.room)
    session.generate_reply(instructions=greeting_instructions(metadata))

    async def enforce_max_duration() -> None:
        await asyncio.sleep(max(30, metadata.max_seconds))
        logger.info("call_time_limit call_id=%s", metadata.call_id)
        handle = session.generate_reply(
            instructions=(
                "Se terminó el tiempo de la llamada. Despídete en una sola frase cariñosa."
            ),
            allow_interruptions=False,
        )
        try:
            await asyncio.wait_for(handle.wait_for_playout(), GOODBYE_GRACE_SECONDS)
        except TimeoutError:
            pass
        await ctx.delete_room()

    limit = asyncio.create_task(enforce_max_duration())

    async def cancel_limit() -> None:
        limit.cancel()
        logger.info("call_ended call_id=%s", metadata.call_id)

    ctx.add_shutdown_callback(cancel_limit)


if __name__ == "__main__":
    cli.run_app(server)
