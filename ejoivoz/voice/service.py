"""Voz de cada companion: asignación, muestras, TTS y herramientas de dev."""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..ejoi_backend import Companion
from ..models import CompanionVoice, VoiceAudio, VoiceProfile, utcnow
from .elevenlabs import ElevenLabsClient
from .errors import ProviderFeatureUnavailableError, VoiceProviderError
from .matching import (
    VoiceTraits,
    age_from_dob,
    build_voice_design_description,
    build_voice_design_sample_text,
    derive_voice_settings,
    derive_voice_traits,
    pick_voice,
    score_voice,
)

logger = logging.getLogger(__name__)

AUDIO_RETENTION = timedelta(hours=24)
AGE_RANGE_HALF_WIDTH = 6


class VoiceBankEmptyError(Exception):
    pass


class PreviewNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class DesignedPreview:
    audio_id: str
    generated_voice_id: str
    duration_secs: float


class Synthesizer(Protocol):
    async def synthesize(self, text: str, voice_id: str, settings: dict[str, Any]) -> bytes: ...


def traits_for(companion: Companion) -> VoiceTraits:
    return derive_voice_traits(companion.profile, age_from_dob(companion.dob))


class CompanionVoiceService:
    """Voz de cada companion con el proveedor de TTS activo (`TTS_PROVIDER`).

    El banco tiene voces de varios proveedores; solo se asignan las del activo.
    Al cambiar de proveedor, cada companion recibe una voz nueva la próxima vez
    que habla.
    """

    def __init__(
        self,
        session: AsyncSession,
        *,
        provider: str,
        synthesizers: Mapping[str, Synthesizer],
        elevenlabs: ElevenLabsClient,
    ) -> None:
        self._db = session
        self._provider = provider
        self._synthesizers = synthesizers
        self._elevenlabs = elevenlabs

    @property
    def provider(self) -> str:
        return self._provider

    # ---------- asignación ----------

    async def resolve(self, companion: Companion) -> CompanionVoice:
        """Voz con la que habla el companion; la asigna si todavía no tiene.

        Si el perfil cambió y la voz dejó de ser compatible (p. ej. cambió el
        género), elige otra. Si sigue siendo compatible no se toca, para que la
        voz no cambie sin motivo.
        """
        current = await self.get_assignment(companion.id)
        traits = traits_for(companion)
        if (
            current is not None
            and current.voice_profile.active
            and current.voice_profile.provider == self._provider
        ):
            if math.isfinite(score_voice(traits, current.voice_profile)):
                return current
            reassigned = await self.assign_best_match(
                companion, exclude_ids=[current.voice_profile_id]
            )
            return reassigned or current

        assigned = await self.assign_best_match(companion)
        if assigned is None:
            raise VoiceBankEmptyError("El banco de voces está vacío.")
        return assigned

    async def get_assignment(self, companion_id: str) -> CompanionVoice | None:
        return await self._db.get(CompanionVoice, companion_id)

    async def active_voices(self) -> Sequence[VoiceProfile]:
        result = await self._db.execute(
            select(VoiceProfile).where(
                VoiceProfile.active.is_(True), VoiceProfile.provider == self._provider
            )
        )
        return result.scalars().all()

    async def assign_best_match(
        self, companion: Companion, exclude_ids: Sequence[str] = ()
    ) -> CompanionVoice | None:
        voice = pick_voice(
            traits_for(companion),
            await self.active_voices(),
            seed=companion.id,
            exclude_ids=exclude_ids,
        )
        if voice is None:
            logger.warning("voice_bank_empty companion_id=%s", companion.id)
            return None
        return await self.save_assignment(companion, voice)

    async def assign_catalog_voice(
        self, companion: Companion, catalog_key: str
    ) -> CompanionVoice | None:
        result = await self._db.execute(
            select(VoiceProfile).where(
                VoiceProfile.catalog_key == catalog_key.upper(),
                VoiceProfile.active.is_(True),
                VoiceProfile.provider == self._provider,
            )
        )
        voice = result.scalar_one_or_none()
        return await self.save_assignment(companion, voice) if voice else None

    async def save_assignment(self, companion: Companion, voice: VoiceProfile) -> CompanionVoice:
        traits = traits_for(companion)
        settings = derive_voice_settings(f"{companion.id}:{voice.id}", traits.energy)
        assignment = await self.get_assignment(companion.id)
        if assignment is None:
            assignment = CompanionVoice(companion_id=companion.id, user_id=companion.user_id)
            self._db.add(assignment)
        assignment.user_id = companion.user_id or assignment.user_id
        assignment.voice_profile_id = voice.id
        assignment.voice_profile = voice
        assignment.settings = settings
        assignment.traits = traits.to_dict()
        assignment.assigned_at = utcnow()
        await self._db.commit()
        logger.info("voice_assigned companion_id=%s voice_profile_id=%s", companion.id, voice.id)
        return assignment

    # ---------- audio ----------

    async def speak(self, companion: Companion, text: str) -> VoiceAudio:
        """TTS con la voz del companion."""
        assignment = await self.resolve(companion)
        audio = await self._synthesize(assignment, text)
        return await self.store_audio(companion.id, "speech", audio)

    async def sample(self, companion: Companion) -> tuple[CompanionVoice, VoiceAudio]:
        assignment = await self.resolve(companion)
        audio = await self._synthesize(assignment, build_voice_design_sample_text(companion.name))
        return assignment, await self.store_audio(companion.id, "sample", audio)

    async def _synthesize(self, assignment: CompanionVoice, text: str) -> bytes:
        voice = assignment.voice_profile
        synthesizer = self._synthesizers.get(voice.provider)
        if synthesizer is None:
            raise VoiceProviderError(f"Proveedor de voz desconocido: {voice.provider}.")
        return await synthesizer.synthesize(text, voice.provider_voice_id, assignment.settings)

    async def store_audio(
        self, companion_id: str, kind: str, audio: bytes, generated_voice_id: str | None = None
    ) -> VoiceAudio:
        await self._db.execute(
            delete(VoiceAudio).where(VoiceAudio.created_at < utcnow() - AUDIO_RETENTION)
        )
        row = VoiceAudio(
            companion_id=companion_id,
            kind=kind,
            audio=audio,
            generated_voice_id=generated_voice_id,
        )
        self._db.add(row)
        await self._db.commit()
        return row

    # ---------- herramientas de dev ----------

    async def reassign(self, companion: Companion) -> tuple[CompanionVoice, VoiceAudio]:
        """Regenerar rápido: siguiente mejor voz del banco, distinta de la actual."""
        current = await self.get_assignment(companion.id)
        exclude = [current.voice_profile_id] if current else []
        # Banco con una sola voz compatible: no hay otra que dar, se mantiene.
        if await self.assign_best_match(companion, exclude_ids=exclude) is None:
            await self.resolve(companion)
        return await self.sample(companion)

    async def design(self, companion: Companion) -> tuple[str, VoiceTraits, list[DesignedPreview]]:
        """Voice Design en vivo con la descripción del perfil del companion."""
        self._require_elevenlabs("Voice Design")
        traits = traits_for(companion)
        description = build_voice_design_description(traits)
        previews = await self._elevenlabs.design_previews(
            description=description, text=build_voice_design_sample_text(companion.name)
        )
        stored: list[DesignedPreview] = []
        for preview in previews:
            row = await self.store_audio(
                companion.id, "preview", preview.audio, preview.generated_voice_id
            )
            stored.append(
                DesignedPreview(row.id, preview.generated_voice_id, preview.duration_secs)
            )
        logger.info("voice_design_previews companion_id=%s count=%s", companion.id, len(stored))
        return description, traits, stored

    async def promote(
        self, companion: Companion, generated_voice_id: str, description: str
    ) -> CompanionVoice:
        """Guarda en ElevenLabs la preview elegida, la suma al banco y la asigna.

        Ocupa un lugar de voz de la cuenta de ElevenLabs.
        """
        self._require_elevenlabs("Guardar voces diseñadas")
        # Solo se aceptan previews generadas para este companion.
        result = await self._db.execute(
            select(VoiceAudio.id).where(
                VoiceAudio.companion_id == companion.id,
                VoiceAudio.kind == "preview",
                VoiceAudio.generated_voice_id == generated_voice_id,
            )
        )
        if result.first() is None:
            raise PreviewNotFoundError("Esa preview no existe para tu companion.")

        traits = traits_for(companion)
        name = f"eJoi {traits.gender} {traits.age} {'-'.join(traits.styles) or 'natural'}"[:100]
        provider_voice_id = await self._elevenlabs.create_voice_from_preview(
            name=name,
            description=description,
            generated_voice_id=generated_voice_id,
            labels={"app": "ejoi", "gender": traits.gender, "energy": traits.energy},
        )
        voice = VoiceProfile(
            provider="elevenlabs",
            provider_voice_id=provider_voice_id,
            name=name,
            description=description,
            gender=traits.gender,
            age_min=max(18, traits.age - AGE_RANGE_HALF_WIDTH),
            age_max=traits.age + AGE_RANGE_HALF_WIDTH,
            styles=list(traits.styles),
            energy=traits.energy,
            source="designed",
            active=True,
        )
        self._db.add(voice)
        await self._db.flush()
        logger.info(
            "voice_bank_promoted voice_profile_id=%s companion_id=%s", voice.id, companion.id
        )
        return await self.save_assignment(companion, voice)

    def _require_elevenlabs(self, feature: str) -> None:
        if self._provider != "elevenlabs":
            raise ProviderFeatureUnavailableError(
                f"{feature} solo existe con ElevenLabs (proveedor activo: {self._provider})."
            )
