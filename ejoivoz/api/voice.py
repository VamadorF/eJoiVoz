"""Voz del companion: consulta, TTS y herramientas de dev."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from ..config import Settings
from ..ejoi_backend import Companion
from ..models import VoiceAudio
from ..security import sign_audio, verify_audio_signature
from ..voice.catalog import CATALOG_KEYS
from ..voice.errors import ProviderFeatureUnavailableError, VoiceProviderError
from ..voice.service import (
    CompanionVoiceService,
    PreviewNotFoundError,
    VoiceBankEmptyError,
    traits_for,
)
from .deps import (
    CompanionDep,
    DbDep,
    SettingsDep,
    VoiceServiceDep,
    require_dev_tools,
    require_internal_token,
)
from .schemas import (
    CompanionVoiceOut,
    DesignOut,
    InternalCompanionIn,
    PreviewOut,
    PromoteIn,
    PromoteOut,
    SpeechIn,
    SpeechOut,
    TraitsOut,
    VoiceOut,
    VoiceSampleOut,
)

router = APIRouter(prefix="/v1/voice", tags=["voice"])
audio_router = APIRouter(prefix="/v1/audio", tags=["audio"])
internal_router = APIRouter(prefix="/internal", tags=["internal"], include_in_schema=False)

DevTools = Annotated[None, Depends(require_dev_tools)]


def audio_url(settings: Settings, request: Request, audio: VoiceAudio) -> str:
    expires, signature = sign_audio(
        audio.id, settings.signing_secret, settings.audio_url_ttl_seconds
    )
    base = settings.public_base_url.rstrip("/") or str(request.base_url).rstrip("/")
    return f"{base}/v1/audio/{audio.id}.mp3?exp={expires}&sig={signature}"


def _upstream_error(exc: Exception) -> HTTPException:
    if isinstance(exc, VoiceBankEmptyError):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc))
    if isinstance(exc, PreviewNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    if isinstance(exc, ProviderFeatureUnavailableError):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc))


async def _resolve_or_fail(service: CompanionVoiceService, companion: Companion):
    try:
        return await service.resolve(companion)
    except VoiceBankEmptyError as exc:
        raise _upstream_error(exc) from exc


@router.get("", response_model=CompanionVoiceOut)
async def get_voice(
    companion: CompanionDep, service: VoiceServiceDep, settings: SettingsDep
) -> CompanionVoiceOut:
    """Voz actual del companion (la asigna si todavía no tiene)."""
    assignment = await _resolve_or_fail(service, companion)
    return CompanionVoiceOut(
        voice=VoiceOut.of(assignment.voice_profile),
        settings=assignment.settings,
        traits=TraitsOut(**traits_for(companion).to_dict()),
        dev_tools_enabled=settings.voice_dev_tools_enabled,
    )


@router.post("/speech", response_model=SpeechOut)
async def speech(
    body: SpeechIn,
    request: Request,
    companion: CompanionDep,
    service: VoiceServiceDep,
    settings: SettingsDep,
) -> SpeechOut:
    """Convierte un texto en audio con la voz del companion."""
    try:
        audio = await service.speak(companion, body.text)
    except (VoiceProviderError, VoiceBankEmptyError) as exc:
        raise _upstream_error(exc) from exc
    return SpeechOut(audio_url=audio_url(settings, request, audio))


@router.post("/sample", response_model=VoiceSampleOut)
async def sample(
    _: DevTools,
    request: Request,
    companion: CompanionDep,
    service: VoiceServiceDep,
    settings: SettingsDep,
) -> VoiceSampleOut:
    try:
        assignment, audio = await service.sample(companion)
    except (VoiceProviderError, VoiceBankEmptyError) as exc:
        raise _upstream_error(exc) from exc
    return VoiceSampleOut.of(assignment, audio_url(settings, request, audio))


@router.post("/reassign", response_model=VoiceSampleOut)
async def reassign(
    _: DevTools,
    request: Request,
    companion: CompanionDep,
    service: VoiceServiceDep,
    settings: SettingsDep,
) -> VoiceSampleOut:
    try:
        assignment, audio = await service.reassign(companion)
    except (VoiceProviderError, VoiceBankEmptyError) as exc:
        raise _upstream_error(exc) from exc
    return VoiceSampleOut.of(assignment, audio_url(settings, request, audio))


@router.post("/design", response_model=DesignOut)
async def design(
    _: DevTools,
    request: Request,
    companion: CompanionDep,
    service: VoiceServiceDep,
    settings: SettingsDep,
    db: DbDep,
) -> DesignOut:
    try:
        description, traits, previews = await service.design(companion)
    except VoiceProviderError as exc:
        raise _upstream_error(exc) from exc
    out: list[PreviewOut] = []
    for preview in previews:
        row = await db.get(VoiceAudio, preview.audio_id)
        out.append(
            PreviewOut(
                generated_voice_id=preview.generated_voice_id,
                duration_secs=preview.duration_secs,
                sample_url=audio_url(settings, request, row),
            )
        )
    return DesignOut(description=description, traits=TraitsOut(**traits.to_dict()), previews=out)


@router.post("/promote", response_model=PromoteOut)
async def promote(
    _: DevTools, body: PromoteIn, companion: CompanionDep, service: VoiceServiceDep
) -> PromoteOut:
    try:
        assignment = await service.promote(companion, body.generated_voice_id, body.description)
    except (VoiceProviderError, PreviewNotFoundError) as exc:
        raise _upstream_error(exc) from exc
    return PromoteOut(voice=VoiceOut.of(assignment.voice_profile), settings=assignment.settings)


@audio_router.get("/{audio_id}.mp3")
async def get_audio(
    audio_id: str, exp: int, sig: str, db: DbDep, settings: SettingsDep
) -> Response:
    """Audio por enlace firmado, para que el reproductor lo cargue sin cabeceras de auth."""
    if not verify_audio_signature(audio_id, exp, sig, settings.signing_secret):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    row = await db.get(VoiceAudio, audio_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    return Response(
        content=row.audio,
        media_type="audio/mpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@internal_router.post("/companions/voice", response_model=VoiceOut)
async def assign_from_backend(
    _: Annotated[None, Depends(require_internal_token)],
    body: InternalCompanionIn,
    service: VoiceServiceDep,
) -> VoiceOut:
    """eJoi-BE avisa que creó o editó un companion: se le asigna o ajusta la voz.

    Si trae `voiceKey` (el usuario eligió una voz del catálogo en Editar eJoi), esa manda.
    """
    companion = Companion.from_api(
        {
            "id": body.id,
            "userId": body.user_id,
            "name": body.name,
            "dob": body.dob,
            "jsonRules": body.json_rules or {},
        }
    )
    assignment = None
    if body.voice_key:
        if body.voice_key.upper() not in CATALOG_KEYS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "voiceKey no es una voz del catálogo.")
        # Una voz de otro proveedor (p. ej. NORAH de ElevenLabs con Fish activo) no se
        # puede usar: se elige la mejor del proveedor activo.
        assignment = await service.assign_catalog_voice(companion, body.voice_key)
    if assignment is None:
        assignment = await _resolve_or_fail(service, companion)
    return VoiceOut.of(assignment.voice_profile)
