# eJoiVoz

Servicio de voz y llamadas de eJoi. Tiene dos procesos:

- **API** (FastAPI): la voz de cada companion (banco de voces de ElevenLabs), TTS, herramientas de dev para regenerar la voz y el inicio de llamadas.
- **Agente** (LiveKit Agents): atiende las llamadas en vivo con la personalidad y la voz del companion.

eJoi-BE sigue siendo el dueño del companion (personalidad, memoria, límites). eJoiVoz lo consulta reenviando el JWT del usuario y guarda en su propia base solo lo de voz.

```
App ──JWT──▶ eJoiVoz API ──JWT──▶ eJoi-BE  GET /companion/me
  │              │
  │              ├─▶ ElevenLabs (TTS, Voice Design)
  │              └─▶ token LiveKit con el agente despachado
  └──WebRTC──▶ LiveKit Cloud ◀──▶ Agente (VAD + turnos + interrupciones → STT → LLM → ElevenLabs)
```

## Voz por companion

- **Banco de voces** (`voice_profile`): arranca con las 7 voces del catálogo histórico, etiquetadas por género, rango de edad, estilos y energía (`ejoivoz/voice/catalog.py`, primera curaduría: ajustar al escucharlas).
- **Asignación**: la primera vez que se pide la voz de un companion se elige la que mejor encaja con su perfil (género, edad desde `dob`, tono, persona, intensidad). Entre voces empatadas el reparto es estable por companion. Cada companion recibe además sus propios `stability`, `style` y `speed`.
- **Cambios de perfil**: si cambió el género o la edad y la voz dejó de ser compatible, se elige otra. Si sigue siendo compatible no se toca.
- **Por qué un banco y no una voz única por usuario**: cada voz guardada ocupa un lugar de la cuenta de ElevenLabs (máx. 660 en Scale/Business) y hay un límite mensual de altas. Voice Design se usa desde dev para hacer crecer el banco.

## Endpoints

Todos con `Authorization: Bearer <JWT de eJoi-BE>`, salvo `/v1/audio` (enlace firmado) e `/internal` (token interno).

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/v1/voice` | Voz actual del companion (la asigna si falta) |
| POST | `/v1/voice/speech` | `{text}` → `{audioUrl}` con la voz del companion |
| POST | `/v1/calls` | Crea la llamada: `{callId, roomName, livekitUrl, token, maxSeconds, voice}` |
| POST | `/v1/calls/{id}/end` | Cuelga (idempotente) |
| GET | `/v1/audio/{id}.mp3?exp&sig` | Audio por enlace firmado (para el reproductor) |
| POST | `/internal/companions/voice` | eJoi-BE avisa alta/edición de un companion (`X-Internal-Token`); `voiceKey` del catálogo manda |
| GET | `/health` | Estado y qué está configurado |

**Herramientas de dev** (404 salvo `ENABLE_VOICE_DEV_TOOLS=true` y `APP_ENV` ≠ `production`):

| POST | Qué hace |
|---|---|
| `/v1/voice/sample` | Muestra hablada con la voz actual |
| `/v1/voice/reassign` | Siguiente mejor voz del banco + muestra |
| `/v1/voice/design` | Voice Design en vivo con el perfil → previews para escuchar |
| `/v1/voice/promote` | `{generatedVoiceId, description}`: guarda la preview en ElevenLabs (ocupa un lugar de voz), la suma al banco y la asigna |

## Llamadas

`POST /v1/calls` crea una sala de LiveKit y devuelve un token del usuario cuya configuración despacha al agente (`LIVEKIT_AGENT_NAME`). La voz, sus ajustes y las instrucciones del companion van en la metadata del despacho, firmada por el servidor: la app no puede cambiarlas. Hay una llamada abierta por usuario; una nueva cierra la anterior.

El agente (`agent/worker.py`):
- Turnos: Silero VAD + detector de turnos de LiveKit (fin semántico de la idea), endpointing dinámico.
- Interrupciones adaptativas: distingue interrupciones reales de asentimientos y no retoma lo cortado.
- Pipeline: STT de OpenAI → LLM de OpenAI → TTS de ElevenLabs con la voz del companion (`eleven_flash_v2_5` por latencia).
- Corta al llegar a `CALL_MAX_SECONDS` con una despedida breve.

Pendiente: guardar la transcripción en eJoi-BE para la memoria, límites de minutos por plan y telemetría (ver "Arquitectura de llamadas IA").

## Desarrollo

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # Windows (en Linux/Mac: .venv/bin/...)
cp .env.example .env                                   # y completar
.venv/Scripts/alembic upgrade head                     # crea tablas y siembra el catálogo
.venv/Scripts/uvicorn --factory ejoivoz.main:create_app --reload
.venv/Scripts/python -m agent.worker download-files    # una vez: modelos del agente
.venv/Scripts/python -m agent.worker dev               # agente contra LiveKit
```

Tests y lint:

```bash
.venv/Scripts/python -m pytest
.venv/Scripts/ruff check . && .venv/Scripts/ruff format --check .
```

## Despliegue

Dos servicios con el mismo código y el mismo `.env`:

- **Web**: `alembic upgrade head && uvicorn --factory ejoivoz.main:create_app --host 0.0.0.0 --port $PORT`
- **Worker**: `python -m agent.worker download-files && python -m agent.worker start`

A diferencia de eJoi-BE, las migraciones corren en el arranque del servicio web.
