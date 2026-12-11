"""JWT de eJoi-BE y enlaces firmados de audio."""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass

import jwt


class AuthError(Exception):
    pass


@dataclass(frozen=True)
class AuthUser:
    user_id: str
    token: str


def verify_access_token(token: str, secret: str) -> AuthUser:
    """Valida un JWT de acceso de eJoi-BE (HS256, `userId` en el payload)."""
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp"]})
    except jwt.PyJWTError as exc:
        raise AuthError("Token inválido o vencido.") from exc
    user_id = payload.get("userId")
    if not isinstance(user_id, str) or not user_id:
        raise AuthError("Token sin userId.")
    return AuthUser(user_id=user_id, token=token)


def sign_audio(
    audio_id: str, secret: str, ttl_seconds: int, now: float | None = None
) -> tuple[int, str]:
    expires = int((now if now is not None else time.time()) + ttl_seconds)
    signature = hmac.new(
        secret.encode(), f"{audio_id}:{expires}".encode(), hashlib.sha256
    ).hexdigest()
    return expires, signature


def verify_audio_signature(
    audio_id: str, expires: int, signature: str, secret: str, now: float | None = None
) -> bool:
    if expires < (now if now is not None else time.time()):
        return False
    expected = hmac.new(
        secret.encode(), f"{audio_id}:{expires}".encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)
