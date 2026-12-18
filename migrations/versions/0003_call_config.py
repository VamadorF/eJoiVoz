"""Llamadas con Fish Audio Converse: la configuración de cada llamada se guarda con ella.

Revision ID: 0003_call_config
Revises: 0002_voice_provider
Create Date: 2026-12-16
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_call_config"
down_revision = "0002_voice_provider"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("call_session") as batch:
        batch.add_column(sa.Column("config", sa.JSON))


def downgrade() -> None:
    with op.batch_alter_table("call_session") as batch:
        batch.drop_column("config")
