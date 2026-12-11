"""Emparejamiento companion → voz del banco.

Todo es puro y determinista: el mismo companion con el mismo banco recibe
siempre la misma voz, y dos companions con perfiles iguales se reparten entre
las voces empatadas.
"""

from __future__ import annotations

import hashlib
import math
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Literal, Protocol, TypeVar

VoiceStyle = Literal["calido", "energico", "sereno", "profesional", "seguro", "jugueton"]
VoiceEnergy = Literal["soft", "balanced", "intense"]
VoiceGender = Literal["femenino", "masculino", "neutro"]

VOICE_STYLES: tuple[VoiceStyle, ...] = (
    "calido",
    "energico",
    "sereno",
    "profesional",
    "seguro",
    "jugueton",
)

DEFAULT_AGE = 28
TIE_MARGIN = 1.0

# Palabras del perfil (tono, persona, estilo de interacción) que delatan cada
# estilo de voz. Los valores del onboarding son texto libre en español.
STYLE_KEYWORDS: dict[VoiceStyle, tuple[str, ...]] = {
    "calido": (
        "afectuos",
        "carin",
        "tiern",
        "cercan",
        "contenedor",
        "comprensiv",
        "dulce",
        "amigable",
        "empatic",
    ),
    "energico": ("entusiasta", "energetic", "motivador", "alegre", "emocionad", "vibrante"),
    "sereno": ("tranquil", "calm", "reflexiv", "sereno", "poetic", "pausad", "profund"),
    "profesional": (
        "analitic",
        "logic",
        "profesional",
        "claro",
        "directo",
        "estructurad",
        "practic",
        "inteligente",
    ),
    "seguro": ("segur", "protector", "estable", "firme", "confiable"),
    "jugueton": ("jugueton", "divertid", "bromista", "picar", "travies", "creativ", "artistic"),
}

ENERGY_ALIASES: dict[str, VoiceEnergy] = {
    "soft": "soft",
    "suave": "soft",
    "baja": "soft",
    "balanced": "balanced",
    "media": "balanced",
    "equilibrada": "balanced",
    "intense": "intense",
    "intensa": "intense",
    "alta": "intense",
}


@dataclass(frozen=True)
class VoiceTraits:
    gender: VoiceGender
    age: int
    styles: tuple[VoiceStyle, ...]
    energy: VoiceEnergy

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["styles"] = list(self.styles)
        return data


class MatchableVoice(Protocol):
    id: str
    gender: str
    age_min: int
    age_max: int
    styles: list[str]
    energy: str


V = TypeVar("V", bound=MatchableVoice)


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def normalize_gender(gender: str | None) -> VoiceGender:
    # Companions antiguos guardan el género en inglés ('female' / 'male').
    g = normalize(gender or "").strip()
    if g.startswith("fem") or g == "mujer":
        return "femenino"
    if g.startswith("mas") or g in ("male", "hombre"):
        return "masculino"
    return "neutro"


def infer_styles(profile: dict[str, Any]) -> tuple[VoiceStyle, ...]:
    parts = [profile.get(key) for key in ("tone", "persona", "interactionStyle")]
    text = normalize(" ".join(p for p in parts if isinstance(p, str)))
    if not text:
        return ()
    return tuple(style for style in VOICE_STYLES if any(k in text for k in STYLE_KEYWORDS[style]))


def infer_energy(profile: dict[str, Any], styles: Iterable[VoiceStyle]) -> VoiceEnergy:
    intensity = profile.get("intensity")
    if isinstance(intensity, str):
        alias = ENERGY_ALIASES.get(normalize(intensity).strip())
        if alias:
            return alias
    styles = set(styles)
    if "energico" in styles or "jugueton" in styles:
        return "intense"
    if "sereno" in styles:
        return "soft"
    return "balanced"


def age_from_dob(dob: str | date | None, today: date | None = None) -> int | None:
    if not dob:
        return None
    try:
        born = dob if isinstance(dob, date) else date.fromisoformat(str(dob)[:10])
    except ValueError:
        return None
    today = today or date.today()
    years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return years if 0 < years < 130 else None


def derive_voice_traits(profile: dict[str, Any], age: int | None) -> VoiceTraits:
    styles = infer_styles(profile)
    return VoiceTraits(
        gender=normalize_gender(profile.get("gender")),
        age=age if age is not None else DEFAULT_AGE,
        styles=styles,
        energy=infer_energy(profile, styles),
    )


