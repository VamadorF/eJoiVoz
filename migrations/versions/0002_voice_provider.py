"""Voces de varios proveedores de TTS: ElevenLabs y Fish Audio.

`elevenlabs_voice_id` pasa a `provider_voice_id` y cada voz dice su `provider`.
Se suman las voces de Fish Audio del catálogo.

Revision ID: 0002_voice_provider
Revises: 0001_voice_bank
Create Date: 2026-12-16
"""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0002_voice_provider"
down_revision = "0001_voice_bank"
branch_labels = None
depends_on = None

# Copia fija: si el catálogo cambia después, esta revisión no debe cambiar.
FISH_VOICES = [
    {
        "provider": "fish",
        "catalog_key": "FISH_JOVEN_CERCANO",
        "provider_voice_id": "8dedcef5c5a2492a92eddaffc1bb53b9",
        "name": "Joven Narrador Cercano",
        "description": "Masculina, joven, relajada y conversacional.",
        "gender": "masculino",
        "age_min": 20,
        "age_max": 34,
        "styles": ["calido", "sereno"],
        "energy": "soft",
    },
    {
        "provider": "fish",
        "catalog_key": "FISH_COLOMBIANA_CALIDA",
        "provider_voice_id": "e296306da5d449999f6e35c2b9f60aea",
        "name": "Colombiana cálida",
        "description": "Femenina, cálida, serena y expresiva; acento latinoamericano.",
        "gender": "femenino",
        "age_min": 28,
        "age_max": 45,
        "styles": ["calido", "sereno"],
        "energy": "soft",
    },
    {
        "provider": "fish",
        "catalog_key": "FISH_JOVEN_SUAVE",
        "provider_voice_id": "779cbebcb4c04e74b73080a44bc98358",
        "name": "Joven suave",
        "description": "Femenina, joven, suave y conversacional.",
        "gender": "femenino",
        "age_min": 18,
        "age_max": 28,
        "styles": ["calido", "sereno"],
        "energy": "balanced",
    },
    {
        "provider": "fish",
        "catalog_key": "FISH_MUJER_ENERGICA",
        "provider_voice_id": "5e816f5a0658460b960881a24733c418",
        "name": "Mujer enérgica",
        "description": "Femenina, joven, amable y enérgica; acento latinoamericano.",
        "gender": "femenino",
        "age_min": 22,
        "age_max": 34,
        "styles": ["energico", "profesional"],
        "energy": "intense",
    },
    {
        "provider": "fish",
        "catalog_key": "FISH_CHICA_ALEGRE",
        "provider_voice_id": "35929683c49c4ec0bf779dc07d22620b",
        "name": "Chica alegre",
        "description": "Femenina, joven, brillante y rápida.",
        "gender": "femenino",
        "age_min": 18,
        "age_max": 26,
        "styles": ["energico", "jugueton"],
        "energy": "intense",
    },
    {
        "provider": "fish",
        "catalog_key": "FISH_ADAM",
        "provider_voice_id": "9deec9a061894a93a133d2bf45d2e4c0",
        "name": "Adam",
        "description": "Masculina, adulta, segura y enérgica.",
        "gender": "masculino",
        "age_min": 30,
        "age_max": 48,
        "styles": ["seguro", "energico"],
        "energy": "intense",
    },
    {
        "provider": "fish",
        "catalog_key": "FISH_ELITE",
        "provider_voice_id": "dc0746cd45dd40deb6bca32dc87fd7f5",
        "name": "Elite",
        "description": "Masculina, adulta, grave, pausada y profesional.",
        "gender": "masculino",
        "age_min": 30,
        "age_max": 50,
        "styles": ["seguro", "profesional"],
        "energy": "balanced",
    },
]


def upgrade() -> None:
    with op.batch_alter_table("voice_profile") as batch:
        batch.alter_column(
            "elevenlabs_voice_id",
            new_column_name="provider_voice_id",
            existing_type=sa.String(64),
            existing_nullable=False,
        )
        batch.add_column(
            sa.Column("provider", sa.String(20), nullable=False, server_default="elevenlabs")
        )
        batch.create_index("ix_voice_profile_provider", ["provider"])

    voice_profile = sa.table(
        "voice_profile",
        sa.column("id", sa.String),
        sa.column("provider", sa.String),
        sa.column("provider_voice_id", sa.String),
        sa.column("catalog_key", sa.String),
        sa.column("name", sa.String),
        sa.column("description", sa.Text),
        sa.column("gender", sa.String),
        sa.column("age_min", sa.Integer),
        sa.column("age_max", sa.Integer),
        sa.column("styles", sa.JSON),
        sa.column("energy", sa.String),
        sa.column("source", sa.String),
        sa.column("active", sa.Boolean),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(UTC)
    op.bulk_insert(
        voice_profile,
        [
            {
                "id": str(uuid.uuid4()),
                **voice,
                "source": "catalog",
                "active": True,
                "created_at": now,
                "updated_at": now,
            }
            for voice in FISH_VOICES
        ],
    )


def downgrade() -> None:
    keys = [voice["catalog_key"] for voice in FISH_VOICES]
    voice_profile = sa.table("voice_profile", sa.column("catalog_key", sa.String))
    op.execute(voice_profile.delete().where(voice_profile.c.catalog_key.in_(keys)))
    with op.batch_alter_table("voice_profile") as batch:
        batch.drop_index("ix_voice_profile_provider")
        batch.drop_column("provider")
        batch.alter_column(
            "provider_voice_id",
            new_column_name="elevenlabs_voice_id",
            existing_type=sa.String(64),
            existing_nullable=False,
        )
