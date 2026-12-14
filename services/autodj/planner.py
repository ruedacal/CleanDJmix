"""Planificación pura de AutoDj: normalización de registros, selección, secuenciación armónica y cues. Sin E/S."""

from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass
from typing import Any

from services.autodj.models import (
    SessionTrack,
    TrackCuePlan,
)
from services.autodj.profiles import (
    DJGenre,
    GenreMixProfile,
    camelot_score,
    matches_genre_tags,
    normalize_bpm_to_genre,
    normalize_camelot,
    normalize_genre_text,
)

_UNKNOWN_TOKENS = frozenset({"", "--"})
_DURATION_RE = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2})$")
_UNTITLED = "Sin título"
_DURATION_MAX_SEC = 36000.0


@dataclass(frozen=True)
class CuePlan:
    master_bpm: float
    master_bpm_is_default: bool
    total_est_sec: float
    cues: list[TrackCuePlan]


def _first(record: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = record.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            if value.strip() in _UNKNOWN_TOKENS:
                continue
        elif str(value).strip() in _UNKNOWN_TOKENS:
            continue
        return value
    return None


def _stem(path: str) -> str:
    return re.split(r"[\\/]", path)[-1].rsplit(".", 1)[0].strip() or _UNTITLED


def _duration_sec(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        sec = float(value)
    else:
        match = _DURATION_RE.match(str(value).strip())
        if not match:
            return None
        hours_str, mins_str, secs_str = match.groups()
        hours = int(hours_str) if hours_str is not None else 0
        mins = int(mins_str)
        secs = int(secs_str)
        if secs >= 60 or (hours_str is not None and mins >= 60):
            return None
        sec = float(hours * 3600 + mins * 60 + secs)
    if not math.isfinite(sec) or sec <= 0.0 or sec > _DURATION_MAX_SEC:
        return None
    return round(sec, 3)


def normalize_record(record: dict[str, Any]) -> SessionTrack | None:
    if not isinstance(record, dict):
        return None
    path = _text(_first(record, "path", "file_path", "f", "filename"), 1000)
    if path is None:
        return None
    duration_sec = _duration_sec(_first(record, "duration_sec", "duration"))
    if duration_sec is None:
        return None
    name = _text(_first(record, "title", "t", "name"), 300) or _stem(path)[:300]
    artist = _text(_first(record, "artist", "a"), 300)
    bpm = _clean_bpm(_first(record, "bpm", "b"))
    camelot = normalize_camelot(_text(_first(record, "initialkey", "camelot", "key", "k"), 16))
    genre = _clean_genre_label(_first(record, "genre", "g"))
    subgenre = _clean_genre_label(_first(record, "subgenre", "sg"))
    energy = _clean_pct(_first(record, "e", "energy", "energy_pct"))
    danceability = _clean_pct(_first(record, "dance", "danceability", "dance_pct"))
    intensity = _clean_pct(_first(record, "arousal", "intensity", "groove"))
    if intensity is None and energy is not None:
        d_ref = danceability if danceability is not None else energy
        intensity = min(100, int(round(energy * 0.7 + d_ref * 0.3)))
    valence = _clean_pct(_first(record, "valence", "positivity"))
    if valence is None and energy is not None:
        valence = 65 if (camelot and camelot.endswith("B")) else 45
    fmt = _text(_first(record, "format"), 20)
    if fmt is None and "." in path:
        ext = path.rsplit(".", 1)[-1].strip().upper()
        if 1 < len(ext) <= 10:
            fmt = ext[:20]
    elif fmt is not None:
        fmt = fmt.upper()
    cover = _text(_first(record, "cover"), 1200)
    return SessionTrack(
        path=path,
        name=name,
        artist=artist,
        duration_sec=duration_sec,
        bpm=bpm,
        camelot=camelot,
        genre=genre,
        subgenre=subgenre,
        energy=energy,
        danceability=danceability,
        intensity=intensity,
        valence=valence,
        format=fmt,
        cover=cover,
    )


def filter_tracks_by_genre(
    tracks: list[SessionTrack],
    genre: DJGenre,
    custom_tags: list[str] | None = None,
) -> list[SessionTrack]:
    return [
        track
        for track in tracks
        if matches_genre_tags(track.genre, track.subgenre, genre, custom_tags)
    ]


def select_tracks(
    tracks: list[SessionTrack],
    profile: GenreMixProfile,
    target_count: int,
) -> list[SessionTrack]:
    if target_count <= 0:
        return []
    seen_paths: set[str] = set()
    unique: list[SessionTrack] = []
    for track in tracks:
        if track.path in seen_paths:
            continue
        seen_paths.add(track.path)
        unique.append(track)

    def rank_key(item: tuple[int, SessionTrack]) -> tuple[int, float, int]:
        index, track = item
        if track.bpm is not None and profile.bpm_min <= track.bpm <= profile.bpm_max:
            return (0, abs(track.bpm - profile.default_bpm), index)
        genre_bpm = normalize_bpm_to_genre(track.bpm, profile)
        if genre_bpm is not None:
            return (1, abs(genre_bpm - profile.default_bpm), index)
        return (2, 0.0, index)

    ranked = sorted(enumerate(unique), key=rank_key)
    return [track for _, track in ranked[:target_count]]


def sequence_tracks(tracks: list[SessionTrack], profile: GenreMixProfile) -> list[SessionTrack]:
    if len(tracks) <= 1:
        return list(tracks)
    genre_bpms = [normalize_bpm_to_genre(track.bpm, profile) for track in tracks]

    def start_key(index: int) -> tuple[bool, float, int]:
        bpm = genre_bpms[index]
        distance = abs((bpm if bpm is not None else profile.default_bpm) - profile.default_bpm)
        return (bpm is None, distance, index)

    remaining = list(range(len(tracks)))
    current = min(remaining, key=start_key)
    remaining.remove(current)
    order = [current]
    while remaining:
        previous = order[-1]
        following = max(
            remaining,
            key=lambda j: (
                _transition_score(tracks[previous], tracks[j], genre_bpms[previous], genre_bpms[j], profile),
                -j,
            ),
        )
        remaining.remove(following)
        order.append(following)
    return [tracks[index] for index in order]


def build_session_cues(
    tracks: list[SessionTrack],
    profile: GenreMixProfile,
    master_bpm_override: float | None = None,
) -> CuePlan:
    genre_bpms = [normalize_bpm_to_genre(track.bpm, profile) for track in tracks]
    known_bpms = [bpm for bpm in genre_bpms if bpm is not None]
    if master_bpm_override is not None:
        master_bpm, master_is_default = round(float(master_bpm_override), 2), False
    elif known_bpms:
        master_bpm, master_is_default = round(statistics.median(known_bpms), 2), False
    else:
        master_bpm, master_is_default = profile.default_bpm, True

    if not tracks:
        return CuePlan(master_bpm, master_is_default, 0.0, [])

    beat_sec = 60.0 / max(master_bpm, 60.0)
    bar_sec = beat_sec * profile.beats_per_bar
    phrase_sec = bar_sec * profile.phrase_bars
    transition_sec = bar_sec * profile.transition_bars
    last_index = len(tracks) - 1
    cues: list[TrackCuePlan] = []
    timeline = 0.0

    for index, track in enumerate(tracks):
        source_bpm = genre_bpms[index]
        tempo_pct: float | None = None
        tempo_ratio: float | None = None
        if source_bpm is not None:
            raw_pct = (master_bpm - source_bpm) / source_bpm * 100.0
            limit = profile.max_tempo_stretch_pct
            tempo_pct = round(min(max(raw_pct, -limit), limit), 2)
            tempo_ratio = round(1.0 + tempo_pct / 100.0, 6)

        duration = track.duration_sec
        cue_in = 0.0 if index == 0 else round(min(phrase_sec, duration * 0.15), 3)
        usable = max(duration - cue_in, transition_sec * 2.0)
        phrases = max(2, int(usable // phrase_sec))
        cue_out = round(min(duration, cue_in + phrases * phrase_sec), 3)
        transition_start = round(
            min(cue_out, max(cue_in + bar_sec, cue_out - transition_sec)), 3
        )
        transition_duration = round(min(transition_sec, cue_out - transition_start), 3)
        eq_swap = (
            round(transition_start + transition_duration * 0.5, 3)
            if profile.low_cut_swap
            else None
        )

        following = tracks[index + 1] if index < last_index else None
        harmonic = _harmonic_pair(track, following)

        cues.append(
            TrackCuePlan(
                **track.model_dump(),
                position=index + 1,
                genre_bpm=source_bpm,
                synced_bpm=master_bpm,
                tempo_adjust_pct=tempo_pct,
                tempo_ratio=tempo_ratio,
                harmonic_to_next=harmonic,
                beat_duration_sec=round(beat_sec, 4),
                phrase_duration_sec=round(phrase_sec, 4),
                cue_in_sec=cue_in,
                cue_out_sec=cue_out,
                transition_start_sec=transition_start,
                transition_duration_sec=transition_duration,
                eq_low_swap_sec=eq_swap,
                filter_type=profile.filter_type,
                crossfade_curve=profile.crossfade_curve,
            )
        )
        timeline += max(beat_sec * 4.0, transition_start - cue_in)

    total = round(timeline + transition_sec, 2)
    return CuePlan(master_bpm, master_is_default, total, cues)


def _transition_score(
    current: SessionTrack,
    candidate: SessionTrack,
    current_bpm: float | None,
    candidate_bpm: float | None,
    profile: GenreMixProfile,
) -> float:
    harmonic = camelot_score(current.camelot, candidate.camelot)
    if current_bpm is None or candidate_bpm is None:
        tempo = 0.5
    else:
        tempo = max(0.0, 1.0 - abs(current_bpm - candidate_bpm) / 18.0)
    # Prefiere BPM que ya encajan en el rango del género sin doblar ni dividir.
    fits_genre = candidate.bpm is not None and profile.bpm_min <= candidate.bpm <= profile.bpm_max
    return 0.50 * harmonic + 0.35 * tempo + (0.15 if fits_genre else 0.0)


def _harmonic_pair(track: SessionTrack, following: SessionTrack | None) -> float | None:
    if following is None:
        return None
    if normalize_camelot(track.camelot) is None or normalize_camelot(following.camelot) is None:
        return None
    return round(camelot_score(track.camelot, following.camelot), 2)


def _text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    clean = str(value).strip()
    return clean[:limit] or None


def _clean_bpm(value: Any) -> float | None:
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        bpm = float(str(value).strip().replace(",", "."))
    except ValueError:
        return None
    return bpm if math.isfinite(bpm) and 40.0 < bpm <= 240.0 else None


def _clean_genre_label(value: Any) -> str | None:
    cleaned = _text(value, 120)
    if cleaned is None:
        return None
    return cleaned if normalize_genre_text(cleaned) else None


def _clean_pct(value: Any) -> int | None:
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        num = float(str(value).strip().replace(",", "."))
    except ValueError:
        return None
    if not math.isfinite(num) or num < 0.0:
        return None
    if 0.0 < num <= 1.0:
        num *= 100.0
    if num > 100.0:
        return None
    return int(round(num))
