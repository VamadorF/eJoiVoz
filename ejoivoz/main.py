"""API de eJoiVoz. Arranque: `uvicorn --factory ejoivoz.main:create_app`."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import calls, voice
from .config import Settings, get_settings
from .db import dispose_engine, init_engine
from .ejoi_backend import EjoiBackendClient
from .voice.elevenlabs import ElevenLabsClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_engine(settings.database_url)
        yield
        await dispose_engine()

    app = FastAPI(title="eJoiVoz", version="0.1.0", lifespan=lifespan)
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.elevenlabs = ElevenLabsClient(
        settings.elevenlabs_api_key,
        tts_model=settings.elevenlabs_tts_model,
        design_model=settings.elevenlabs_voice_design_model,
    )
    app.state.ejoi_backend = EjoiBackendClient(
        settings.ejoi_be_url, timeout=settings.ejoi_be_timeout_seconds
    )

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            # La web manda la cookie de sesión (credentials: include) y sus propias cabeceras.
            allow_credentials=True,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type", "X-Client", "X-Requested-With"],
        )

    @app.get("/health", tags=["health"])
    async def health() -> dict:
        return {
            "ok": True,
            "service": "ejoivoz",
            "elevenlabs": app.state.elevenlabs.configured,
            "livekit": settings.livekit_configured,
            "devTools": settings.voice_dev_tools_enabled,
        }

    app.include_router(voice.router)
    app.include_router(voice.audio_router)
    app.include_router(voice.internal_router)
    app.include_router(calls.router)
    return app
