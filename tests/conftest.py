from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import jwt
import pytest
import respx

from ejoivoz import db as db_module
from ejoivoz.config import Settings
from ejoivoz.main import create_app
from ejoivoz.models import VoiceProfile
from ejoivoz.voice.catalog import CATALOG_VOICES

JWT_SECRET = "test-secret-with-enough-length-for-hs256"
EJOI_BE = "http://ejoi-be.test"
USER_ID = "11111111-1111-4111-8111-111111111111"
COMPANION_ID = "22222222-2222-4222-8222-222222222222"


def make_token(user_id: str = USER_ID, *, secret: str = JWT_SECRET, exp_delta: int = 3600) -> str:
    return jwt.encode({"userId": user_id, "exp": int(time.time()) + exp_delta}, secret, "HS256")


def auth(user_id: str = USER_ID) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(user_id)}"}


def companion_payload(**overrides) -> dict:
    data = {
        "id": COMPANION_ID,
        "userId": USER_ID,
        "name": "Luna",
        "description": "Luna es cercana y divertida.",
        "psychologicalRules": "Habla con cariño.",
        "dob": None,
        "jsonRules": {
            "gender": "femenino",
            "tone": "entusiasta",
            "persona": "juguetona",
            "intensity": "intense",
            "dob": "2004-03-10",
        },
    }
    data.update(overrides)
    return data


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        jwt_secret=JWT_SECRET,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        ejoi_be_url=EJOI_BE,
        elevenlabs_api_key="el-test-key",
        enable_voice_dev_tools=True,
        app_env="development",
        public_base_url="http://voz.test",
        internal_api_token="internal-token",
        livekit_url="wss://ejoi.livekit.test",
        livekit_api_key="lk-key",
        livekit_api_secret="lk-secret-that-is-long-enough-for-hs256",
    )


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    engine = db_module.init_engine(settings.database_url)
    async with engine.begin() as conn:
        await conn.run_sync(db_module.Base.metadata.create_all)
    async for session in db_module.get_session():
        now = datetime.now(UTC)
        for voice in CATALOG_VOICES:
            session.add(
                VoiceProfile(
                    id=str(uuid.uuid4()),
                    **voice,
                    source="catalog",
                    active=True,
                    created_at=now,
                    updated_at=now,
                )
            )
        await session.commit()

    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://voz.test") as c:
        yield c
    await db_module.dispose_engine()


@pytest.fixture
def mock_http() -> AsyncIterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture
def backend(mock_http: respx.MockRouter):
    """eJoi-BE devuelve el companion de prueba; se puede reemplazar por test."""
    route = mock_http.get(f"{EJOI_BE}/companion/me").mock(
        return_value=httpx.Response(200, json=companion_payload())
    )
    return route
