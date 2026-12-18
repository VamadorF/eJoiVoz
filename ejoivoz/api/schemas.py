"""Modelos de request/response de la API."""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..models import CompanionVoice, VoiceProfile


class VoiceOut(BaseModel):
    id: str
    provider: str
    name: str
    description: str | None
    source: str
    catalog_key: str | None = Field(serialization_alias="catalogKey")
    gender: str
    age_min: int = Field(serialization_alias="ageMin")
    age_max: int = Field(serialization_alias="ageMax")
    styles: list[str]
    energy: str

    @classmethod
    def of(cls, voice: VoiceProfile) -> VoiceOut:
        return cls(
            id=voice.id,
            provider=voice.provider,
            name=voice.name,
            description=voice.description,
            source=voice.source,
            catalog_key=voice.catalog_key,
            gender=voice.gender,
            age_min=voice.age_min,
            age_max=voice.age_max,
            styles=list(voice.styles or []),
            energy=voice.energy,
        )


class TraitsOut(BaseModel):
    gender: str
    age: int
    styles: list[str]
    energy: str


class CompanionVoiceOut(BaseModel):
    voice: VoiceOut | None
    settings: dict | None
    traits: TraitsOut
    dev_tools_enabled: bool = Field(serialization_alias="devToolsEnabled")


class VoiceSampleOut(BaseModel):
    voice: VoiceOut
    settings: dict
    sample_url: str = Field(serialization_alias="sampleUrl")

    @classmethod
    def of(cls, assignment: CompanionVoice, sample_url: str) -> VoiceSampleOut:
        return cls(
            voice=VoiceOut.of(assignment.voice_profile),
            settings=assignment.settings,
            sample_url=sample_url,
        )


class PreviewOut(BaseModel):
    generated_voice_id: str = Field(serialization_alias="generatedVoiceId")
    duration_secs: float = Field(serialization_alias="durationSecs")
    sample_url: str = Field(serialization_alias="sampleUrl")


class DesignOut(BaseModel):
    description: str
    traits: TraitsOut
    previews: list[PreviewOut]


class PromoteIn(BaseModel):
    generated_voice_id: str = Field(alias="generatedVoiceId", pattern=r"^[A-Za-z0-9_-]{8,64}$")
    description: str = Field(min_length=20, max_length=1000)


class PromoteOut(BaseModel):
    voice: VoiceOut
    settings: dict


class SpeechIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class SpeechOut(BaseModel):
    audio_url: str = Field(serialization_alias="audioUrl")


class CallOut(BaseModel):
    call_id: str = Field(serialization_alias="callId")
    # Ruta del WebSocket de audio (relativa a este servicio), con su ticket de un solo uso.
    stream_path: str = Field(serialization_alias="streamPath")
    max_seconds: int = Field(serialization_alias="maxSeconds")
    voice: VoiceOut


class InternalCompanionIn(BaseModel):
    """Companion tal como lo devuelve eJoi-BE (`GET /companion/me`)."""

    id: str
    user_id: str = Field(alias="userId")
    name: str = ""
    dob: str | None = None
    json_rules: dict | None = Field(default=None, alias="jsonRules")
    voice_key: str | None = Field(default=None, alias="voiceKey")
