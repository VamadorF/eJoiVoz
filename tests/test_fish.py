"""Fish Audio como proveedor de voz (TTS_PROVIDER=fish)."""

import json

import httpx
import pytest

from ejoivoz.voice.catalog import FISH_VOICES
from ejoivoz.voice.fish import fish_prosody

from .conftest import auth, companion_payload

FISH = "https://api.fish.audio"
FISH_IDS = {voice["provider_voice_id"] for voice in FISH_VOICES}
MP3 = b"ID3-fish-mp3"


@pytest.fixture
def fish(settings):
    settings.tts_provider = "fish"
    return settings


def mock_fish(mock_http, response: httpx.Response | None = None):
    return mock_http.post(f"{FISH}/v1/tts").mock(
        return_value=response
        or httpx.Response(200, content=MP3, headers={"content-type": "audio/mpeg"})
    )


def test_prosody_maps_stability_to_temperature():
    calm = fish_prosody({"stability": 0.8, "speed": 0.95})
    lively = fish_prosody({"stability": 0.3, "speed": 1.05})
    assert calm["temperature"] < lively["temperature"]
    assert calm["speed"] == 0.95
    assert 0.4 <= calm["temperature"] <= 0.8
    assert fish_prosody({"stability": 0.0, "speed": 9})["speed"] == 2.0
    assert fish_prosody({})["top_p"] == 0.7


async def test_companion_gets_a_fish_voice(client, backend, fish):
    body = (await client.get("/v1/voice", headers=auth())).json()
    assert body["voice"]["provider"] == "fish"
    # Luna: femenina, ~22 años, juguetona e intensa.
    assert body["voice"]["gender"] == "femenino"
    assert body["voice"]["catalogKey"] == "FISH_CHICA_ALEGRE"


async def test_male_companion_gets_a_male_fish_voice(client, backend, fish):
    backend.mock(
        return_value=httpx.Response(
            200,
            json=companion_payload(
                jsonRules={"gender": "masculino", "tone": "sereno", "dob": "2001-05-01"}
            ),
        )
    )
    voice = (await client.get("/v1/voice", headers=auth())).json()["voice"]
    assert voice["provider"] == "fish"
    assert voice["gender"] == "masculino"


async def test_switching_provider_reassigns_the_voice(client, backend, settings):
    before = (await client.get("/v1/voice", headers=auth())).json()["voice"]
    assert before["provider"] == "elevenlabs"

    settings.tts_provider = "fish"
    after = (await client.get("/v1/voice", headers=auth())).json()["voice"]
    assert after["provider"] == "fish"
    assert after["id"] != before["id"]


async def test_speech_uses_fish_api(client, backend, fish, mock_http):
    tts = mock_fish(mock_http)
    res = await client.post("/v1/voice/speech", headers=auth(), json={"text": "Hola, ¿cómo estás?"})
    assert res.status_code == 200

    request = tts.calls.last.request
    assert request.headers["authorization"] == "Bearer fish-test-key"
    assert request.headers["model"] == "s3-pro"
    sent = json.loads(request.content)
    assert sent["text"] == "Hola, ¿cómo estás?"
    assert sent["reference_id"] in FISH_IDS
    assert sent["format"] == "mp3"
    assert set(sent["prosody"]) == {"speed", "volume"}
    assert 0.4 <= sent["temperature"] <= 0.8


async def test_fish_without_credit_is_502_with_a_clear_message(client, backend, fish, mock_http):
    mock_fish(mock_http, httpx.Response(402, text="insufficient balance"))
    res = await client.post("/v1/voice/speech", headers=auth(), json={"text": "Hola"})
    assert res.status_code == 502
    assert "saldo" in res.json()["detail"]


async def test_fish_without_api_key_is_502(client, backend, fish, mock_http):
    client._transport.app.state.fish._api_key = None
    res = await client.post("/v1/voice/speech", headers=auth(), json={"text": "Hola"})
    assert res.status_code == 502
    assert "FISH_API_KEY" in res.json()["detail"]


async def test_voice_design_is_elevenlabs_only(client, backend, fish):
    res = await client.post("/v1/voice/design", headers=auth())
    assert res.status_code == 409


async def test_backend_voice_key_of_other_provider_falls_back(client, fish):
    payload = {
        "id": companion_payload()["id"],
        "userId": companion_payload()["userId"],
        "name": "Luna",
        "jsonRules": {"gender": "femenino"},
        "voiceKey": "NORAH",
    }
    res = await client.post(
        "/internal/companions/voice",
        json=payload,
        headers={"X-Internal-Token": "internal-token"},
    )
    assert res.status_code == 200
    assert res.json()["provider"] == "fish"
