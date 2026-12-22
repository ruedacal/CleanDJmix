"""Perfiles de mezcla por género y utilidades armónicas (Camelot, BPM). Sin E/S."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import Literal


class DJGenre(str, Enum):
    TECHNO = "techno"
    HARD_TECHNO = "hard_techno"
    TEKKNO = "tekkno"
    TECH_HOUSE = "tech_house"
    HOUSE = "house"
    HOUSE_REGGAETON = "house_reggaeton"
    REGGAETON = "reggaeton"
    POP_ROCK = "pop_rock"
    MUSICA_ESPANOLA = "musica_espanola"
    FIESTA = "fiesta"
    FLAMENCO = "flamenco"


INITIAL_GENRES: tuple[DJGenre, ...] = (
    DJGenre.TECHNO,
    DJGenre.TECH_HOUSE,
    DJGenre.HOUSE,
    DJGenre.REGGAETON,
    DJGenre.POP_ROCK,
    DJGenre.MUSICA_ESPANOLA,
    DJGenre.FIESTA,
    DJGenre.FLAMENCO,
)

GENRE_LABELS: dict[DJGenre, str] = {
    DJGenre.TECHNO: "Techno",
    DJGenre.HARD_TECHNO: "Hard techno",
    DJGenre.TEKKNO: "Tekkno",
    DJGenre.TECH_HOUSE: "Tech house",
    DJGenre.HOUSE: "House",
    DJGenre.HOUSE_REGGAETON: "House reggaetón",
    DJGenre.REGGAETON: "Reguetón",
    DJGenre.POP_ROCK: "Pop / Rock",
    DJGenre.MUSICA_ESPANOLA: "Música española",
    DJGenre.FIESTA: "Fiesta",
    DJGenre.FLAMENCO: "Flamenco",
}


@dataclass(frozen=True)
class GenreMixProfile:
    bpm_min: float
    bpm_max: float
    default_bpm: float
    beats_per_bar: int
    phrase_bars: int
    transition_bars: float
    max_tempo_stretch_pct: float
    eq_strategy: str
    transition_style: str
    energy_curve: str
    low_cut_swap: bool
    filter_type: Literal["none", "highpass", "lowpass", "bandpass"]
    crossfade_curve: Literal["equal_power", "linear", "sharp_cut"]


GENRE_PROFILES: dict[DJGenre, GenreMixProfile] = {
    DJGenre.TECHNO: GenreMixProfile(
        128.0, 142.0, 134.0, 4, 16, 16.0, 4.5,
        "HPF progresivo + swap de graves cada 4 compases; medios/hi-hats estables.",
        "Long phrase blend hipnótico sobre kick/hi-hat sin cortes bruscos.",
        "Sostenida y ascendente con tensión progresiva.",
        True, "highpass", "equal_power",
    ),
    DJGenre.HARD_TECHNO: GenreMixProfile(
        145.0, 165.0, 155.0, 4, 8, 4.0, 4.5,
        "Swap de kick/sub-grave en cierre de frase con filtro highpass en pista saliente.",
        "Rave kick phrase swap con transiciones firmes y alta presión rítmica.",
        "Alta intensidad sostenida con golpes de impacto.",
        True, "highpass", "sharp_cut",
    ),
    DJGenre.TEKKNO: GenreMixProfile(
        150.0, 185.0, 165.0, 4, 8, 4.0, 5.0,
        "Bandpass/HPF rápido + swap de graves en frase completa.",
        "Industrial phrase lock slam sincronizado a la frase.",
        "Continua de alta velocidad con picos marcados.",
        True, "bandpass", "sharp_cut",
    ),
    DJGenre.TECH_HOUSE: GenreMixProfile(
        124.0, 131.0, 127.0, 4, 8, 8.0, 5.0,
        "Swap de sub-grave en beat 1 del compás 5; filtro paso bajo en pista saliente.",
        "Groove lock quirúrgico de 8 compases con énfasis en percusión y bajo.",
        "Rítmica constante con picos en drops percusivos.",
        True, "lowpass", "equal_power",
    ),
    DJGenre.HOUSE: GenreMixProfile(
        120.0, 128.0, 124.0, 4, 8, 8.0, 5.5,
        "Mezcla armónica suave de medios/agudos y relevo de graves en frase completa.",
        "Blend cálido y musical preservando acordes, pianos y vocales.",
        "Fluida, orgánica y armónica.",
        True, "lowpass", "equal_power",
    ),
    DJGenre.HOUSE_REGGAETON: GenreMixProfile(
        96.0, 124.0, 112.0, 4, 4, 4.0, 6.5,
        "Corte limpio de low-end en caída de dembow hacia four-on-the-floor.",
        "Dembow to four-on-the-floor transition en frase de 4 compases.",
        "Ascendente con cambio de pulso rítmico.",
        True, "highpass", "equal_power",
    ),
    DJGenre.REGGAETON: GenreMixProfile(
        90.0, 102.0, 95.0, 4, 4, 4.0, 6.5,
        "Key Lock activo; entrada sin graves ni medios/agudos altos, relevo en últimos 4 tiempos + Echo Tail.",
        "Mezcla corta (2-4 compases) por frases de 4/8/16 tiempos evitando choque vocal.",
        "Percusión dembow firme con cortes limpios y tensión en estribillos.",
        True, "highpass", "sharp_cut",
    ),
    DJGenre.POP_ROCK: GenreMixProfile(
        95.0, 145.0, 120.0, 4, 4, 2.0, 7.0,
        "Evitar choques vocales/guitarras; fundido cruzado en outro instrumental/batería.",
        "Transición estructurada en cierre de estrofa/estribillo con tempo alineado.",
        "Dinámica por bloques de himnos y tempos medios.",
        False, "lowpass", "linear",
    ),
    DJGenre.MUSICA_ESPANOLA: GenreMixProfile(
        96.0, 128.0, 112.0, 4, 8, 4.0, 7.5,
        "Respeto de dinámica vocal y percusión acústica/latina; cruce limpio en cierres.",
        "Encadenado rítmico-melódico respetando cadencias y estribillos reconocibles.",
        "Progresiva desde medios tiempos hacia temas corales de mayor impulso.",
        False, "none", "equal_power",
    ),
    DJGenre.FIESTA: GenreMixProfile(
        115.0, 135.0, 126.0, 4, 4, 2.0, 8.5,
        "Transiciones rápidas y enérgicas con subida de gancho y corte en clímax.",
        "Quick-mix / swap dinámico de 2 a 4 compases para mantener máxima tensión.",
        "Alta energía continua con picos frecuentes.",
        True, "highpass", "sharp_cut",
    ),
    DJGenre.FLAMENCO: GenreMixProfile(
        85.0, 140.0, 112.0, 4, 3, 3.0, 4.0,
        "Sin estiramiento agresivo de tempo; cruce en cierre de compás/remate de guitarra.",
        "Sincronía por compás y remate rítmico preservando aire expresivo y dinámica.",
        "Dramática y ascendente hacia el remate/bulería o cierre.",
        False, "none", "equal_power",
    ),
}


CAMELOT_WHEEL: dict[str, tuple[int, str]] = {
    f"{n}{letter}": (n, letter)
    for n in range(1, 13)
    for letter in ("A", "B")
}


def normalize_camelot(code: str | None) -> str | None:
    if not code:
        return None
    cleaned = code.strip().upper()
    return cleaned if cleaned in CAMELOT_WHEEL else None


def camelot_score(key_a: str | None, key_b: str | None) -> float:
    na = normalize_camelot(key_a)
    nb = normalize_camelot(key_b)
    if na is None or nb is None:
        # Tonalidad desconocida: prior neutro, no penaliza ni premia.
        return 0.65
    if na == nb:
        return 1.0
    num_a, let_a = CAMELOT_WHEEL[na]
    num_b, let_b = CAMELOT_WHEEL[nb]
    diff = min(abs(num_a - num_b), 12 - abs(num_a - num_b))
    if diff == 1 and let_a == let_b:
        return 0.92
    if diff == 0 and let_a != let_b:
        return 0.88
    if diff == 2 and let_a == let_b:
        return 0.72
    return max(0.20, 0.55 - diff * 0.08)


def normalize_bpm_to_genre(bpm: float | None, profile: GenreMixProfile) -> float | None:
    if bpm is None or not math.isfinite(bpm) or bpm <= 0:
        return None
    adjusted = float(bpm)
    while adjusted < profile.bpm_min:
        adjusted *= 2.0
    while adjusted > profile.bpm_max:
        adjusted /= 2.0
    if adjusted < profile.bpm_min:
        return None
    return round(adjusted, 2)


_IGNORED_GENRE_VALUES = frozenset({"", "--", "desconocido", "unknown", "sin genero", "n/a", "n/d"})

GENRE_TAG_ALIASES: dict[DJGenre, tuple[str, ...]] = {
    DJGenre.TECHNO: (
        "techno",
        "melodic techno",
        "peak time techno",
        "acid techno",
        "minimal techno",
        "raw techno",
        "hypnotic techno",
        "driving techno",
    ),
    DJGenre.HARD_TECHNO: (
        "hard techno",
        "hardtechno",
        "schranz",
        "industrial techno",
        "hard dance",
    ),
    DJGenre.TEKKNO: (
        "tekkno",
        "tekno",
        "hardtek",
        "frenchcore",
        "tribe",
        "rave tekno",
    ),
    DJGenre.TECH_HOUSE: (
        "tech house",
        "tech-house",
        "minimal tech house",
    ),
    DJGenre.HOUSE: (
        "house",
        "deep house",
        "progressive house",
        "electro house",
        "melodic house",
        "afro house",
        "funky house",
        "disco & dance",
        "classic house",
    ),
    DJGenre.HOUSE_REGGAETON: (
        "house reggaeton",
        "latin house",
        "moombahton",
        "reggaeton house",
        "dembow house",
    ),
    DJGenre.REGGAETON: (
        "reggaeton",
        "regueton",
        "reggaeton moderno",
        "reggaeton clasico",
        "trapeton",
        "urbano",
        "dembow",
        "perreo",
        "latin urban",
    ),
    DJGenre.POP_ROCK: (
        "pop",
        "rock",
        "pop / rock",
        "pop rock",
        "indie",
        "indie rock",
        "alternative",
        "synthpop",
    ),
    DJGenre.MUSICA_ESPANOLA: (
        "musica espanola",
        "pop espanol",
        "rumba",
        "rumba catalana",
        "flamenco pop",
    ),
    DJGenre.FIESTA: (
        "fiesta",
        "party",
        "dance",
        "disco",
        "disco & dance",
        "pop",
        "reggaeton",
        "hits",
    ),
    DJGenre.FLAMENCO: (
        "flamenco",
        "flamenco fusion",
        "buleria",
        "sevillanas",
        "rumba flamenca",
    ),
}


def normalize_genre_text(value: str | None) -> str:
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(value))
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"\s+", " ", ascii_only.strip().lower())
    return "" if cleaned in _IGNORED_GENRE_VALUES else cleaned


def matches_genre_tags(
    genre_tag: str | None,
    subgenre_tag: str | None,
    target_genre: DJGenre,
    custom_tags: list[str] | None = None,
) -> bool:
    candidates = [normalize_genre_text(genre_tag), normalize_genre_text(subgenre_tag)]
    candidates = [c for c in candidates if c]
    if not candidates:
        return False

    if custom_tags:
        normalized_custom = [normalize_genre_text(tag) for tag in custom_tags]
        normalized_custom = [tag for tag in normalized_custom if tag]
        if normalized_custom:
            return any(c == tag for c in candidates for tag in normalized_custom)

    aliases = GENRE_TAG_ALIASES.get(target_genre, ())
    return any(c in aliases for c in candidates)
