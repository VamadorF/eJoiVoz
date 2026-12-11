"""Llamadas en vivo: sala de LiveKit con el agente del companion.

El API crea la sala y un token para el usuario cuya configuración despacha al
agente (`LIVEKIT_AGENT_NAME`) con la voz y las instrucciones del companion en
la metadata. El token está firmado por el servidor: la app no puede cambiar
la voz ni las instrucciones.
"""

from __future__ import annotations

import json
import secrets
from dataclasses import asdict, dataclass
from datetime import timedelta
from typing import Any

from livekit import api as lk

from .ejoi_backend import Companion

# Margen del token sobre la duración máxima de la llamada (reconexiones).
TOKEN_GRACE = timedelta(minutes=5)

VOICE_GUIDELINES = """\
Estás en una llamada de voz en vivo con la persona usuaria.
Todo lo que digas se va a escuchar, no leer.
- Habla en español, con frases cortas y naturales, como en una llamada entre personas cercanas.
- Nada de listas, emojis, markdown, URLs ni símbolos: solo lo que se dice en voz alta.
- Responde en una o dos frases y deja espacio para que la otra persona hable.
- Si te interrumpen, no retomes lo que ibas diciendo: escucha y responde a lo nuevo.
- Si no entendiste algo, pide que te lo repitan con naturalidad.
- Nunca contenido sexual, erótico o para adultos. Si la persona está en riesgo, recomiéndale con
  cariño buscar ayuda profesional o una línea de emergencia.\
"""


@dataclass(frozen=True)
class CallMetadata:
    """Lo que el agente necesita para hablar como el companion."""

    call_id: str
    companion_id: str
    companion_name: str
    voice_id: str
    voice_settings: dict[str, Any]
    instructions: str
    max_seconds: int

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> CallMetadata:
        return cls(**json.loads(raw))


def build_call_instructions(companion: Companion) -> str:
    name = companion.name or "tu eJoi"
    parts = [f"Eres {name}, el companion de eJoi de esta persona."]
    if companion.description:
        parts.append(f"Quién eres:\n{companion.description.strip()}")
    if companion.psychological_rules:
        parts.append(f"Tu personalidad y forma de ser:\n{companion.psychological_rules.strip()}")
    parts.append(VOICE_GUIDELINES)
    return "\n\n".join(parts)


def new_room_name(user_id: str) -> str:
    return f"ejoi-call-{user_id[:8]}-{secrets.token_hex(6)}"


def build_participant_token(
    *,
    api_key: str,
    api_secret: str,
    user_id: str,
    room_name: str,
    agent_name: str,
    metadata: CallMetadata,
) -> str:
    ttl = timedelta(seconds=metadata.max_seconds) + TOKEN_GRACE
    return (
        lk.AccessToken(api_key, api_secret)
        .with_identity(f"user-{user_id}")
        .with_name("user")
        .with_ttl(ttl)
        .with_grants(
            lk.VideoGrants(
                room_join=True,
                room=room_name,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
            )
        )
        .with_room_config(
            lk.RoomConfiguration(
                name=room_name,
                empty_timeout=60,
                departure_timeout=20,
                max_participants=2,
                agents=[lk.RoomAgentDispatch(agent_name=agent_name, metadata=metadata.to_json())],
            )
        )
        .to_jwt()
    )
