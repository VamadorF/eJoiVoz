"""Puente de llamadas: navegador ⇄ Fish Converse ⇄ LLM."""

import asyncio

import pytest

from ejoivoz import converse
from ejoivoz.calls import CallConfig, speakable, text_rules_hint
from ejoivoz.converse import FRAME_BYTES, CallBridge, FishSessionError, session_start_frame

from .fakes import FakeClient, FakeFish, FakeLlm, until

CONFIG = CallConfig(
    companion_name="Luna",
    voice_id="e296306da5d449999f6e35c2b9f60aea",
    instructions="Eres Luna.",
    language="es",
    max_seconds=600,
)


async def start(fish: FakeFish, client: FakeClient, llm: FakeLlm, config: CallConfig = CONFIG):
    bridge = CallBridge(config, fish=fish, client=client, llm=llm, call_id="call-1")
    task = asyncio.create_task(bridge.run())
    await until(lambda: {"type": "ready"} in client.events)
    return bridge, task


async def finish(client: FakeClient, task: asyncio.Task) -> str:
    client.say({"type": "hangup"})
    return await asyncio.wait_for(task, 2)


def test_session_start_uses_the_companion_voice():
    frame = session_start_frame(CONFIG)
    assert frame["voice"] == {"reference_id": CONFIG.voice_id}
    assert frame["language"] == "es"
    assert frame["audio"] == {
        "encoding": "pcm_s16le",
        "sample_rate": 24000,
        "noise_cancellation": True,
    }
    assert frame["turns"]["eager"] is True


def test_speakable_and_text_rules():
    assert speakable("¡Hola! **qué** bueno 😊") == "Hola. qué bueno "
    assert text_rules_hint({"avoid": ["colon"], "numbers": "spoken"}) == (
        "No uses dos puntos. Escribe los números con palabras."
    )
    assert text_rules_hint({}) == ""


async def test_greets_first_and_forwards_audio():
    fish, client, llm = FakeFish(), FakeClient(), FakeLlm()
    bridge, task = await start(fish, client, llm)

    await until(lambda: fish.frames("reply.text") and fish.frames("reply.text")[-1].get("last"))
    # Saludo: instrucciones del companion + reglas de texto de Fish + pedido de saludar.
    assert "No uses dos puntos." in llm.calls[0][0]["content"]
    assert "acaba de llamarte" in llm.calls[0][-1]["content"]
    # Lo que va a la voz no lleva exclamaciones.
    assert fish.text_of("r-1") == "Hola, qué bueno escucharte."
    assert b"\x01\x02\x03\x04" in client.audio

    await until(lambda: "listening" in client.states())
    assert client.states()[:2] == ["speaking", "listening"]
    assert bridge.history[-1] == {"role": "assistant", "content": "Hola, qué bueno escucharte."}
    assert await finish(client, task) == "hangup"
    assert fish.closed


async def test_eager_turn_is_answered_and_kept_when_approved():
    # Fish retiene la respuesta anticipada hasta confirmar el turno: se habla a mano.
    fish, client, llm = FakeFish(auto_speak=False), FakeClient(), FakeLlm("Me alegra mucho.")
    bridge, task = await start(fish, client, llm)
    await until(lambda: len(llm.calls) == 1)

    fish.push({"type": "turn.eager", "eager_id": "e1", "turn_id": "t1", "text": "Estoy feliz"})
    await until(lambda: len(llm.calls) == 2)
    assert llm.calls[1][-1] == {"role": "user", "content": "Estoy feliz"}
    await until(lambda: fish.text_of("r-2") == "Me alegra mucho.")
    first = next(f for f in fish.frames("reply.text") if f["reply_id"] == "r-2")
    assert first["for"] == "e1"

    fish.push(
        {
            "type": "turn.committed",
            "turn_id": "t1",
            "text": "Estoy feliz",
            "approved_eager_id": "e1",
        }
    )
    await until(lambda: {"role": "user", "content": "Estoy feliz"} in bridge.history)
    fish.push({"type": "reply.done", "reply_id": "r-2", "heard_text": "Me alegra mucho."})
    await until(lambda: bridge.history[-1]["content"] == "Me alegra mucho.")
    # Aprobada la anticipada, no se pide otra respuesta.
    assert len(llm.calls) == 2
    assert not fish.frames("reply.cancel")
    await finish(client, task)