def score_voice(traits: VoiceTraits, voice: MatchableVoice) -> float:
    """Puntaje de qué tan bien encaja una voz. -inf = no compatible."""
    voice_gender = normalize_gender(voice.gender)
    if traits.gender != "neutro" and voice_gender != "neutro" and voice_gender != traits.gender:
        return -math.inf

    score = 0.0
    if voice_gender == traits.gender:
        score += 2

    if voice.age_min <= traits.age <= voice.age_max:
        score += 4
    else:
        distance = (
            voice.age_min - traits.age if traits.age < voice.age_min else traits.age - voice.age_max
        )
        score += max(0.0, 4 - distance * 0.4)

    score += 3 * sum(1 for s in traits.styles if s in voice.styles)

    if voice.energy == traits.energy:
        score += 2
    elif "balanced" in (voice.energy, traits.energy):
        score += 1

    return score


def stable_unit(seed: str) -> float:
    """Número estable en [0, 1) a partir de un texto."""
    digest = hashlib.sha256(seed.encode()).hexdigest()[:12]
    return int(digest, 16) / 0x1000000000000


def pick_voice(
    traits: VoiceTraits,
    voices: Sequence[V],
    *,
    seed: str,
    exclude_ids: Iterable[str] = (),
) -> V | None:
    """Elige la voz.

    Entre las que quedan a menos de TIE_MARGIN del mejor puntaje se elige una de
    forma estable por companion. Si ninguna es compatible (banco sin voces del
    género), usa la mejor ignorando el género antes que dejar al companion sin voz.
    """
    excluded = set(exclude_ids)
    candidates = [v for v in voices if v.id not in excluded]
    if not candidates:
        return None

    scored = [(v, score_voice(traits, v)) for v in candidates]
    scored = [(v, s) for v, s in scored if math.isfinite(s)]
    if not scored:
        neutral = VoiceTraits("neutro", traits.age, traits.styles, traits.energy)
        scored = [(v, score_voice(neutral, v)) for v in candidates]

    best = max(s for _, s in scored)
    tied = sorted((v for v, s in scored if s >= best - TIE_MARGIN), key=lambda v: v.id)
    return tied[int(stable_unit(seed) * len(tied))]


def derive_voice_settings(seed: str, energy: VoiceEnergy) -> dict[str, Any]:
    """Ajustes de ElevenLabs propios de cada companion, alrededor de un centro según la energía."""
    center = {
        "soft": (0.6, 0.3),
        "balanced": (0.5, 0.45),
        "intense": (0.4, 0.6),
    }[energy]

    def jitter(salt: str, amplitude: float) -> float:
        return (stable_unit(f"{seed}:{salt}") * 2 - 1) * amplitude

    return {
        "stability": round(center[0] + jitter("stability", 0.08), 2),
        "similarity_boost": 0.8,
        "style": round(center[1] + jitter("style", 0.1), 2),
        "use_speaker_boost": True,
        "speed": round(1 + jitter("speed", 0.05), 2),
    }


GENDER_EN: dict[VoiceGender, str] = {
    "femenino": "female",
    "masculino": "male",
    "neutro": "androgynous",
}
STYLE_EN: dict[VoiceStyle, str] = {
    "calido": "warm and affectionate",
    "energico": "energetic and upbeat",
    "sereno": "calm and soothing",
    "profesional": "clear and articulate",
    "seguro": "confident and grounded",
    "jugueton": "playful and expressive",
}
ENERGY_EN: dict[VoiceEnergy, str] = {
    "soft": "soft, gentle delivery",
    "balanced": "natural, conversational delivery",
    "intense": "lively, expressive delivery",
}


def build_voice_design_description(traits: VoiceTraits) -> str:
    """Descripción para Voice Design (en inglés: el modelo la entiende mejor)."""
    styles = (
        ", ".join(STYLE_EN[s] for s in traits.styles) if traits.styles else "friendly and natural"
    )
    return (
        f"A {GENDER_EN[traits.gender]} voice, around {traits.age} years old, "
        "native Latin American Spanish speaker with a neutral Chilean accent. "
        f"Tone: {styles}. {ENERGY_EN[traits.energy]}. "
        "Sounds like a close friend talking on the phone, intimate and clear, studio quality."
    )


def build_voice_design_sample_text(companion_name: str) -> str:
    """Texto de muestra para Voice Design: entre 100 y 1000 caracteres."""
    name = companion_name.strip()[:200] or "tu eJoi"
    return (
        f"¡Hola! Soy {name}. Me encanta que estemos hablando, ¿sabes? "
        "Cuéntame cómo estuvo tu día, qué te hizo reír y qué te tiene pensando. "
        "Aquí estoy para escucharte, con calma y con todo el cariño del mundo."
    )
