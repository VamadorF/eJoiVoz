"""Endpoints de llamadas."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select, update

from ..calls import CallMetadata, build_call_instructions, build_participant_token, new_room_name
from ..models import CallSession, utcnow
from ..voice.service import VoiceBankEmptyError
from .deps import CompanionDep, DbDep, SettingsDep, UserDep, VoiceServiceDep
from .schemas import CallOut, VoiceOut

router = APIRouter(prefix="/v1/calls", tags=["calls"])


@router.post("", response_model=CallOut, status_code=status.HTTP_201_CREATED)
async def start_call(
    companion: CompanionDep,
    service: VoiceServiceDep,
    settings: SettingsDep,
    db: DbDep,
) -> CallOut:
    """Crea la llamada: sala de LiveKit + token del usuario con el agente despachado.

    Una llamada abierta por usuario: si había otra, se da por terminada.
    """
    if not settings.livekit_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Llamadas no configuradas.")
    try:
        assignment = await service.resolve(companion)
    except VoiceBankEmptyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc

    await db.execute(
        update(CallSession)
        .where(CallSession.user_id == companion.user_id, CallSession.status == "created")
        .values(status="ended", end_reason="replaced", ended_at=utcnow())
    )
    call = CallSession(
        user_id=companion.user_id,
        companion_id=companion.id,
        room_name=new_room_name(companion.user_id),
        max_seconds=settings.call_max_seconds,
    )
    db.add(call)
    await db.flush()

    metadata = CallMetadata(
        call_id=call.id,
        companion_id=companion.id,
        companion_name=companion.name,
        voice_id=assignment.voice_profile.elevenlabs_voice_id,
        voice_settings=assignment.settings,
        instructions=build_call_instructions(companion),
        max_seconds=call.max_seconds,
    )
    token = build_participant_token(
        api_key=settings.livekit_api_key or "",
        api_secret=settings.livekit_api_secret or "",
        user_id=companion.user_id,
        room_name=call.room_name,
        agent_name=settings.livekit_agent_name,
        metadata=metadata,
    )
    await db.commit()

    return CallOut(
        call_id=call.id,
        room_name=call.room_name,
        livekit_url=settings.livekit_url or "",
        token=token,
        max_seconds=call.max_seconds,
        voice=VoiceOut.of(assignment.voice_profile),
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
