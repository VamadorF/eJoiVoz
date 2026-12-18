"""Dobles de Fish Converse, del navegador y del LLM para probar el puente de llamadas."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any


class FakeFish:
    """Fish Converse simulado: responde session.start y habla cada respuesta completa."""

    def __init__(self, *, auto_speak: bool = True) -> None:
        self.sent: list[dict[str, Any]] = []
        self._events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._texts: dict[str, str] = {}
        self.auto_speak = auto_speak
        self.closed = False

    def push(self, event: dict[str, Any]) -> None:
        self._events.put_nowait(event)

    def end(self) -> None:
        self._events.put_nowait(None)

    async def send(self, frame: dict[str, Any]) -> None:
        self.sent.append(frame)
        kind = frame["type"]
        if kind == "session.start":
            self.push(
                {
                    "type": "session.started",
                    "session_id": "s-1",
                    "text_rules": {"numbers": "written", "avoid": ["colon"]},
                }
            )
            self.push({"type": "audio", "data": b"\x01\x02\x03\x04"})
        elif kind == "reply.text":
            reply_id = frame["reply_id"]
            self._texts[reply_id] = self._texts.get(reply_id, "") + frame["text"]
            if frame.get("last") and self.auto_speak:
                self.push({"type": "reply.started", "reply_id": reply_id, "at_ms": 0})
                self.push(
                    {
                        "type": "reply.done",
                        "reply_id": reply_id,
                        "status": "completed",
                        "heard_text": self._texts[reply_id],
                    }
                )

    def frames(self, kind: str) -> list[dict[str, Any]]:
        return [f for f in self.sent if f["type"] == kind]

    def text_of(self, reply_id: str) -> str:
        return self._texts.get(reply_id, "")

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        while True:
            event = await self._events.get()
            if event is None:
                return
            yield event

    async def close(self) -> None:
        self.closed = True


class FakeClient:
    """El navegador: lo que manda la app y lo que recibe."""

    def __init__(self) -> None:
        self.audio: list[bytes] = []
        self.events: list[dict[str, Any]] = []
        self._inbox: asyncio.Queue[bytes | dict[str, Any] | None] = asyncio.Queue()

    def say(self, message: bytes | dict[str, Any] | None) -> None:
        self._inbox.put_nowait(message)

    async def send_audio(self, data: bytes) -> None:
        self.audio.append(data)

    async def send_event(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    async def receive(self) -> bytes | dict[str, Any] | None:
        return await self._inbox.get()

    def states(self) -> list[str]:
        return [e["state"] for e in self.events if e["type"] == "state"]


class FakeLlm:
    """Responde siempre lo mismo, en trozos, y guarda con qué mensajes lo llamaron."""

    def __init__(self, reply: str = "Hola, qué bueno escucharte!") -> None:
        self.reply = reply
        self.calls: list[list[dict[str, str]]] = []

    async def __call__(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        self.calls.append([dict(m) for m in messages])
        for i in range(0, len(self.reply), 4):
            await asyncio.sleep(0)
            yield self.reply[i : i + 4]


async def until(condition, limit: float = 2.0) -> None:
    """Espera a que se cumpla `condition()` (el puente trabaja en tareas)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit
    while not condition():
        if loop.time() > deadline:
            raise AssertionError("la condición no se cumplió a tiempo")
        await asyncio.sleep(0.01)
