from dataclasses import dataclass, field
from datetime import date

from ejoivoz.voice.matching import (
    age_from_dob,
    build_voice_design_description,
    build_voice_design_sample_text,
    derive_voice_settings,
    derive_voice_traits,
    pick_voice,
    score_voice,
)


@dataclass
class V:
    id: str
    gender: str
    age_min: int
    age_max: int
    styles: list[str] = field(default_factory=list)
    energy: str = "balanced"


BANK = [
    V("norah", "femenino", 24, 40, ["calido", "sereno"], "balanced"),
    V("cristina", "femenino", 26, 42, ["profesional", "calido"], "balanced"),
    V("lizy", "femenino", 18, 30, ["energico", "jugueton"], "intense"),
    V("david-deep", "masculino", 30, 50, ["seguro", "sereno"], "soft"),
    V("abel", "masculino", 20, 34, ["calido", "jugueton"], "balanced"),
]


def test_traits_from_onboarding_profile():
    traits = derive_voice_traits(
        {
            "gender": "femenino",
            "persona": "Energética, cercana y motivadora",
            "tone": "entusiasta",
            "intensity": "intense",
        },
        24,
    )
    assert traits.gender == "femenino"
    assert traits.age == 24
    assert traits.styles == ("calido", "energico")
    assert traits.energy == "intense"


def test_traits_ignore_accents_and_case():
    traits = derive_voice_traits(
        {"tone": "Calmo y ANALÍTICO", "persona": "Tranquila y reflexiva"}, None
    )
    assert traits.styles == ("sereno", "profesional")
    assert traits.gender == "neutro"
    assert traits.age == 28


def test_legacy_english_gender():
    assert derive_voice_traits({"gender": "female"}, 30).gender == "femenino"
    assert derive_voice_traits({"gender": "male"}, 30).gender == "masculino"
    assert derive_voice_traits({"gender": "Masculino"}, 30).gender == "masculino"


def test_energy_aliases_and_inference():
    assert derive_voice_traits({"intensity": "media"}, 30).energy == "balanced"
    assert derive_voice_traits({"intensity": "suave"}, 30).energy == "soft"
    assert derive_voice_traits({"tone": "juguetón"}, 30).energy == "intense"
    assert derive_voice_traits({"tone": "tranquilo"}, 30).energy == "soft"


def test_age_from_dob():
    assert age_from_dob("2000-06-15", today=date(2026, 6, 14)) == 25
    assert age_from_dob("2000-06-15T00:00:00.000Z", today=date(2026, 6, 15)) == 26
    assert age_from_dob(None) is None
    assert age_from_dob("no-es-fecha") is None


def test_score_rejects_other_gender_and_neutral_accepts_all():
    male = derive_voice_traits({"gender": "masculino"}, 30)
    assert score_voice(male, BANK[0]) == float("-inf")
    neutral = derive_voice_traits({"gender": "neutro"}, 30)
    assert score_voice(neutral, BANK[0]) > 0
    assert score_voice(neutral, BANK[3]) > 0


def test_pick_best_match():
    traits = derive_voice_traits(
        {
            "gender": "femenino",
            "tone": "entusiasta",
            "persona": "juguetona",
            "intensity": "intense",
        },
        22,
    )
    assert pick_voice(traits, BANK, seed="c1").id == "lizy"


def test_pick_is_deterministic_and_order_independent():
    traits = derive_voice_traits({"gender": "femenino"}, 30)
    assert pick_voice(traits, BANK, seed="x").id == pick_voice(traits, BANK[::-1], seed="x").id


def test_pick_spreads_ties_between_companions():
    traits = derive_voice_traits({"gender": "femenino", "tone": "afectuoso"}, 30)
    picked = {pick_voice(traits, BANK, seed=f"c-{i}").id for i in range(40)}
    assert len(picked) > 1
    assert "lizy" not in picked


def test_pick_respects_exclusions():
    traits = derive_voice_traits({"gender": "masculino", "tone": "seguro y contenedor"}, 40)
    assert pick_voice(traits, BANK, seed="s").id == "david-deep"
    assert pick_voice(traits, BANK, seed="s", exclude_ids=["david-deep"]).id == "abel"


def test_pick_falls_back_when_no_voice_of_gender():
    traits = derive_voice_traits({"gender": "masculino"}, 30)
    only_female = [v for v in BANK if v.gender == "femenino"]
    assert pick_voice(traits, only_female, seed="s") is not None
    assert pick_voice(traits, [], seed="s") is None


def test_settings_are_stable_and_bounded():
    a = derive_voice_settings("companion-1", "balanced")
    assert derive_voice_settings("companion-1", "balanced") == a
    assert 0.42 <= a["stability"] <= 0.58
    assert 0.95 <= a["speed"] <= 1.05
    assert derive_voice_settings("a", "balanced") != derive_voice_settings("b", "balanced")
    soft, intense = derive_voice_settings("x", "soft"), derive_voice_settings("x", "intense")
    assert intense["stability"] < soft["stability"]
    assert intense["style"] > soft["style"]


def test_voice_design_texts_fit_elevenlabs_limits():
    description = build_voice_design_description(
        derive_voice_traits({"gender": "masculino", "tone": "tranquilo y cercano"}, 35)
    )
    assert "male voice" in description
    assert 20 <= len(description) <= 1000
    for name in ("Sofía", "X" * 500, ""):
        assert 100 <= len(build_voice_design_sample_text(name)) <= 1000
