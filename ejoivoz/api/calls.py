"""Endpoints de llamadas (Fish Audio Converse; ver `ejoivoz.converse`)."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Response, WebSocket, status
from sqlalchemy import select, update

from ..calls import (
    FISH_MAX_SESSION_SECONDS,
    CallConfig,
    build_call_instructions,
    new_session_name,
    sign_call_ticket,
    verify_call_ticket,
)
from ..config import Settings, get_settings
from ..converse import (
    CallBridge,
    FishSessionError,
    StarletteClientLink,
    WebsocketFishLink,
    openai_llm,
)
from ..db import session_scope
from ..models import CallSession, utcnow
from ..voice.service import VoiceBankEmptyError
from .deps import CompanionDep, DbDep, SettingsDep, UserDep, VoiceServiceDep
from .schemas import CallOut, VoiceOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/calls", tags=["calls"])

# Una llamada creada que nadie abrió en este tiempo ya no se puede abrir.
CALL_OPEN_WINDOW = timedelta(minutes=5)
# Cierres del WebSocket del navegador (rango 4000-4999 de la app).
CLOSE_UNAUTHORIZED = 4401
CLOSE_UNAVAILABLE = 4503


@router.post("", response_model=CallOut, status_code=status.HTTP_201_CREATED)
async def start_call(
    companion: CompanionDep,
    service: VoiceServiceDep,
    settings: SettingsDep,
    db: DbDep,
) -> CallOut:
    """Crea la llamada y devuelve la ruta del WebSocket con un ticket de un solo uso.

    Una llamada abierta por usuario: si había otra, se da por terminada.
    """
    if not settings.calls_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Llamadas no configuradas.")
    try:
        assignment = await service.resolve(companion)
    except VoiceBankEmptyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    voice = assignment.voice_profile
    if voice.provider != "fish":
        # Converse habla solo con voces de Fish.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Las llamadas necesitan una voz de Fish Audio."
        )

    await db.execute(
        update(CallSession)
        .where(CallSession.user_id == companion.user_id, CallSession.status != "ended")
        .values(status="ended", end_reason="replaced", ended_at=utcnow())
    )
    max_seconds = min(settings.call_max_seconds, FISH_MAX_SESSION_SECONDS - 30)
    config = CallConfig(
        companion_name=companion.name,
        voice_id=voice.provider_voice_id,
        instructions=build_call_instructions(companion),
        language=settings.call_language,
        max_seconds=max_seconds,
    )
    call = CallSession(
        user_id=companion.user_id,
        companion_id=companion.id,
        room_name=new_session_name(companion.user_id),
        max_seconds=max_seconds,
        config=config.to_dict(),
    )
    db.add(call)
    await db.commit()

    ticket = sign_call_ticket(call.id, settings.signing_secret)
    return CallOut(
        call_id=call.id,
        stream_path=f"/v1/calls/{call.id}/stream?ticket={ticket}",
        max_seconds=max_seconds,
        voice=VoiceOut.of(voice),
    )


@router.post("/{call_id}/end", status_code=status.HTTP_204_NO_CONTENT)
async def end_call(call_id: str, user: UserDep, db: DbDep) -> Response:
    """Cuelga la llamada (idempotente). Una llamada ajena responde 404."""
    result = await db.execute(
        select(CallSession).where(CallSession.id == call_id, CallSession.user_id == user.user_id)
    )
    call = result.scalar_one_or_none()
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Llamada no encontrada.")
    if call.status != "ended":
        call.status = "ended"
        call.end_reason = "hangup"
        call.ended_at = utcnow()
        await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _claim_call(call_id: str, ticket: str, settings: Settings) -> CallConfig | None:
    """Valida el ticket y marca la llamada como activa: cada llamada se abre una sola vez."""
    if not verify_call_ticket(call_id, ticket, settings.signing_secret):
        return None
    async with session_scope() as db:
        call = await db.get(CallSession, call_id)
        if call is None or call.status != "created" or not call.config:
            return None
        created = call.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=utcnow().tzinfo)
        if utcnow() - created > CALL_OPEN_WINDOW:
            return None
        call.status = "active"
        await db.commit()
        return CallConfig.from_dict(call.config)


async def _finish_call(call_id: str, reason: str) -> None:
    async with session_scope() as db:
        call = await db.get(CallSession, call_id)
        if call is not None and call.status != "ended":
            call.status = "ended"
            call.end_reason = reason
            call.ended_at = utcnow()
            await db.commit()


@router.websocket("/{call_id}/stream")
async def call_stream(
    websocket: WebSocket,
    call_id: str,
    settings: Annotated[Settings, Depends(get_settings)],
    ticket: Annotated[str, Query()] = "",
) -> None:
    """Audio de la llamada en vivo: micrófono (PCM 24 kHz) de ida, voz del companion de vuelta."""
    config = await _claim_call(call_id, ticket, settings)
    if config is None:
        await websocket.close(code=CLOSE_UNAUTHORIZED)
        return
    await websocket.accept()
    client = StarletteClientLink(websocket)
    reason = "error"
    try:
        fish = await websocket.app.state.fish_connect()
    except Exception:  # noqa: BLE001
        logger.exception("fish_connect_failed call_id=%s", call_id)
        await _finish_call(call_id, "fish_unavailable")
        await websocket.close(code=CLOSE_UNAVAILABLE)
        return

    logger.info("call_started call_id=%s", call_id)
    bridge = CallBridge(
        config, fish=fish, client=client, llm=websocket.app.state.call_llm, call_id=call_id
    )
    try:
        reason = await bridge.run()
    except FishSessionError as exc:
        logger.warning("call_fish_closed call_id=%s error=%s", call_id, exc)
        reason = "fish_error"
    finally:
        logger.info("call_ended call_id=%s reason=%s", call_id, reason)
        # Aunque cancelen esta tarea (el servidor corta la conexión), la llamada queda cerrada.
        await asyncio.shield(_finish_call(call_id, reason))
        if reason != "client_gone":
            code = 1000 if reason in ("hangup", "time_limit") else CLOSE_UNAVAILABLE
            try:
                await websocket.close(code=code)
            except RuntimeError:
                pass


def setup_call_clients(app: FastAPI, settings: Settings) -> None:
    """Fish y el LLM de las llamadas; los tests los reemplazan por dobles."""

    async def fish_connect() -> WebsocketFishLink:
        return await WebsocketFishLink.connect(settings.fish_api_key or "")

    app.state.fish_connect = fish_connect
    app.state.call_llm = openai_llm(settings.openai_api_key or "", settings.call_llm_model)
