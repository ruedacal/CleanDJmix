"""Planificación pura de AutoDj: normalización de registros, selección, secuenciación armónica y cues. Sin E/S."""

from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass
from typing import Any

from services.autodj.models import (
    MixMode,
    SessionTrack,
    TrackCueMarker,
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
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_UNTITLED = "Sin título"
_DURATION_MAX_SEC = 36000.0

_HOT_CUE_PALETTE: dict[int, tuple[str, str]] = {
    1: ("Primer Golpe (Intro)", "#ef4444"),
    2: ("Hi-Hats / Percusión", "#f97316"),
    3: ("Bassline / Groove", "#eab308"),
    4: ("Break 1 (Parón)", "#22c55e"),
    5: ("Drop 1 (Clímax)", "#06b6d4"),
    6: ("Break 2 (Re-Build)", "#3b82f6"),
    7: ("Drop 2 (Segundo Clímax)", "#a855f7"),
    8: ("Inicio Outro (Mix Out)", "#ec4899"),
}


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
    downbeat_sec = _clean_downbeat_sec(
        _first(record, "first_downbeat_ms", "trim_start_ms"),
        duration_sec,
    )
    lufs = _clean_lufs(_first(record, "lufs", "integrated_lufs", "loudness_lufs"))
    hot_cues = _extract_hot_cues(record.get("cues"), duration_sec)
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
        first_downbeat_sec=downbeat_sec,
        lufs=lufs,
        hot_cues=hot_cues,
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
    mix_mode: MixMode = "extended",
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
            clipped_pct = min(max(raw_pct, -limit), limit)
            tempo_pct = round(clipped_pct, 2)
            tempo_ratio = round(1.0 + clipped_pct / 100.0, 6)

        effective_src_bpm = source_bpm if source_bpm is not None else master_bpm
        src_beat_sec = 60.0 / max(effective_src_bpm, 50.0)
        src_bar_sec = src_beat_sec * profile.beats_per_bar
        src_phrase_sec = src_bar_sec * profile.phrase_bars
        src_trans_sec = src_bar_sec * profile.transition_bars

        duration = track.duration_sec
        anchor = min(max(0.0, track.first_downbeat_sec), max(0.0, duration - src_bar_sec))
        gain_trim_db = (
            round(min(6.0, max(-6.0, -9.0 - track.lufs)), 2)
            if track.lufs is not None
            else 0.0
        )

        if mix_mode == "extended":
            cue1_extended = _pick_extended_intro_cue(track, anchor, src_bar_sec, duration) if index == 0 else None
            cue2_extended = _pick_extended_entry_cue(track, anchor, phrase_sec, duration) if index > 0 else None
            if cue1_extended is not None:
                cue_in, cue_in_label = cue1_extended
            elif cue2_extended is not None:
                cue_in, cue_in_label = cue2_extended
            else:
                cue_in = round(anchor, 3) if index == 0 else round(min(anchor + phrase_sec, duration * 0.15), 3)
                cue_in_label = "Kick / Intro" if index == 0 else "Intro / Groove"
            cue8_extended = _pick_extended_outro_cue(track, cue_in, transition_sec, duration)
            if cue8_extended is not None:
                cue_out, cue_out_label = cue8_extended
            else:
                usable = max(duration - cue_in, transition_sec * 2.0)
                phrases = max(2, int(usable // phrase_sec))
                cue_out = round(min(duration, cue_in + phrases * phrase_sec), 3)
                cue_out_label = "Outro Mix"
            transition_start = round(
                min(cue_out, max(cue_in + bar_sec, cue_out - transition_sec)), 3
            )
        else:
            cue_in, cue_in_label = _pick_structural_cue_in(
                track, index, anchor, src_phrase_sec, src_bar_sec, duration
            )
            cue_out, cue_out_label = _pick_structural_cue_out(
                track, cue_in, anchor, src_phrase_sec, src_trans_sec, src_bar_sec, duration, mix_mode
            )
            transition_start = round(
                min(cue_out, max(cue_in + src_bar_sec, cue_out - src_trans_sec)), 3
            )

        transition_duration = round(max(0.0, min(cue_out - transition_start, src_trans_sec if mix_mode != "extended" else transition_sec)), 3)
        eq_swap = (
            round(transition_start + transition_duration * 0.5, 3)
            if profile.low_cut_swap
            else None
        )

        resolved_hot_cues = (
            list(track.hot_cues)
            if track.hot_cues
            else _synthesize_structural_hot_cues(duration, anchor, src_bar_sec, src_phrase_sec)
        )
        annotated_hot_cues = _annotate_hot_cue_roles(
            resolved_hot_cues,
            cue_in=cue_in,
            transition_start=transition_start,
            cue_out=cue_out,
            tolerance_sec=max(1.2, src_beat_sec * 2.0),
        )

        following = tracks[index + 1] if index < last_index else None
        harmonic = _harmonic_pair(track, following)

        payload = track.model_dump()
        payload["hot_cues"] = annotated_hot_cues
        cues.append(
            TrackCuePlan(
                **payload,
                position=index + 1,
                genre_bpm=source_bpm,
                synced_bpm=master_bpm,
                tempo_adjust_pct=tempo_pct,
                tempo_ratio=tempo_ratio,
                harmonic_to_next=harmonic,
                beat_duration_sec=round(beat_sec, 4),
                source_beat_sec=round(src_beat_sec, 4),
                beats_per_bar=profile.beats_per_bar,
                phrase_duration_sec=round(phrase_sec, 4),
                cue_in_sec=cue_in,
                cue_out_sec=cue_out,
                cue_in_label=cue_in_label,
                cue_out_label=cue_out_label,
                gain_trim_db=gain_trim_db,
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


def _clean_downbeat_sec(value: Any, duration_sec: float) -> float:
    if value is None or isinstance(value, bool) or value == "":
        return 0.0
    try:
        ms = float(str(value).strip().replace(",", "."))
    except ValueError:
        return 0.0
    if not math.isfinite(ms) or ms <= 0.0:
        return 0.0
    sec = ms / 1000.0
    if sec >= duration_sec * 0.5:
        return 0.0
    return round(sec, 3)


def _clean_lufs(value: Any) -> float | None:
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        lufs = float(str(value).strip().replace(",", "."))
    except ValueError:
        return None
    if not math.isfinite(lufs) or lufs > 0.0 or lufs < -60.0:
        return None
    return round(lufs, 2)


def _extract_hot_cues(raw_cues: Any, duration_sec: float) -> list[TrackCueMarker]:
    if not isinstance(raw_cues, list):
        return []
    markers: list[TrackCueMarker] = []
    for item in raw_cues:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        try:
            cue_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if cue_id < 1:
            continue
        pos_ms = item.get("pos_ms")
        pos_sec_raw = item.get("pos_sec")
        try:
            if pos_ms is not None:
                pos_sec = float(pos_ms) / 1000.0
            elif pos_sec_raw is not None:
                pos_sec = float(pos_sec_raw)
            else:
                continue
        except (TypeError, ValueError):
            continue
        if not math.isfinite(pos_sec) or pos_sec < 0.0 or pos_sec >= duration_sec:
            continue
        default_name, default_color = _HOT_CUE_PALETTE.get(cue_id, (f"Cue {cue_id}", "#06b6d4"))
        name = _text(item.get("short_name") or item.get("name"), 120) or default_name
        raw_color = _text(item.get("color"), 20)
        color = raw_color if (raw_color and _HEX_COLOR_RE.match(raw_color)) else default_color
        raw_bar = item.get("bar")
        bar: int | None = None
        if raw_bar is not None and not isinstance(raw_bar, bool):
            try:
                b_int = int(raw_bar)
                if b_int >= 1:
                    bar = b_int
            except (TypeError, ValueError):
                pass
        markers.append(
            TrackCueMarker(
                id=cue_id,
                name=name,
                pos_sec=round(pos_sec, 3),
                color=color,
                bar=bar,
            )
        )
        if len(markers) >= 16:
            break
    markers.sort(key=lambda m: (m.pos_sec, m.id))
    return markers


def _synthesize_structural_hot_cues(
    duration_sec: float,
    anchor: float,
    src_bar_sec: float,
    src_phrase_sec: float,
) -> list[TrackCueMarker]:
    if duration_sec <= 0.5 or src_bar_sec <= 0.1:
        return []
    usable = max(0.5, duration_sec - anchor)
    total_bars = max(8, int(usable / src_bar_sec))
    plan_bars: list[tuple[int, int]] = [(1, 0)]

    p2_bar = 16 if total_bars >= 48 else 8
    plan_bars.append((2, p2_bar))

    p3_bar = 32 if total_bars >= 96 else (24 if total_bars >= 64 else 16)
    if p3_bar - plan_bars[-1][1] >= 8 and p3_bar <= total_bars - 8:
        plan_bars.append((3, p3_bar))

    p4_bar = 64 if total_bars >= 144 else (48 if total_bars >= 96 else (32 if total_bars >= 64 else 24))
    if p4_bar - plan_bars[-1][1] >= 8 and p4_bar <= total_bars - 8:
        plan_bars.append((4, p4_bar))

    p5_bar = 96 if total_bars >= 160 else (80 if total_bars >= 144 else (64 if total_bars >= 96 else (48 if total_bars >= 64 else 32)))
    if p5_bar - plan_bars[-1][1] >= 8 and p5_bar <= total_bars - 8:
        plan_bars.append((5, p5_bar))

    p6_bar = 128 if total_bars >= 176 else (112 if total_bars >= 144 else (96 if total_bars >= 128 else None))
    if p6_bar is not None and (p6_bar - plan_bars[-1][1] >= 16) and (total_bars - p6_bar >= 24):
        plan_bars.append((6, p6_bar))

    last_b = plan_bars[-1][1]
    if total_bars - last_b >= 32:
        p7_bar = last_b + 16
        if p7_bar <= total_bars - 16:
            plan_bars.append((7, p7_bar))

    last_b = plan_bars[-1][1]
    outro_b = int((total_bars - 16) / 8) * 8
    if outro_b - last_b >= 16 and outro_b <= total_bars - 8:
        plan_bars.append((8, outro_b))
    elif total_bars - last_b >= 16:
        p_out = last_b + 16
        if p_out <= total_bars - 8:
            plan_bars.append((8, p_out))

    markers: list[TrackCueMarker] = []
    guard_sec = max(0.5, min(6.0 * src_bar_sec, duration_sec * 0.15))
    for cue_id, bar_offset in plan_bars:
        pos_sec = round(anchor + bar_offset * src_bar_sec, 3)
        if pos_sec < 0.0 or pos_sec >= duration_sec - (0.05 if cue_id == 1 else guard_sec):
            continue
        default_name, default_color = _HOT_CUE_PALETTE.get(cue_id, (f"Cue {cue_id}", "#06b6d4"))
        markers.append(
            TrackCueMarker(
                id=cue_id,
                name=default_name,
                pos_sec=pos_sec,
                color=default_color,
                bar=bar_offset + 1,
            )
        )
    return markers


def _annotate_hot_cue_roles(
    hot_cues: list[TrackCueMarker],
    *,
    cue_in: float,
    transition_start: float,
    cue_out: float,
    tolerance_sec: float,
) -> list[TrackCueMarker]:
    if not hot_cues:
        return []
    targets = [
        ("cue_in", cue_in),
        ("cue_out", cue_out),
        ("mix_start", transition_start),
    ]
    assigned: dict[int, str] = {}
    for role_name, target_sec in targets:
        best_idx: int | None = None
        best_dist = tolerance_sec + 1e-9
        for i, cue in enumerate(hot_cues):
            if i in assigned:
                continue
            dist = abs(cue.pos_sec - target_sec)
            if dist <= tolerance_sec and dist < best_dist:
                best_dist = dist
                best_idx = i
        if best_idx is not None:
            assigned[best_idx] = role_name
    return [
        cue.model_copy(update={"role": assigned.get(i)})
        for i, cue in enumerate(hot_cues)
    ]


def _pick_extended_intro_cue(
    track: SessionTrack,
    anchor: float,
    src_bar_sec: float,
    duration: float,
) -> tuple[float, str] | None:
    cue1 = next((c for c in track.hot_cues if c.id == 1), None)
    if cue1 and 0.0 <= cue1.pos_sec <= min(duration * 0.15, anchor + src_bar_sec * 4):
        return round(cue1.pos_sec, 3), cue1.name
    return None


def _pick_extended_entry_cue(
    track: SessionTrack,
    anchor: float,
    phrase_sec: float,
    duration: float,
) -> tuple[float, str] | None:
    cues_by_id = {c.id: c for c in track.hot_cues}
    for cid in (2, 3):
        cue = cues_by_id.get(cid)
        if cue and anchor <= cue.pos_sec <= min(duration * 0.25, anchor + phrase_sec * 2.0):
            return round(cue.pos_sec, 3), cue.name
    return None


def _pick_extended_outro_cue(
    track: SessionTrack,
    cue_in: float,
    transition_sec: float,
    duration: float,
) -> tuple[float, str] | None:
    cue8 = next((c for c in track.hot_cues if c.id == 8), None)
    if cue8 and cue8.pos_sec >= max(cue_in + transition_sec * 1.5, duration * 0.55):
        return round(cue8.pos_sec, 3), cue8.name
    return None


def _pick_structural_cue_in(
    track: SessionTrack,
    index: int,
    anchor: float,
    src_phrase_sec: float,
    src_bar_sec: float,
    duration: float,
) -> tuple[float, str]:
    cues_by_id = {c.id: c for c in track.hot_cues}
    if index == 0:
        cue1 = cues_by_id.get(1)
        if cue1 and 0.0 <= cue1.pos_sec <= min(duration * 0.15, anchor + src_bar_sec * 4):
            return round(cue1.pos_sec, 3), cue1.name
        return round(anchor, 3), "Kick / Intro"
    for cid in (2, 3):
        cue = cues_by_id.get(cid)
        if cue and anchor <= cue.pos_sec <= min(duration * 0.30, anchor + src_phrase_sec * 2.5):
            return round(cue.pos_sec, 3), cue.name
    candidate = anchor + src_phrase_sec
    if candidate < duration * 0.25:
        return round(candidate, 3), "Hi-Hats / Frase"
    return round(anchor, 3), "Intro Beat 1"


def _pick_structural_cue_out(
    track: SessionTrack,
    cue_in: float,
    anchor: float,
    src_phrase_sec: float,
    src_trans_sec: float,
    src_bar_sec: float,
    duration: float,
    mix_mode: MixMode,
) -> tuple[float, str]:
    min_playable = min(duration, cue_in + max(src_trans_sec * 2.0, src_phrase_sec * (2 if mix_mode == "quick" else 3)))
    target_window = 95.0 if mix_mode == "quick" else 175.0
    max_playable = min(duration, max(min_playable, cue_in + target_window))

    cues_by_id = {c.id: c for c in track.hot_cues}
    preferred_ids = (6, 5, 7, 8) if mix_mode == "quick" else (7, 8, 6, 5)
    for cid in preferred_ids:
        cue = cues_by_id.get(cid)
        if cue and min_playable <= cue.pos_sec <= min(duration, max_playable + src_phrase_sec):
            # Alinear a frase exacta respecto al downbeat si está cerca
            return round(cue.pos_sec, 3), cue.name

    usable = max(max_playable - cue_in, src_trans_sec * 2.0)
    phrases = max(2, int(usable // max(src_phrase_sec, src_bar_sec * 2.0)))
    cue_out = min(duration, cue_in + phrases * src_phrase_sec)
    if cue_out <= cue_in + src_bar_sec:
        cue_out = min(duration, max(cue_in + src_bar_sec * 2.0, duration * 0.85))
    return round(cue_out, 3), "Cierre Frase" if mix_mode == "club" else "Quick Drop Mix"
