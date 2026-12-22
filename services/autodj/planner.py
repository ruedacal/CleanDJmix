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
_REGGAETON_EXTENDED_RE = re.compile(
    r"\b(?:extended|club\s*mix|intro(?:\s*(?:edit|clean|outro|8|16))?|dj\s*edit|clean\s*intro|mambo\s*intro|outro)\b",
    re.IGNORECASE,
)
_UNTITLED = "Sin título"
_DURATION_MAX_SEC = 36000.0
_REGGAETON_SWEET_MIN = 92.0
_REGGAETON_SWEET_MAX = 98.0
_REGGAETON_SWEET_DEFAULT = 95.0


def _is_reggaeton_profile(profile: GenreMixProfile) -> bool:
    return (
        profile.bpm_min == 90.0
        and profile.bpm_max == 102.0
        and profile.crossfade_curve == "sharp_cut"
    )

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
    version_type = _text(_first(record, "version_type"), 60)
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
        version_type=version_type,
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

    is_reg = _is_reggaeton_profile(profile)

    def rank_key(item: tuple[int, SessionTrack]) -> tuple[int, float, int]:
        index, track = item
        if is_reg:
            if track.bpm is None:
                return (3, 0.0, index)
            if _REGGAETON_SWEET_MIN <= track.bpm <= _REGGAETON_SWEET_MAX:
                return (0, abs(track.bpm - _REGGAETON_SWEET_DEFAULT), index)
            if profile.bpm_min <= track.bpm <= profile.bpm_max:
                return (1, abs(track.bpm - _REGGAETON_SWEET_DEFAULT), index)
            genre_bpm = normalize_bpm_to_genre(track.bpm, profile)
            if genre_bpm is not None:
                return (2, abs(genre_bpm - _REGGAETON_SWEET_DEFAULT), index)
            return (3, 0.0, index)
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

    is_reggaeton = _is_reggaeton_profile(profile)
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

        reg_edition: str | None = None
        trans_technique: str | None = None
        vocal_hint: str | None = None
        echo_out_sec: float | None = None
        loop_base_bars: int | None = None

        if is_reggaeton:
            (
                cue_in,
                cue_in_label,
                cue_out,
                cue_out_label,
                transition_start,
                transition_duration,
                eq_swap,
                reg_edition,
                trans_technique,
                vocal_hint,
                echo_out_sec,
                loop_base_bars,
                resolved_hot_cues,
            ) = _plan_reggaeton_track(
                track=track,
                index=index,
                anchor=anchor,
                duration=duration,
                src_beat_sec=src_beat_sec,
                src_bar_sec=src_bar_sec,
                tempo_pct=tempo_pct,
                mix_mode=mix_mode,
            )
        else:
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
                key_lock=True,
                reggaeton_edition=reg_edition,
                transition_technique=trans_technique,
                vocal_safe_hint=vocal_hint,
                echo_out_sec=echo_out_sec,
                loop_base_bars=loop_base_bars,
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
    if _is_reggaeton_profile(profile):
        if current_bpm is None or candidate_bpm is None:
            tempo = 0.5
        else:
            diff = abs(current_bpm - candidate_bpm)
            tempo = max(0.0, 1.0 - diff / 10.0)
            if diff > 4.5:
                tempo *= 0.6
        fits_sweet = (
            candidate.bpm is not None
            and _REGGAETON_SWEET_MIN <= candidate.bpm <= _REGGAETON_SWEET_MAX
        )
        cur_e = current.energy if current.energy is not None else 75
        cand_e = candidate.energy if candidate.energy is not None else 75
        energy_flow = max(0.0, 1.0 - abs(cand_e - cur_e) / 40.0)
        return 0.44 * harmonic + 0.36 * tempo + 0.08 * energy_flow + (0.12 if fits_sweet else 0.0)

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


def _detect_reggaeton_edition(
    track: SessionTrack,
    anchor: float,
    src_bar_sec: float,
) -> str:
    """Distingue edición Extended/Intro de versión Original/Radio en reggaetón."""
    hint_text = " ".join(
        p for p in (track.version_type, track.name, track.path) if p
    )
    if hint_text and _REGGAETON_EXTENDED_RE.search(hint_text):
        return "extended"
    cue2 = next((c for c in track.hot_cues if c.id == 2), None)
    if cue2 and "vocal" in (cue2.name or "").lower() and cue2.pos_sec >= anchor + 6.0 * src_bar_sec:
        return "extended"
    if track.duration_sec >= 275.0:
        return "extended"
    return "original"


