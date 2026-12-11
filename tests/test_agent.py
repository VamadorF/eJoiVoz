from livekit.plugins import elevenlabs, openai

from agent.worker import AgentSettings, build_session_kwargs, greeting_instructions
from ejoivoz.calls import CallMetadata

META = CallMetadata(
    call_id="call-1",
    companion_id="comp-1",
    companion_name="Luna",
    voice_id="br0MPoLVxuslVxf61qHn",
    voice_settings={"stability": 0.42, "similarity_boost": 0.8, "style": 0.61, "speed": 1.03},
    instructions="Eres Luna.",
    max_seconds=600,
)


def test_session_uses_companion_voice_and_turn_handling():
    cfg = AgentSettings(openai_api_key="sk-test", elevenlabs_api_key="el-test")
    vad = object()
    kwargs = build_session_kwargs(META, cfg, vad)

    tts = kwargs["tts"]
    assert isinstance(tts, elevenlabs.TTS)
    assert tts._opts.voice_id == "br0MPoLVxuslVxf61qHn"
    assert tts._opts.voice_settings.stability == 0.42
    assert tts._opts.voice_settings.speed == 1.03
    assert isinstance(kwargs["stt"], openai.STT)
    assert isinstance(kwargs["llm"], openai.LLM)
    assert kwargs["vad"] is vad
    assert kwargs["turn_handling"]["interruption"]["mode"] == "adaptive"
    assert kwargs["turn_handling"]["turn_detection"] is not None


def test_greeting_mentions_companion():
    assert "Luna" in greeting_instructions(META)
