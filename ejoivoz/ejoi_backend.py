"""Cliente de eJoi-BE: el companion sale de ahí, pedido con el JWT del propio usuario.

Reenviar el token hace que eJoi-BE aplique sus controles (lista negra de tokens,
usuario existente) y que eJoiVoz nunca vea companions ajenos.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class EjoiBackendError(Exception):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Companion:
    id: str
    user_id: str
    name: str
    profile: dict[str, Any]
    dob: str | None = None
    description: str | None = None
    psychological_rules: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Companion:
        rules = data.get("jsonRules")
        profile = rules if isinstance(rules, dict) else {}
        dob = profile.get("dob") or data.get("dob")
        return cls(
            id=str(data["id"]),
            user_id=str(data.get("userId") or ""),
            name=str(data.get("name") or ""),
            profile=profile,
            dob=str(dob) if dob else None,
            description=data.get("description"),
            psychological_rules=data.get("psychologicalRules"),
        )


class EjoiBackendClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._transport = transport

    async def get_my_companion(self, access_token: str) -> Companion:
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=self._timeout, transport=self._transport
        ) as client:
            try:
                res = await client.get(
                    "/companion/me", headers={"Authorization": f"Bearer {access_token}"}
                )
            except httpx.HTTPError as exc:
                logger.error("ejoi_be_request_failed error=%s", exc)
                raise EjoiBackendError("No se pudo contactar a eJoi-BE.") from exc

        if res.status_code in (401, 403):
            raise EjoiBackendError("Sesión no válida.", status_code=401)
        if res.status_code >= 400:
            logger.error("ejoi_be_error status=%s", res.status_code)
            raise EjoiBackendError(f"eJoi-BE respondió {res.status_code}.")

        data = res.json() if res.content else None
        if not data or not data.get("id"):
            raise EjoiBackendError("El usuario no tiene companion creado.", status_code=404)
        return Companion.from_api(data)