def _synthesize_reggaeton_hot_cues(
    duration_sec: float,
    anchor: float,
    src_bar_sec: float,
    edition: str,
) -> list[TrackCueMarker]:
    """Genera marcas quirúrgicas de reggaetón: beat útil, entrada vocal, coro, loop y cierre."""
    if duration_sec <= 0.5 or src_bar_sec <= 0.1:
        return []
    usable = max(0.5, duration_sec - anchor)
    total_bars = max(8, int(usable / src_bar_sec))
    is_ext = edition == "extended"

    if is_ext:
        candidates = [
            (1, 0, "Beat Útil (Intro Dembow)"),
            (2, 8 if total_bars >= 32 else 4, "Entrada Vocal"),
            (3, 16 if total_bars >= 48 else 12, "Pre-Coro / Frase"),
            (4, 24 if total_bars >= 64 else 16, "Coro / Estribillo 1"),
            (5, 40 if total_bars >= 80 else 24, "Drop / Mambo Dembow"),
            (6, 56 if total_bars >= 96 else 32, "Coro 2 (Quick Mix)"),
            (7, max(24, total_bars - 16), "Base Rítmica (Loop 4T)"),
            (8, max(28, int((total_bars - 8) / 4) * 4), "Outro Instrumental (Mix Out)"),
        ]
    else:
        candidates = [
            (1, 0, "Beat Útil (Golpe 1)"),
            (2, 2 if total_bars >= 16 else 1, "Entrada Vocal"),
            (3, 8 if total_bars >= 24 else 4, "Coro / Estribillo 1"),
            (4, 16 if total_bars >= 40 else 8, "Estrofa 2 (Cierre Frase)"),
            (5, 24 if total_bars >= 56 else 12, "Coro 2 / Clímax"),
            (6, max(12, total_bars - 12), "Corte / Golpe Percusión"),
            (7, max(14, total_bars - 8), "Base Rítmica (Loop Out)"),
            (8, max(16, int((total_bars - 4) / 4) * 4), "Cierre Vocal (Echo Out)"),
        ]

    markers: list[TrackCueMarker] = []
    guard_sec = max(0.4, min(2.0 * src_bar_sec, duration_sec * 0.08))
    prev_bar = -1
    for cue_id, bar_offset, name in candidates:
        if bar_offset <= prev_bar and cue_id != 1:
            continue
        pos_sec = round(anchor + bar_offset * src_bar_sec, 3)
        if pos_sec < 0.0 or pos_sec >= duration_sec - (0.05 if cue_id == 1 else guard_sec):
            continue
        prev_bar = bar_offset
        _, color = _HOT_CUE_PALETTE.get(cue_id, (name, "#06b6d4"))
        markers.append(
            TrackCueMarker(
                id=cue_id,
                name=name,
                pos_sec=pos_sec,
                color=color,
                bar=bar_offset + 1,
            )
        )
    return markers


