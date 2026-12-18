"""Dependencias compartidas de los endpoints."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings, get_settings
from ..db import get_session
from ..ejoi_backend import Companion, EjoiBackendClient, EjoiBackendError
from ..security import AuthError, AuthUser, verify_access_token
from ..voice.elevenlabs import ElevenLabsClient
from ..voice.fish import FishAudioClient
from ..voice.service import CompanionVoiceService

SettingsDep = Annotated[Settings, Depends(get_settings)]


async def db_session() -> AsyncIterator[AsyncSession]:
    async for session in get_session():
        yield session


DbDep = Annotated[AsyncSession, Depends(db_session)]


def get_elevenlabs(request: Request) -> ElevenLabsClient:
    return request.app.state.elevenlabs


def get_ejoi_backend(request: Request) -> EjoiBackendClient:
    return request.app.state.ejoi_backend


async def current_user(
    request: Request,
    settings: SettingsDep,
    backend: Annotated[EjoiBackendClient, Depends(get_ejoi_backend)],
    authorization: Annotated[str | None, Header()] = None,
) -> AuthUser:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Falta el token de acceso.")
    token = authorization[7:].strip()
    if settings.jwt_secret:
        try:
            return verify_access_token(token, settings.jwt_secret)
        except AuthError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc

    # Sin JWT_SECRET: eJoi-BE valida el token al devolver el companion del usuario.
    try:
        companion = await backend.get_my_companion(token)
    except EjoiBackendError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    if not companion.user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sesión no válida.")
    request.state.companion = companion
    return AuthUser(user_id=companion.user_id, token=token)


UserDep = Annotated[AuthUser, Depends(current_user)]


async def current_companion(
    request: Request,
    user: UserDep,
    backend: Annotated[EjoiBackendClient, Depends(get_ejoi_backend)],
) -> Companion:
    companion = getattr(request.state, "companion", None)
    if companion is None:
        try:
            companion = await backend.get_my_companion(user.token)
        except EjoiBackendError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
    if companion.user_id and companion.user_id != user.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "El companion no es tuyo.")
    return Companion(
        id=companion.id,
        user_id=user.user_id,
        name=companion.name,
        profile=companion.profile,
        dob=companion.dob,
        description=companion.description,
        psychological_rules=companion.psychological_rules,
    )


CompanionDep = Annotated[Companion, Depends(current_companion)]


def get_fish(request: Request) -> FishAudioClient:
    return request.app.state.fish


def voice_service(
    db: DbDep,
    settings: SettingsDep,
    elevenlabs: Annotated[ElevenLabsClient, Depends(get_elevenlabs)],
    fish: Annotated[FishAudioClient, Depends(get_fish)],
) -> CompanionVoiceService:
    return CompanionVoiceService(
        db,
        provider=settings.tts_provider,
        synthesizers={"elevenlabs": elevenlabs, "fish": fish},
        elevenlabs=elevenlabs,
    )


VoiceServiceDep = Annotated[CompanionVoiceService, Depends(voice_service)]


def require_dev_tools(settings: SettingsDep) -> None:
    """Las herramientas de dev responden 404 fuera de dev."""
    if not settings.voice_dev_tools_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")


def require_internal_token(
    settings: SettingsDep,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> None:
    import hmac

    expected = settings.internal_api_token
    if not expected or not x_internal_token or not hmac.compare_digest(expected, x_internal_token):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
