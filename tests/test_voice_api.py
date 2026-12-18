import base64
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from .conftest import COMPANION_ID, EJOI_BE, USER_ID, auth, companion_payload, make_token

EL = "https://api.elevenlabs.io"
MP3 = b"ID3-fake-mp3"


def mock_tts(mock_http):
    return mock_http.post(url__regex=rf"{EL}/v1/text-to-speech/.+").mock(
        return_value=httpx.Response(200, content=MP3, headers={"content-type": "audio/mpeg"})
    )


async def test_requires_valid_token(client, backend):
    assert (await client.get("/v1/voice")).status_code == 401
    bad = {
        "Authorization": f"Bearer {make_token(secret='otro-secreto-de-prueba-bien-largo-hs256')}"
    }
    assert (await client.get("/v1/voice", headers=bad)).status_code == 401
    expired = {"Authorization": f"Bearer {make_token(exp_delta=-10)}"}
    assert (await client.get("/v1/voice", headers=expired)).status_code == 401
    assert backend.call_count == 0


async def test_get_voice_assigns_best_match_once(client, backend):
    res = await client.get("/v1/voice", headers=auth())
    assert res.status_code == 200
    body = res.json()
    assert body["voice"]["catalogKey"] == "LIZY"
    assert body["traits"]["gender"] == "femenino"
    assert body["devToolsEnabled"] is True
    assert set(body["settings"]) >= {"stability", "style", "speed"}
    # El token del usuario se reenvía a eJoi-BE.
    assert backend.calls.last.request.headers["authorization"].startswith("Bearer ")

    again = await client.get("/v1/voice", headers=auth())
    assert again.json()["voice"]["id"] == body["voice"]["id"]
    assert again.json()["settings"] == body["settings"]


async def test_gender_change_reassigns_only_if_incompatible(client, backend):
    first = (await client.get("/v1/voice", headers=auth())).json()["voice"]
    backend.mock(
        return_value=httpx.Response(
            200, json=companion_payload(jsonRules={"gender": "masculino", "dob": "1990-01-01"})
        )
    )
    second = (await client.get("/v1/voice", headers=auth())).json()["voice"]
    assert first["gender"] == "femenino"
    assert second["gender"] == "masculino"


async def test_backend_errors_are_forwarded(client, backend):
    backend.mock(return_value=httpx.Response(401))
    assert (await client.get("/v1/voice", headers=auth())).status_code == 401
    backend.mock(return_value=httpx.Response(200, json=None))
    assert (await client.get("/v1/voice", headers=auth())).status_code == 404
    backend.mock(return_value=httpx.Response(500))
    assert (await client.get("/v1/voice", headers=auth())).status_code == 502


async def test_companion_of_another_user_is_rejected(client, backend):
    backend.mock(return_value=httpx.Response(200, json=companion_payload(userId="otro-usuario")))
    assert (await client.get("/v1/voice", headers=auth())).status_code == 403


async def test_speech_returns_signed_audio_url(client, backend, mock_http):
    tts = mock_tts(mock_http)
    res = await client.post("/v1/voice/speech", headers=auth(), json={"text": "Hola, ¿cómo estás?"})
    assert res.status_code == 200
    sent = json.loads(tts.calls.last.request.content)
    assert sent["text"] == "Hola, ¿cómo estás?"
    assert set(sent["voice_settings"]) >= {"stability", "style", "speed"}
    assert "br0MPoLVxuslVxf61qHn" in str(tts.calls.last.request.url)  # LIZY
    assert tts.calls.last.request.headers["xi-api-key"] == "el-test-key"

    url = urlparse(res.json()["audioUrl"])
    audio = await client.get(url.path, params={k: v[0] for k, v in parse_qs(url.query).items()})
    assert audio.status_code == 200
    assert audio.headers["content-type"] == "audio/mpeg"
    assert audio.content == MP3

    tampered = await client.get(url.path, params={"exp": "9999999999", "sig": "0" * 64})
    assert tampered.status_code == 404


async def test_speech_maps_elevenlabs_failure_to_502(client, backend, mock_http):
    mock_http.post(url__regex=rf"{EL}/v1/text-to-speech/.+").mock(
        return_value=httpx.Response(429, text="quota")
    )
    res = await client.post("/v1/voice/speech", headers=auth(), json={"text": "Hola"})
    assert res.status_code == 502


@pytest.mark.parametrize("path", ["sample", "reassign", "design", "promote"])
async def test_dev_tools_are_404_when_disabled(client, backend, settings, path):
    settings.enable_voice_dev_tools = False
    res = await client.post(f"/v1/voice/{path}", headers=auth(), json={})
    assert res.status_code == 404


async def test_dev_tools_are_404_in_production(client, backend, settings):
    settings.app_env = "production"
    assert (await client.post("/v1/voice/sample", headers=auth())).status_code == 404
    assert (await client.get("/v1/voice", headers=auth())).json()["devToolsEnabled"] is False


async def test_reassign_picks_a_different_voice_and_returns_sample(client, backend, mock_http):
    mock_tts(mock_http)
    first = (await client.get("/v1/voice", headers=auth())).json()["voice"]
    res = await client.post("/v1/voice/reassign", headers=auth())
    assert res.status_code == 200
    body = res.json()
    assert body["voice"]["id"] != first["id"]
    assert body["voice"]["gender"] == "femenino"
    assert body["sampleUrl"].startswith("http://voz.test/v1/audio/")