def _plan_reggaeton_track(
    *,
    track: SessionTrack,
    index: int,
    anchor: float,
    duration: float,
    src_beat_sec: float,
    src_bar_sec: float,
    tempo_pct: float | None,
    mix_mode: MixMode,
) -> tuple[
    float,
    str,
    float,
    str,
    float,
    float,
    float | None,
    str,
    str,
    str,
    float | None,
    int | None,
    list[TrackCueMarker],
]:
    """Calcula cues cortos y sin choque vocal propios del reggaetón moderno."""
    edition = _detect_reggaeton_edition(track, anchor, src_bar_sec)
    hot_cues = (
        list(track.hot_cues)
        if track.hot_cues
        else _synthesize_reggaeton_hot_cues(duration, anchor, src_bar_sec, edition)
    )
    cues_by_id = {c.id: c for c in hot_cues}

    # Nunca alargar transiciones como en House/Techno: 4 compases (Extended), 2 compases (Original) o 1 compás (Quick).
    if mix_mode == "quick":
        target_trans_bars = 1.0 if edition == "original" else 2.0
    elif edition == "extended":
        target_trans_bars = 4.0
    else:
        target_trans_bars = 2.0 if duration >= 150.0 else 1.0

    # Cue de entrada: siempre en Beat Útil antes de la vocal para no encimar estribillos.
    cue1 = cues_by_id.get(1)
    if cue1 and 0.0 <= cue1.pos_sec <= min(duration * 0.20, anchor + src_bar_sec * 4.0):
        cue_in = round(cue1.pos_sec, 3)
        cue_in_label = cue1.name if index > 0 else f"{cue1.name} (Arranque)"
    else:
        cue_in = round(anchor, 3)
        cue_in_label = "Beat Útil (Intro Dembow)" if edition == "extended" else "Beat Útil (Golpe 1)"

    # Cue de salida cuantizado en bloques de 4 compases (métricas de 4/8/16 tiempos).
    trans_sec_target = target_trans_bars * src_bar_sec
    min_playable = min(duration, cue_in + max(trans_sec_target + src_bar_sec, src_bar_sec * 4.0))
    if mix_mode == "quick":
        max_window = 95.0
    elif mix_mode == "extended":
        max_window = duration - cue_in
    else:
        max_window = min(duration - cue_in, 210.0)
    max_playable = min(duration, max(min_playable, cue_in + max_window))

    cue_out: float | None = None
    cue_out_label = "Outro Instrumental" if edition == "extended" else "Cierre Vocal (Echo Out)"
    preferred_out_ids = (6, 8, 5, 7) if mix_mode == "quick" else (8, 7, 6, 5)
    for cid in preferred_out_ids:
        cand = cues_by_id.get(cid)
        if cand and min_playable <= cand.pos_sec <= max_playable:
            # Cuantizar salida a bloque de 4 compases sobre el beat útil para no cortar frases a medias.
            bars_from_in = max(4, round((cand.pos_sec - cue_in) / src_bar_sec / 4.0) * 4)
            quantized = min(duration, cue_in + bars_from_in * src_bar_sec)
            if quantized >= min_playable:
                cue_out = round(quantized, 3)
                cue_out_label = cand.name
                break

    if cue_out is None:
        usable = max(src_bar_sec * 4.0, max_playable - cue_in)
        blocks_4bar = max(1, int(usable // (src_bar_sec * 4.0)))
        cue_out = round(min(duration, cue_in + blocks_4bar * 4.0 * src_bar_sec), 3)
        if cue_out <= cue_in + src_bar_sec:
            cue_out = round(duration, 3)

    actual_trans_sec = min(trans_sec_target, max(src_beat_sec * 2.0, (cue_out - cue_in) * 0.45))
    transition_start = round(max(cue_in + src_bar_sec * 0.5, min(cue_out - src_beat_sec, cue_out - actual_trans_sec)), 3)
    transition_start = min(cue_out, max(cue_in, transition_start))
    transition_duration = round(max(0.0, cue_out - transition_start), 3)

    # Cambio de graves exactamente en los últimos 4 tiempos antes de retirar el canal saliente.
    four_beats_sec = 4.0 * src_beat_sec
    eq_swap = round(max(transition_start, cue_out - four_beats_sec), 3)

    stretch_mag = abs(tempo_pct or 0.0)
    if edition == "extended" and mix_mode != "quick" and stretch_mag <= 4.0:
        trans_technique = "EQ Clásica + Handoff Vocal (4 compases · Swap 4T)"
        echo_out_sec = None
        loop_base_bars = None
        vocal_hint = "Solo 1 voz activa (atenuación vocal hasta relevo) · Swap graves últimos 4T · Key Lock ON"
    elif edition == "original":
        trans_technique = "Handoff Vocal Exclusivo (2T-8T) + Loop Intro + Eco Salida"
        echo_out_sec = round(max(transition_start, cue_out - 2.0 * src_beat_sec), 3)
        loop_base_bars = 1
        vocal_hint = "Base entrante en loop sin vocal + corte vocal saliente con Echo Out · Cero choque · Key Lock ON"
    else:
        trans_technique = "EQ Corta (2-4T) + Handoff Vocal + Eco de Salida"
        echo_out_sec = round(max(transition_start, cue_out - 2.5 * src_beat_sec), 3)
        loop_base_bars = 1 if mix_mode == "quick" else None
        vocal_hint = "Cierre de frase 4/8/16T con Echo Out · Relevo vocal limpio · Swap 4T · Key Lock ON"

    return (
        cue_in,
        cue_in_label,
        cue_out,
        cue_out_label,
        transition_start,
        transition_duration,
        eq_swap,
        edition,
        trans_technique,
        vocal_hint,
        echo_out_sec,
        loop_base_bars,
        hot_cues,
    )
