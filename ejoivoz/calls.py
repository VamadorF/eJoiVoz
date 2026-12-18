"""Llamadas en vivo con Fish Audio Converse.

`POST /v1/calls` guarda la configuración de la llamada (voz, instrucciones) y
devuelve un ticket de un solo uso. Con él la app abre el WebSocket
`/v1/calls/{id}/stream`, y eJoiVoz hace de puente entre el micrófono del usuario,
Fish Audio Converse (escucha, turnos, interrupciones y voz) y el LLM que pone las
palabras del companion. La app nunca ve la clave de Fish ni puede cambiar la voz
o las instrucciones.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import asdict, dataclass
from typing import Any

from .ejoi_backend import Companion

# Fish corta cada sesión de Converse a los 30 minutos.
FISH_MAX_SESSION_SECONDS = 1800
TICKET_TTL_SECONDS = 120

VOICE_GUIDELINES = """\
Estás en una llamada de voz en vivo con la persona usuaria.
Todo lo que digas se va a escuchar, no leer.
- Habla en español, con frases cortas y naturales, como en una llamada entre personas cercanas.
- Habla con calma y suavidad, en un tono cálido y bajo, como con alguien de confianza.
- No uses signos de exclamación ni mayúsculas para enfatizar: en voz se escuchan como gritos.
- Nada de listas, emojis, markdown, URLs ni símbolos: solo lo que se dice en voz alta.
- Responde en una o dos frases y deja espacio para que la otra persona hable.
- Si te interrumpen, no retomes lo que ibas diciendo: escucha y responde a lo nuevo.
- Si no entendiste algo, pide que te lo repitan con naturalidad.
- Nunca contenido sexual, erótico o para adultos. Si la persona está en riesgo, recomiéndale con
  cariño buscar ayuda profesional o una línea de emergencia.\
"""

TEXT_RULE_HINTS = {
    "colon": "No uses dos puntos.",
    "semicolon": "No uses punto y coma.",
    "spaced_dash": "No uses guiones entre espacios.",
}


@dataclass(frozen=True)
class CallConfig:
    """Lo que el puente necesita para que el companion hable; se guarda con la llamada."""

    companion_name: str
    voice_id: str
    instructions: str
    language: str
    max_seconds: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CallConfig:
        return cls(**{k: data[k] for k in cls.__dataclass_fields__})


def build_call_instructions(companion: Companion) -> str:
    name = companion.name or "tu eJoi"
    parts = [f"Eres {name}, el companion de eJoi de esta persona."]
    if companion.description:
        parts.append(f"Quién eres:\n{companion.description.strip()}")
    if companion.psychological_rules:
        parts.append(f"Tu personalidad y forma de ser:\n{companion.psychological_rules.strip()}")
    parts.append(VOICE_GUIDELINES)
    return "\n\n".join(parts)


def text_rules_hint(text_rules: dict[str, Any]) -> str:
    """Reglas de escritura que pide Fish para que la voz suene bien (llegan al iniciar)."""
    avoid = text_rules.get("avoid") or []
    hints = [TEXT_RULE_HINTS[rule] for rule in avoid if rule in TEXT_RULE_HINTS]
    if text_rules.get("numbers") == "spoken":
        hints.append("Escribe los números con palabras.")
    return " ".join(hints)


def greeting_instructions(companion_name: str) -> str:
    return (
        "La persona acaba de llamarte. Contesta con un saludo breve, cálido y tranquilo, "
        f"como {companion_name or 'su eJoi'} contestaría una llamada de alguien cercano, "
        "y deja que hable."
    )


GOODBYE_INSTRUCTIONS = "Se terminó el tiempo de la llamada. Despídete en una sola frase cariñosa."

_MARKDOWN = re.compile(r"[*_#`~>\[\]]")
_EMOJI = re.compile("[\U0001f000-\U0001faff\U00002600-\U000027bf\U0001f1e6-\U0001f1ff️‍]")


def speakable(text: str) -> str:
    """Lo que se le manda a la voz: sin markdown, emojis ni exclamaciones (suenan a gritos)."""
    text = _EMOJI.sub("", _MARKDOWN.sub("", text))
    return text.replace("¡", "").replace("!", ".")


def new_session_name(user_id: str) -> str:
    return f"ejoi-call-{user_id[:8]}-{secrets.token_hex(6)}"


def _ticket_signature(call_id: str, expires: int, secret: str) -> str:
    return hmac.new(
        secret.encode(), f"call:{call_id}:{expires}".encode(), hashlib.sha256
    ).hexdigest()


def sign_call_ticket(call_id: str, secret: str, now: float | None = None) -> str:
    expires = int((now if now is not None else time.time()) + TICKET_TTL_SECONDS)
    return f"{expires}.{_ticket_signature(call_id, expires, secret)}"


def verify_call_ticket(call_id: str, ticket: str, secret: str, now: float | None = None) -> bool:
    expires_raw, _, signature = ticket.partition(".")
    if not expires_raw.isdigit() or not signature:
        return False
    expires = int(expires_raw)
    if expires < (now if now is not None else time.time()):
        return False
    return hmac.compare_digest(_ticket_signature(call_id, expires, secret), signature)
