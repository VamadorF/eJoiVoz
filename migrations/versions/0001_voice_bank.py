"""Banco de voces, voz por companion, audio generado y sesiones de llamada.

Revision ID: 0001_voice_bank
Revises:
Create Date: 2026-12-11
"""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from ejoivoz.voice.catalog import ELEVENLABS_VOICES

revision = "0001_voice_bank"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    voice_profile = op.create_table(
        "voice_profile",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("elevenlabs_voice_id", sa.String(64), nullable=False, unique=True),
        sa.Column("catalog_key", sa.String(40), unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("gender", sa.String(20), nullable=False),
        sa.Column("age_min", sa.Integer, nullable=False),
        sa.Column("age_max", sa.Integer, nullable=False),
        sa.Column("styles", sa.JSON, nullable=False),
        sa.Column("energy", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_voice_profile_active", "voice_profile", ["active"])

    op.create_table(
        "companion_voice",
        sa.Column("companion_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column(
            "voice_profile_id",
            sa.String(36),
            sa.ForeignKey("voice_profile.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("settings", sa.JSON, nullable=False),
        sa.Column("traits", sa.JSON, nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_companion_voice_user_id", "companion_voice", ["user_id"])
    op.create_index("ix_companion_voice_voice_profile_id", "companion_voice", ["voice_profile_id"])

    op.create_table(
        "voice_audio",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("companion_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("generated_voice_id", sa.String(64)),
        sa.Column("audio", sa.LargeBinary, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_voice_audio_companion_id", "voice_audio", ["companion_id"])
    op.create_index("ix_voice_audio_generated_voice_id", "voice_audio", ["generated_voice_id"])
    op.create_index("ix_voice_audio_created_at", "voice_audio", ["created_at"])

    op.create_table(
        "call_session",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("companion_id", sa.String(36), nullable=False),
        sa.Column("room_name", sa.String(120), nullable=False, unique=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("end_reason", sa.String(40)),
        sa.Column("max_seconds", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_call_session_user_id", "call_session", ["user_id"])

    now = datetime.now(UTC)
    op.bulk_insert(
        voice_profile,
        [
            {
                "id": str(uuid.uuid4()),
                # Esquema de esta revisión: la columna todavía se llama elevenlabs_voice_id.
                **{k: v for k, v in voice.items() if k not in ("provider", "provider_voice_id")},
                "elevenlabs_voice_id": voice["provider_voice_id"],
                "source": "catalog",
                "active": True,
                "created_at": now,
                "updated_at": now,
            }
            for voice in ELEVENLABS_VOICES
        ],
    )


def downgrade() -> None:
    op.drop_table("call_session")
    op.drop_table("voice_audio")
    op.drop_table("companion_voice")
    op.drop_table("voice_profile")
