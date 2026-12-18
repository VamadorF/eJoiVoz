import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ejoivoz import db as db_module
from ejoivoz.calls import (
    CallConfig,
    build_call_instructions,
    sign_call_ticket,
    verify_call_ticket,
)
from ejoivoz.ejoi_backend import Companion
from ejoivoz.main import create_app
from ejoivoz.models import CallSession, VoiceProfile
from ejoivoz.voice.catalog import CATALOG_VOICES, FISH_VOICES

from .conftest import USER_ID, auth, companion_payload
from .fakes import FakeFish, FakeLlm

FISH_IDS = {voice["provider_voice_id"] for voice in FISH_VOICES}


@pytest.fixture
def fish(settings):
    settings.tts_provider = "fish"
    return settings


async def test_start_call_returns_a_stream_with_a_ticket(client, backend, fish):
    res = await client.post("/v1/calls", headers=auth())
    assert res.status_code == 201
    body = res.json()
    assert body["maxSeconds"] == 600
    assert body["voice"]["provider"] == "fish"

    url = urlparse(body["streamPath"])
    assert url.path == f"/v1/calls/{body['callId']}/stream"
    ticket = parse_qs(url.query)["ticket"][0]
    assert verify_call_ticket(body["callId"], ticket, fish.signing_secret)
    assert not verify_call_ticket("otra-llamada", ticket, fish.signing_secret)


async def test_calls_need_a_fish_voice(client, backend, settings):
    # tts_provider=elevenlabs (fixture por defecto): Converse no puede hablar con esa voz.
    res = await client.post("/v1/calls", headers=auth())
    assert res.status_code == 503
    assert "Fish" in res.json()["detail"]


async def test_calls_without_keys_are_503(client, backend, fish):
    fish.openai_api_key = None
    assert (await client.post("/v1/calls", headers=auth())).status_code == 503
    fish.openai_api_key = "sk-test"
    fish.fish_api_key = None
    assert (await client.post("/v1/calls", headers=auth())).status_code == 503


async def test_end_call_is_idempotent_and_owner_only(client, backend, fish):
    call_id = (await client.post("/v1/calls", headers=auth())).json()["callId"]
    other = auth("33333333-3333-4333-8333-333333333333")
    assert (await client.post(f"/v1/calls/{call_id}/end", headers=other)).status_code == 404
    assert (await client.post(f"/v1/calls/{call_id}/end", headers=auth())).status_code == 204
    assert (await client.post(f"/v1/calls/{call_id}/end", headers=auth())).status_code == 204


async def test_new_call_replaces_previous_open_call(client, backend, fish):
    first = (await client.post("/v1/calls", headers=auth())).json()
    second = (await client.post("/v1/calls", headers=auth())).json()
    assert first["callId"] != second["callId"]


def test_ticket_expires():
    ticket = sign_call_ticket("c-1", "secreto", now=1000)
    assert verify_call_ticket("c-1", ticket, "secreto", now=1100)
    assert not verify_call_ticket("c-1", ticket, "secreto", now=1000 + 121)
    assert not verify_call_ticket("c-1", ticket, "otro-secreto", now=1100)
    assert not verify_call_ticket("c-1", "basura", "secreto", now=1100)


def test_instructions_include_personality_and_voice_rules():
    companion = Companion.from_api(companion_payload())
    text = build_call_instructions(companion)
    assert text.startswith("Eres Luna")
    assert "Luna es cercana y divertida." in text
    assert "Nada de listas, emojis" in text


def test_config_roundtrip():
    config = CallConfig("Luna", "voz", "Eres Luna.", "es", 600)
    assert CallConfig.from_dict({**config.to_dict(), "extra": 1}) == config


# ---------- WebSocket de la llamada (TestClient: corre la app en su propio loop) ----------


async def _seed(database_url: str) -> None:
    engine = db_module.init_engine(database_url)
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
    await db_module.dispose_engine()


