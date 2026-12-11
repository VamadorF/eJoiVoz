import json

import jwt

from ejoivoz.calls import CallMetadata, build_call_instructions
from ejoivoz.ejoi_backend import Companion

from .conftest import USER_ID, auth, companion_payload


async def test_start_call_returns_livekit_token_with_agent_dispatch(client, backend, settings):
    res = await client.post("/v1/calls", headers=auth())
    assert res.status_code == 201
    body = res.json()
    assert body["livekitUrl"] == "wss://ejoi.livekit.test"
    assert body["maxSeconds"] == 600
    assert body["voice"]["catalogKey"] == "LIZY"

    claims = jwt.decode(body["token"], settings.livekit_api_secret, algorithms=["HS256"])
    assert claims["sub"] == f"user-{USER_ID}"
    assert claims["video"]["room"] == body["roomName"]
    assert claims["video"]["roomJoin"] is True

    agents = claims["roomConfig"]["agents"]
    assert agents[0]["agentName"] == "ejoi-voice"
    metadata = CallMetadata.from_json(agents[0]["metadata"])
    assert metadata.call_id == body["callId"]
    assert metadata.voice_id == "br0MPoLVxuslVxf61qHn"
    assert "Luna" in metadata.instructions
    assert "Habla con cariño." in metadata.instructions
    assert metadata.max_seconds == 600


async def test_start_call_without_livekit_is_503(client, backend, settings):
    settings.livekit_api_key = None
    assert (await client.post("/v1/calls", headers=auth())).status_code == 503


async def test_end_call_is_idempotent_and_owner_only(client, backend):
    call_id = (await client.post("/v1/calls", headers=auth())).json()["callId"]
    other = auth("33333333-3333-4333-8333-333333333333")
    assert (await client.post(f"/v1/calls/{call_id}/end", headers=other)).status_code == 404
    assert (await client.post(f"/v1/calls/{call_id}/end", headers=auth())).status_code == 204
    assert (await client.post(f"/v1/calls/{call_id}/end", headers=auth())).status_code == 204


async def test_new_call_replaces_previous_open_call(client, backend):
    first = (await client.post("/v1/calls", headers=auth())).json()
    second = (await client.post("/v1/calls", headers=auth())).json()
    assert first["roomName"] != second["roomName"]


def test_instructions_include_personality_and_voice_rules():
    companion = Companion.from_api(companion_payload())
    text = build_call_instructions(companion)
    assert text.startswith("Eres Luna")
    assert "Luna es cercana y divertida." in text
    assert "Nada de listas, emojis" in text


def test_metadata_roundtrip():
    meta = CallMetadata("c", "comp", "Luna", "voice", {"stability": 0.5}, "hola", 600)
    assert CallMetadata.from_json(meta.to_json()) == meta
    assert json.loads(meta.to_json())["voice_id"] == "voice"