async def test_eager_turn_is_cancelled_when_the_person_keeps_talking():
    fish, client, llm = FakeFish(auto_speak=False), FakeClient(), FakeLlm()
    _, task = await start(fish, client, llm)
    fish.push({"type": "turn.eager", "eager_id": "e1", "turn_id": "t1", "text": "Oye"})
    await until(lambda: len(llm.calls) == 2)
    fish.push({"type": "turn.resumed", "eager_id": "e1"})
    await until(lambda: fish.frames("reply.cancel"))
    assert fish.frames("reply.cancel")[0]["reply_id"] == "r-2"
    await finish(client, task)


async def test_committed_turn_without_approval_gets_a_fresh_reply():
    fish, client, llm = FakeFish(), FakeClient(), FakeLlm()
    _, task = await start(fish, client, llm)
    await until(lambda: len(llm.calls) == 1)
    fish.push({"type": "turn.eager", "eager_id": "e1", "turn_id": "t1", "text": "Hola"})
    await until(lambda: len(llm.calls) == 2)
    fish.push({"type": "turn.committed", "turn_id": "t1", "text": "Hola, cómo estás"})
    await until(lambda: len(llm.calls) == 3)
    assert llm.calls[2][-1] == {"role": "user", "content": "Hola, cómo estás"}
    assert "for" not in next(f for f in fish.frames("reply.text") if f["reply_id"] == "r-3")
    assert "thinking" in client.states()
    await finish(client, task)


async def test_interruption_flushes_the_browser_and_keeps_only_what_was_heard():
    fish, client, llm = (
        FakeFish(auto_speak=False),
        FakeClient(),
        FakeLlm("Te cuento una historia larga."),
    )
    bridge, task = await start(fish, client, llm)
    await until(lambda: fish.text_of("r-1"))
    fish.push({"type": "reply.started", "reply_id": "r-1"})
    fish.push({"type": "reply.interrupted", "reply_id": "r-1", "by": "caller", "final": False})
    await until(lambda: {"type": "interrupt"} in client.events)
    fish.push(
        {
            "type": "reply.done",
            "reply_id": "r-1",
            "status": "interrupted",
            "heard_text": "Te cuento",
        }
    )
    await until(lambda: bridge.history[-1] == {"role": "assistant", "content": "Te cuento"})
    await finish(client, task)


async def test_microphone_audio_reaches_fish_in_20ms_frames():
    fish, client, llm = FakeFish(), FakeClient(), FakeLlm()
    _, task = await start(fish, client, llm)
    voice = bytes(range(256)) * 8  # 2048 bytes: dos frames de 960 y un resto
    client.say(voice)
    await until(lambda: any(f["data"] == voice[:FRAME_BYTES] for f in fish.frames("audio")))
    await until(
        lambda: any(f["data"] == voice[FRAME_BYTES : 2 * FRAME_BYTES] for f in fish.frames("audio"))
    )
    # Sin micrófono se manda silencio: es el reloj de la sesión.
    assert any(f["data"] == bytes(FRAME_BYTES) for f in fish.frames("audio"))
    await finish(client, task)


async def test_time_limit_says_goodbye_and_ends(monkeypatch):
    monkeypatch.setattr(converse, "MIN_CALL_SECONDS", 0)
    config = CallConfig(**{**CONFIG.to_dict(), "max_seconds": 0})
    fish, client, llm = FakeFish(), FakeClient(), FakeLlm("Chao, te quiero.")
    bridge, task = await start(fish, client, llm, config)
    assert await asyncio.wait_for(task, 3) == "time_limit"
    assert "terminó el tiempo" in llm.calls[-1][-1]["content"]
    assert {"type": "time_limit"} in client.events


async def test_browser_leaving_ends_the_call():
    fish, client, llm = FakeFish(), FakeClient(), FakeLlm()
    _, task = await start(fish, client, llm)
    client.say(None)
    assert await asyncio.wait_for(task, 2) == "client_gone"


async def test_fish_closing_is_an_error():
    fish, client, llm = FakeFish(), FakeClient(), FakeLlm()
    _, task = await start(fish, client, llm)
    fish.end()
    with pytest.raises(FishSessionError):
        await asyncio.wait_for(task, 2)


async def test_fatal_fish_error_ends_the_call():
    fish, client, llm = FakeFish(), FakeClient(), FakeLlm()
    _, task = await start(fish, client, llm)
    fish.push({"type": "error", "code": "engine_lost", "message": "boom", "recoverable": False})
    with pytest.raises(FishSessionError):
        await asyncio.wait_for(task, 2)