@pytest.fixture
def live(fish, backend):
    asyncio.run(_seed(fish.database_url))
    app = create_app(fish)
    fakes: dict = {"llm": FakeLlm("Hola, qué gusto oírte!")}

    async def fish_connect():
        fakes["fish"] = FakeFish()
        return fakes["fish"]

    app.state.fish_connect = fish_connect
    app.state.call_llm = fakes["llm"]
    with TestClient(app, base_url="http://voz.test") as test_client:
        yield test_client, fakes


def _create_call(test_client: TestClient) -> dict:
    res = test_client.post("/v1/calls", headers=auth())
    assert res.status_code == 201, res.text
    return res.json()


def _call_row(test_client: TestClient, call_id: str, *, ended: bool = True) -> CallSession:
    """La llamada en la base; si `ended`, espera a que el servidor termine de cerrarla."""

    async def load():
        for _ in range(100):
            async with db_module.session_scope() as db:
                row = await db.get(CallSession, call_id)
            if not ended or row.status == "ended":
                return row
            await asyncio.sleep(0.02)
        return row

    return test_client.portal.call(load)


def test_stream_greets_sends_voice_and_hangs_up(live):
    test_client, fakes = live
    call = _create_call(test_client)

    with test_client.websocket_connect(call["streamPath"]) as ws:
        assert ws.receive_json() == {"type": "ready"}
        assert ws.receive_bytes() == b"\x01\x02\x03\x04"
        ws.send_bytes(bytes(1920))  # 40 ms de micrófono
        assert ws.receive_json() == {"type": "state", "state": "speaking"}
        assert ws.receive_json() == {"type": "state", "state": "listening"}
        ws.send_json({"type": "hangup"})

    fish = fakes["fish"]
    assert fish.frames("session.start")[0]["voice"]["reference_id"] in FISH_IDS
    assert fish.text_of("r-1") == "Hola, qué gusto oírte."
    assert fish.closed
    assert "Eres Luna" in fakes["llm"].calls[0][0]["content"]

    row = _call_row(test_client, call["callId"])
    assert row.status == "ended"
    assert row.end_reason == "hangup"
    assert row.user_id == USER_ID


def test_stream_ticket_is_single_use(live):
    test_client, _ = live
    call = _create_call(test_client)
    with test_client.websocket_connect(call["streamPath"]) as ws:
        ws.receive_json()
        ws.send_json({"type": "hangup"})

    with pytest.raises(WebSocketDisconnect) as closed:
        with test_client.websocket_connect(call["streamPath"]) as ws:
            ws.receive_json()
    assert closed.value.code == 4401


def test_stream_rejects_a_bad_ticket(live):
    test_client, _ = live
    call = _create_call(test_client)
    path = call["streamPath"].split("?")[0] + "?ticket=123.abc"
    with pytest.raises(WebSocketDisconnect) as closed:
        with test_client.websocket_connect(path) as ws:
            ws.receive_json()
    assert closed.value.code == 4401


def test_stream_rejects_a_stale_call(live):
    test_client, _ = live
    call = _create_call(test_client)

    async def age():
        async with db_module.session_scope() as db:
            row = await db.get(CallSession, call["callId"])
            row.created_at = datetime.now(UTC) - timedelta(minutes=10)
            await db.commit()

    test_client.portal.call(age)
    with pytest.raises(WebSocketDisconnect) as closed:
        with test_client.websocket_connect(call["streamPath"]) as ws:
            ws.receive_json()
    assert closed.value.code == 4401


def test_stream_closes_when_fish_is_unavailable(live):
    test_client, _ = live

    async def broken():
        raise OSError("sin red")

    test_client.app.state.fish_connect = broken
    call = _create_call(test_client)
    with pytest.raises(WebSocketDisconnect) as closed:
        with test_client.websocket_connect(call["streamPath"]) as ws:
            ws.receive_json()
    assert closed.value.code == 4503
    assert _call_row(test_client, call["callId"]).end_reason == "fish_unavailable"
