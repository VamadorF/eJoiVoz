"""Puente de una llamada: navegador ⇄ eJoiVoz ⇄ Fish Audio Converse (+ LLM).

- Del navegador llega el micrófono como PCM 16 bits mono a 24 kHz (frames binarios) y
  mensajes JSON de control (`{"type": "hangup"}`).
- A Fish se le manda ese audio cada 20 ms (con silencio si no llegó nada: es el reloj
  de la sesión). Fish detecta turnos e interrupciones, transcribe y habla con la voz.
- Cuando Fish anticipa (`turn.eager`) o confirma (`turn.committed`) un turno, el LLM
  escribe la respuesta del companion y se le pasa a Fish en streaming (`reply.text`).
- El audio de Fish (PCM 24 kHz) va directo al navegador, junto con el estado del
  companion (`listening` / `thinking` / `speaking`) e `interrupt` para cortar lo que
  quede en su buffer cuando la persona lo interrumpe.

Protocolo de Fish: https://docs.fish.audio/api-reference/endpoint/websocket/duplex-api-converse
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .calls import (
    GOODBYE_INSTRUCTIONS,
    CallConfig,
    greeting_instructions,
    speakable,
    text_rules_hint,
)

logger = logging.getLogger(__name__)

FISH_DUPLEX_URL = "wss://api.fish.audio/v1/duplex/converse"
SAMPLE_RATE = 24000
FRAME_MS = 20
FRAME_BYTES = SAMPLE_RATE * 2 * FRAME_MS // 1000
# Audio viejo del micrófono es peor que audio perdido: se guardan como mucho 300 ms.
MAX_INPUT_BYTES = SAMPLE_RATE * 2 * 300 // 1000
# Buffer de reproducción del navegador; Fish lo usa para saber qué se alcanzó a oír.
PLAYBACK_DELAY_MS = 250
GOODBYE_GRACE_SECONDS = 8.0
MIN_CALL_SECONDS = 30
_WORD_BOUNDARY = re.compile(r"[\s,.;:?¿]")

LlmStream = Callable[[list[dict[str, str]]], AsyncIterator[str]]


class FishLink(Protocol):
    async def send(self, frame: dict[str, Any]) -> None: ...

    def events(self) -> AsyncIterator[dict[str, Any]]: ...

    async def close(self) -> None: ...


class ClientLink(Protocol):
    async def send_audio(self, data: bytes) -> None: ...

    async def send_event(self, event: dict[str, Any]) -> None: ...

    async def receive(self) -> bytes | dict[str, Any] | None:
        """Audio, un mensaje de control o None si el navegador se fue."""
        ...


class FishSessionError(Exception):
    """Fish cerró o rechazó la sesión."""


@dataclass
class _Reply:
    id: str
    for_id: str | None = None
    turn_id: str | None = None
    task: asyncio.Task[None] | None = None
    sent_any: bool = False


@dataclass
class _State:
    history: list[dict[str, str]]
    replies: dict[str, _Reply] = field(default_factory=dict)
    eager: dict[str, str] = field(default_factory=dict)  # eager_id -> reply_id
    speaking: set[str] = field(default_factory=set)
    goodbye_id: str | None = None


def session_start_frame(config: CallConfig) -> dict[str, Any]:
    return {
        "type": "session.start",
        "voice": {"reference_id": config.voice_id},
        "language": config.language,
        "audio": {
            "encoding": "pcm_s16le",
            "sample_rate": SAMPLE_RATE,
            "noise_cancellation": True,
        },
        "turns": {"eager": True, "speech_started": True},
        "playback": {"delay_ms": PLAYBACK_DELAY_MS},
    }


class CallBridge:
    def __init__(
        self,
        config: CallConfig,
        *,
        fish: FishLink,
        client: ClientLink,
        llm: LlmStream,
        call_id: str = "",
    ) -> None:
        self._config = config
        self._fish = fish
        self._client = client
        self._llm = llm
        self._call_id = call_id
        self._state = _State(history=[{"role": "system", "content": config.instructions}])
        self._input = bytearray()
        self._ids = itertools.count(1)
        self._started = asyncio.Event()
        self._goodbye_done = asyncio.Event()

    @property
    def history(self) -> list[dict[str, str]]:
        return self._state.history

    async def run(self) -> str:
        """Atiende la llamada hasta que termina; devuelve el motivo."""
        await self._fish.send(session_start_frame(self._config))
        tasks = {
            asyncio.create_task(self._client_loop(), name="client"): "client",
            asyncio.create_task(self._fish_loop(), name="fish"): "fish",
            asyncio.create_task(self._pump(), name="pump"): "pump",
            asyncio.create_task(self._time_limit(), name="limit"): "limit",
        }
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            task = done.pop()
            return task.result()
        finally:
            for task in tasks:
                task.cancel()
            for reply in list(self._state.replies.values()):
                if reply.task:
                    reply.task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            with contextlib.suppress(Exception):
                await self._fish.close()

    # ---------- navegador ----------

    async def _client_loop(self) -> str:
        while True:
            message = await self._client.receive()
            if message is None:
                return "client_gone"
            if isinstance(message, bytes):
                self._input.extend(message)
                overflow = len(self._input) - MAX_INPUT_BYTES
                if overflow > 0:
                    del self._input[:overflow]
            elif message.get("type") == "hangup":
                return "hangup"

    async def _pump(self) -> str:
        """Un frame de 20 ms a Fish por tick; silencio si el micrófono no mandó nada."""
        await self._started.wait()
        loop = asyncio.get_running_loop()
        next_at = loop.time()
        silence = bytes(FRAME_BYTES)
        while True:
            if len(self._input) >= FRAME_BYTES:
                frame = bytes(self._input[:FRAME_BYTES])
                del self._input[:FRAME_BYTES]
            else:
                frame = silence
            await self._fish.send({"type": "audio", "data": frame})
            next_at += FRAME_MS / 1000
            delay = next_at - loop.time()
            if delay < -0.1:  # el loop se trabó: no se mandan frames atrasados
                next_at = loop.time()
                delay = 0
            await asyncio.sleep(max(delay, 0))

    # ---------- Fish ----------

    async def _fish_loop(self) -> str:
        async for event in self._fish.events():
            kind = event.get("type")
            if kind == "audio":
                await self._client.send_audio(event["data"])
                continue
            await self._on_fish_event(kind, event)
        raise FishSessionError("Fish cerró la sesión.")

    async def _on_fish_event(self, kind: str | None, event: dict[str, Any]) -> None:
        state = self._state
        if kind == "session.started":
            hint = text_rules_hint(event.get("text_rules") or {})
            if hint:
                state.history[0]["content"] += f"\n- {hint}"
            self._started.set()
            await self._client.send_event({"type": "ready"})
            greeting = {
                "role": "system",
                "content": greeting_instructions(self._config.companion_name),
            }
            self._start_reply([*state.history, greeting])
        elif kind == "turn.speech_started":
            await self._send_state("listening")
        elif kind == "turn.eager":
            text = (event.get("text") or "").strip()
            if text:
                reply = self._start_reply(
                    [*state.history, {"role": "user", "content": text}],
                    for_id=str(event.get("eager_id")),
                    turn_id=str(event.get("turn_id")),
                )
                state.eager[str(event.get("eager_id"))] = reply.id
        elif kind == "turn.resumed":
            reply_id = state.eager.pop(str(event.get("eager_id")), None)
            if reply_id:
                await self._cancel_reply(reply_id)
        elif kind == "turn.committed":
            await self._on_turn_committed(event)
        elif kind == "turn.dropped":
            turn_id = str(event.get("turn_id"))
            for eager_id, reply_id in list(state.eager.items()):
                reply = state.replies.get(reply_id)
                if reply and reply.turn_id == turn_id:
                    state.eager.pop(eager_id, None)
                    await self._cancel_reply(reply_id)
        elif kind == "reply.started":
            state.speaking.add(str(event.get("reply_id")))
            await self._send_state("speaking")
        elif kind == "reply.interrupted":
            if event.get("by") == "caller" and not event.get("final"):
                await self._client.send_event({"type": "interrupt"})
        elif kind == "reply.done":
            await self._on_reply_done(event)
        elif kind == "error":
            logger.warning(
                "fish_error call_id=%s code=%s message=%s recoverable=%s",
                self._call_id,
                event.get("code"),
                event.get("message"),
                event.get("recoverable"),
            )
            if not event.get("recoverable"):
                raise FishSessionError(str(event.get("message") or event.get("code")))

    async def _on_turn_committed(self, event: dict[str, Any]) -> None:
        state = self._state
        text = (event.get("text") or "").strip()
        approved = event.get("approved_eager_id")
        keep = state.eager.pop(str(approved), None) if approved else None
        # Las respuestas anticipadas que Fish no aprobó ya no sirven.
        for reply_id in list(state.eager.values()):
            await self._cancel_reply(reply_id)
        state.eager.clear()
        if event.get("kind") == "aside" or not text:
            if keep:
                await self._cancel_reply(keep)
            return

        state.history.append({"role": "user", "content": text})
        await self._send_state("thinking")
        if keep is None:
            self._start_reply(list(state.history))

    async def _on_reply_done(self, event: dict[str, Any]) -> None:
        state = self._state
        reply_id = str(event.get("reply_id"))
        reply = state.replies.pop(reply_id, None)
        state.speaking.discard(reply_id)
        heard = (event.get("heard_text") or "").strip()
        # A la memoria de la conversación va solo lo que la persona alcanzó a oír.
        if reply is not None and heard:
            state.history.append({"role": "assistant", "content": heard})
        if reply_id == state.goodbye_id:
            self._goodbye_done.set()
        if not state.speaking:
            await self._send_state("listening")

    # ---------- respuestas ----------

    def _start_reply(
        self,
        messages: list[dict[str, str]],
        *,
        for_id: str | None = None,
        turn_id: str | None = None,
    ) -> _Reply:
        reply = _Reply(id=f"r-{next(self._ids)}", for_id=for_id, turn_id=turn_id)
        reply.task = asyncio.create_task(self._stream_reply(reply, messages))
        self._state.replies[reply.id] = reply
        return reply

    async def _stream_reply(self, reply: _Reply, messages: list[dict[str, str]]) -> None:
        """Pasa la respuesta del LLM a Fish a medida que se escribe, cortada en palabras."""
        pending = ""
        try:
            async for chunk in self._llm(messages):
                pending += chunk
                cut = _last_boundary(pending)
                if cut > 0:
                    await self._send_text(reply, pending[:cut])
                    pending = pending[cut:]
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - un LLM caído no debe tumbar la llamada
            logger.exception("call_llm_failed call_id=%s reply_id=%s", self._call_id, reply.id)
        await self._send_text(reply, pending, last=True)

    async def _send_text(self, reply: _Reply, text: str, *, last: bool = False) -> None:
        frame: dict[str, Any] = {
            "type": "reply.text",
            "reply_id": reply.id,
            "text": speakable(text),
        }
        if not reply.sent_any and reply.for_id:
            frame["for"] = reply.for_id
        if last:
            frame["last"] = True
        if not frame["text"] and not last:
            return
        reply.sent_any = True
        await self._fish.send(frame)

    async def _cancel_reply(self, reply_id: str) -> None:
        reply = self._state.replies.pop(reply_id, None)
        if reply is None:
            return
        if reply.task:
            reply.task.cancel()
        await self._fish.send({"type": "reply.cancel", "reply_id": reply_id})

    async def _send_state(self, state: str) -> None:
        await self._client.send_event({"type": "state", "state": state})

    # ---------- duración ----------

    async def _time_limit(self) -> str:
        await asyncio.sleep(max(MIN_CALL_SECONDS, self._config.max_seconds))
        logger.info("call_time_limit call_id=%s", self._call_id)
        for reply_id in list(self._state.replies):
            await self._cancel_reply(reply_id)
        goodbye = {"role": "system", "content": GOODBYE_INSTRUCTIONS}
        self._state.goodbye_id = self._start_reply([*self._state.history, goodbye]).id
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._goodbye_done.wait(), GOODBYE_GRACE_SECONDS)
        await self._client.send_event({"type": "time_limit"})
        return "time_limit"


def _last_boundary(text: str) -> int:
    """Posición después del último separador de palabras (0 si no hay)."""
    last = 0
    for match in _WORD_BOUNDARY.finditer(text):
        last = match.end()
    return last


# ---------- implementaciones reales ----------


class WebsocketFishLink:
    """Conexión a Fish Converse con `websockets` (frames MessagePack)."""

    def __init__(self, ws: Any) -> None:
        self._ws = ws
        self._lock = asyncio.Lock()

    @classmethod
    async def connect(
        cls, api_key: str, *, url: str = FISH_DUPLEX_URL, open_timeout: float = 10.0
    ) -> WebsocketFishLink:
        import websockets

        ws = await websockets.connect(
            url,
            additional_headers={"Authorization": f"Bearer {api_key}"},
            max_size=None,
            open_timeout=open_timeout,
        )
        return cls(ws)

    async def send(self, frame: dict[str, Any]) -> None:
        import msgpack

        data = msgpack.packb(frame, use_bin_type=True)
        async with self._lock:
            await self._ws.send(data)

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        import msgpack
        from websockets.exceptions import ConnectionClosed

        try:
            async for raw in self._ws:
                if isinstance(raw, bytes):
                    yield msgpack.unpackb(raw, raw=False)
        except ConnectionClosed as exc:
            raise FishSessionError(
                f"Fish cerró la sesión ({exc.rcvd.code if exc.rcvd else '?'})."
            ) from exc

    async def close(self) -> None:
        await self._ws.close()


class StarletteClientLink:
    """El WebSocket del navegador (FastAPI/Starlette)."""

    def __init__(self, ws: Any) -> None:
        self._ws = ws
        self._lock = asyncio.Lock()

    async def send_audio(self, data: bytes) -> None:
        async with self._lock:
            await self._ws.send_bytes(data)

    async def send_event(self, event: dict[str, Any]) -> None:
        async with self._lock:
            await self._ws.send_text(json.dumps(event))

    async def receive(self) -> bytes | dict[str, Any] | None:
        message = await self._ws.receive()
        if message["type"] == "websocket.disconnect":
            return None
        if message.get("bytes") is not None:
            return message["bytes"]
        try:
            parsed = json.loads(message.get("text") or "{}")
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}


def openai_llm(api_key: str, model: str) -> LlmStream:
    """Respuestas del companion con un modelo de chat de OpenAI, en streaming."""
    from openai import AsyncOpenAI

    clients: list[AsyncOpenAI] = []

    async def stream(messages: list[dict[str, str]]) -> AsyncIterator[str]:
        if not clients:  # se crea al primer uso: sin clave el API igual arranca
            clients.append(AsyncOpenAI(api_key=api_key))
        response = await clients[0].chat.completions.create(
            model=model,
            messages=messages,  # type: ignore[arg-type]
            stream=True,
            temperature=0.8,
            max_tokens=220,
        )
        async for chunk in response:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    return stream