async def test_design_then_promote_adds_voice_to_bank(client, backend, mock_http):
    design = mock_http.post(f"{EL}/v1/text-to-voice/design").mock(
        return_value=httpx.Response(
            200,
            json={
                "text": "muestra",
                "previews": [
                    {
                        "audio_base_64": base64.b64encode(b"preview-1").decode(),
                        "generated_voice_id": "genVoice0001",
                        "media_type": "audio/mpeg",
                        "duration_secs": 6.2,
                        "language": "es",
                    },
                    {
                        "audio_base_64": base64.b64encode(b"preview-2").decode(),
                        "generated_voice_id": "genVoice0002",
                        "media_type": "audio/mpeg",
                        "duration_secs": 5.8,
                        "language": "es",
                    },
                ],
            },
        )
    )
    create = mock_http.post(f"{EL}/v1/text-to-voice").mock(
        return_value=httpx.Response(200, json={"voice_id": "newElevenVoice"})
    )

    res = await client.post("/v1/voice/design", headers=auth())
    assert res.status_code == 200
    body = res.json()
    sent = json.loads(design.calls.last.request.content)
    assert "female voice" in sent["voice_description"]
    assert 100 <= len(sent["text"]) <= 1000
    assert [p["generatedVoiceId"] for p in body["previews"]] == ["genVoice0001", "genVoice0002"]

    url = urlparse(body["previews"][0]["sampleUrl"])
    audio = await client.get(url.path, params={k: v[0] for k, v in parse_qs(url.query).items()})
    assert audio.content == b"preview-1"

    promoted = await client.post(
        "/v1/voice/promote",
        headers=auth(),
        json={"generatedVoiceId": "genVoice0002", "description": body["description"]},
    )
    assert promoted.status_code == 200
    voice = promoted.json()["voice"]
    assert voice["source"] == "designed"
    assert voice["gender"] == "femenino"
    assert json.loads(create.calls.last.request.content)["generated_voice_id"] == "genVoice0002"

    current = (await client.get("/v1/voice", headers=auth())).json()["voice"]
    assert current["id"] == voice["id"]


async def test_promote_rejects_previews_not_generated_for_this_companion(
    client, backend, mock_http
):
    create = mock_http.post(f"{EL}/v1/text-to-voice")
    res = await client.post(
        "/v1/voice/promote",
        headers=auth(),
        json={"generatedVoiceId": "someoneElses01", "description": "x" * 40},
    )
    assert res.status_code == 404
    assert create.call_count == 0


async def test_internal_assign_requires_token_and_honors_voice_key(client):
    payload = {
        "id": COMPANION_ID,
        "userId": USER_ID,
        "name": "Luna",
        "jsonRules": {"gender": "femenino", "tone": "afectuoso"},
    }
    assert (await client.post("/internal/companions/voice", json=payload)).status_code == 404
    wrong = {"X-Internal-Token": "nope"}
    assert (
        await client.post("/internal/companions/voice", json=payload, headers=wrong)
    ).status_code == 404

    headers = {"X-Internal-Token": "internal-token"}
    res = await client.post("/internal/companions/voice", json=payload, headers=headers)
    assert res.status_code == 200
    assert res.json()["gender"] == "femenino"

    chosen = await client.post(
        "/internal/companions/voice", json={**payload, "voiceKey": "cristina"}, headers=headers
    )
    assert chosen.json()["catalogKey"] == "CRISTINA"

    invalid = await client.post(
        "/internal/companions/voice", json={**payload, "voiceKey": "NOPE"}, headers=headers
    )
    assert invalid.status_code == 400


async def test_health(client):
    res = await client.get("/health")
    assert res.json() == {
        "ok": True,
        "service": "ejoivoz",
        "ttsProvider": "elevenlabs",
        "fish": True,
        "elevenlabs": True,
        "calls": True,
        "devTools": True,
    }


assert EJOI_BE  # usado por los fixtures


async def test_cors_allows_web_client_headers(settings):
    import httpx as _httpx

    from ejoivoz.main import create_app

    settings.cors_origins = ["https://www.ejoi.cl"]
    app = create_app(settings)
    async with _httpx.AsyncClient(
        transport=_httpx.ASGITransport(app=app), base_url="http://voz.test"
    ) as c:
        res = await c.options(
            "/v1/calls",
            headers={
                "Origin": "https://www.ejoi.cl",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": (
                    "authorization,content-type,x-client,x-requested-with"
                ),
            },
        )
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == "https://www.ejoi.cl"
    assert res.headers["access-control-allow-credentials"] == "true"


async def test_without_jwt_secret_ejoi_be_validates_the_token(client, backend, settings):
    settings.jwt_secret = None
    token = make_token(secret="firmado-por-eJoi-BE-con-otro-secreto-largo")
    res = await client.get("/v1/voice", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    # Una sola consulta a eJoi-BE: valida el token y trae el companion.
    assert backend.call_count == 1

    backend.mock(return_value=httpx.Response(401))
    res = await client.get("/v1/voice", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 401
