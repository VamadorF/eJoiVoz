# eJoiVoz

Servicio de voz y llamadas de eJoi, en un solo proceso (FastAPI):

- La voz de cada companion (banco de voces de Fish Audio y ElevenLabs), TTS y herramientas de dev para regenerarla.
- Llamadas en vivo: un WebSocket con la app por el que van el micrófono y la voz del companion. eJoiVoz hace de puente con **Fish Audio Converse** (escucha, turnos, interrupciones y voz) y con el LLM de OpenAI (las palabras del companion).

eJoi-BE sigue siendo el dueño del companion (personalidad, memoria, límites). eJoiVoz lo consulta reenviando el JWT del usuario y guarda en su propia base solo lo de voz.

```
App ──JWT──▶ eJoiVoz API ──JWT──▶ eJoi-BE  GET /companion/me
  │              │
  │              └─▶ Fish Audio (TTS) · ElevenLabs (TTS, Voice Design)
  │
  └──WebSocket (PCM 24 kHz)──▶ eJoiVoz /v1/calls/{id}/stream ──▶ Fish Audio Converse (oído + voz)
                                         └──▶ OpenAI (lo que dice el companion)
```

## Voz por companion

- **Proveedor** (`TTS_PROVIDER`, por defecto `fish`): Fish Audio o ElevenLabs. El banco guarda voces de los dos (`voice_profile.provider`) y solo se asignan las del proveedor activo. Si un companion tenía una voz del otro proveedor, recibe una nueva la próxima vez que habla.
- **Fish Audio**: cada voz es un modelo de fish.audio (`provider_voice_id` = el id de la URL `fish.audio/m/<id>`, su `reference_id`). Los ajustes guardados (`stability`, `speed`) se traducen a `temperature` y `prosody.speed`. Se cobra por bytes UTF-8 de texto (s3-pro: US$15 por millón).
- **Sumar una voz de Fish**: agregarla a `FISH_VOICES` en `ejoivoz/voice/catalog.py` con su género, edad, estilos y energía, y en una migración nueva. Si no hay voz del género del companion, se usa la que mejor encaja ignorando el género. Hoy hay 7 voces de Fish (4 femeninas, 3 masculinas), elegidas de la biblioteca pública evitando clones de personas reales o personajes.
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
| POST | `/v1/calls` | Crea la llamada: `{callId, streamPath, maxSeconds, voice}`; `streamPath` lleva un ticket de un solo uso (2 min) |
| WS | `/v1/calls/{id}/stream?ticket=…` | Audio de la llamada (ver "Llamadas") |
| POST | `/v1/calls/{id}/end` | Cuelga (idempotente) |
| GET | `/v1/audio/{id}.mp3?exp&sig` | Audio por enlace firmado (para el reproductor) |
| POST | `/internal/companions/voice` | eJoi-BE avisa alta/edición de un companion (`X-Internal-Token`); `voiceKey` del catálogo manda |
| GET | `/health` | Estado y qué está configurado |

**Herramientas de dev** (404 salvo `ENABLE_VOICE_DEV_TOOLS=true` y `APP_ENV` ≠ `production`):

| POST | Qué hace |
|---|---|
| `/v1/voice/sample` | Muestra hablada con la voz actual |
| `/v1/voice/reassign` | Siguiente mejor voz del banco + muestra |
| `/v1/voice/design` | Voice Design en vivo con el perfil → previews para escuchar (solo ElevenLabs; con Fish responde 409) |
| `/v1/voice/promote` | `{generatedVoiceId, description}`: guarda la preview en ElevenLabs (ocupa un lugar de voz), la suma al banco y la asigna |

## Llamadas

`POST /v1/calls` guarda la configuración de la llamada (voz de Fish del companion, instrucciones con su personalidad, duración máxima) y devuelve `streamPath` con un ticket firmado de un solo uso: el navegador no puede poner headers en un WebSocket, y así nunca ve la clave de Fish ni puede cambiar la voz o las instrucciones. Hay una llamada abierta por usuario; una nueva cierra la anterior. Las llamadas necesitan `FISH_API_KEY`, `OPENAI_API_KEY` y que el companion tenga una voz de Fish.

El WebSocket (`ejoivoz/converse.py`):
- **Subida**: frames binarios con el micrófono en PCM 16 bits mono a 24 kHz, y `{"type": "hangup"}` para colgar.
- **Bajada**: frames binarios con la voz del companion (mismo formato) y eventos JSON: `ready`, `state` (`listening` / `thinking` / `speaking`), `interrupt` (vaciar el buffer de reproducción: la persona interrumpió) y `time_limit`.
- **Fish Converse** recibe el micrófono cada 20 ms (silencio incluido), detecta turnos (con turnos anticipados para ganar latencia), asentimientos e interrupciones, y habla con la voz del companion. Lo que la persona no alcanzó a oír no entra en la conversación.
- **El LLM** escribe cada respuesta en streaming; se le quitan markdown, emojis y exclamaciones (suenan a gritos). Saluda al contestar y se despide al llegar a `CALL_MAX_SECONDS`.
- Costo: Converse cobra US$1 por hora de sesión (máx. 30 min por sesión) más el LLM. Cada llamada abierta ocupa un lugar de concurrencia de la cuenta de Fish (5 en pago por uso).
- Ancho de banda: la voz baja sin comprimir (~48 KB/s). Para móvil conviene comprimir más adelante.

Pendiente: guardar la transcripción en eJoi-BE para la memoria, límites de minutos por plan y telemetría (ver "Arquitectura de llamadas IA").

## Desarrollo

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # Windows (en Linux/Mac: .venv/bin/...)
cp .env.example .env                                   # y completar
.venv/Scripts/alembic upgrade head                     # crea tablas y siembra el catálogo
.venv/Scripts/uvicorn --factory ejoivoz.main:create_app --reload
```

Tests y lint:

```bash
.venv/Scripts/python -m pytest
.venv/Scripts/ruff check . && .venv/Scripts/ruff format --check .
```

## Despliegue

Un servicio web (sirve el API y los WebSockets de las llamadas; en Render alcanza con un Web Service):

- `alembic upgrade head && uvicorn --factory ejoivoz.main:create_app --host 0.0.0.0 --port $PORT`

A diferencia de eJoi-BE, las migraciones corren en el arranque del servicio web.
