"""Tablas de eJoiVoz. Los IDs de usuario y companion vienen de eJoi-BE."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class VoiceProfile(Base):
    """Voz del banco. `catalog` = las 7 voces históricas; `designed` = creadas con Voice Design."""

    __tablename__ = "voice_profile"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    # Proveedor de TTS de la voz (elevenlabs | fish) y su id allá.
    provider: Mapped[str] = mapped_column(String(20), default="elevenlabs", index=True)
    provider_voice_id: Mapped[str] = mapped_column(String(64), unique=True)
    catalog_key: Mapped[str | None] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    gender: Mapped[str] = mapped_column(String(20))  # femenino | masculino | neutro
    age_min: Mapped[int] = mapped_column(Integer)
    age_max: Mapped[int] = mapped_column(Integer)
    styles: Mapped[list[str]] = mapped_column(JSON, default=list)
    energy: Mapped[str] = mapped_column(String(20))  # soft | balanced | intense
    source: Mapped[str] = mapped_column(String(20))  # catalog | designed
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class CompanionVoice(Base):
    """Voz asignada a un companion de eJoi-BE, con sus ajustes propios."""

    __tablename__ = "companion_voice"

    companion_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    voice_profile_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("voice_profile.id", ondelete="RESTRICT"), index=True
    )
    settings: Mapped[dict] = mapped_column(JSON)
    # Rasgos del perfil con los que se eligió la voz (para detectar cambios de género/edad).
    traits: Mapped[dict] = mapped_column(JSON)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    voice_profile: Mapped[VoiceProfile] = relationship(lazy="joined")


class VoiceAudio(Base):
    """Audio generado (muestras, previews de Voice Design, TTS). Se sirve por enlace firmado."""

    __tablename__ = "voice_audio"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    companion_id: Mapped[str] = mapped_column(String(36), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # preview | sample | speech
    generated_voice_id: Mapped[str | None] = mapped_column(String(64), index=True)
    audio: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


class CallSession(Base):
    """Llamada en vivo con Fish Audio Converse (ver `ejoivoz.converse`)."""

    __tablename__ = "call_session"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    companion_id: Mapped[str] = mapped_column(String(36))
    room_name: Mapped[str] = mapped_column(String(120), unique=True)  # nombre para logs
    status: Mapped[str] = mapped_column(String(20), default="created")  # created | active | ended
    # Voz, instrucciones y límites de la llamada (CallConfig), fijados al crearla.
    config: Mapped[dict | None] = mapped_column(JSON)
    end_reason: Mapped[str | None] = mapped_column(String(40))
    max_seconds: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
