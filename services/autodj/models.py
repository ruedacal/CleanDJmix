"""Modelos de entrada y salida de AutoDj."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from services.autodj.profiles import DJGenre

MAX_SESSION_TRACKS = 100
MAX_SESSION_RECORDS = 5000
MixMode = Literal["club", "quick", "extended"]


class TrackCueMarker(BaseModel):
    id: int = Field(..., ge=1)
    name: str = Field(..., min_length=1, max_length=120)
    pos_sec: float = Field(..., ge=0.0, le=36000.0)
    color: str | None = Field(default=None, max_length=20)
    bar: int | None = Field(default=None, ge=1)
    role: str | None = Field(default=None, max_length=24)


class SessionTrack(BaseModel):
    path: str = Field(..., min_length=1, max_length=1000)
    name: str = Field(..., min_length=1, max_length=300)
    artist: str | None = Field(default=None, max_length=300)
    duration_sec: float = Field(..., gt=0.0, le=36000.0)
    bpm: float | None = Field(default=None, gt=40.0, le=240.0)
    camelot: str | None = Field(default=None, max_length=3)
    genre: str | None = Field(default=None, max_length=120)
    subgenre: str | None = Field(default=None, max_length=120)
    energy: int | None = Field(default=None, ge=0, le=100)
    danceability: int | None = Field(default=None, ge=0, le=100)
    intensity: int | None = Field(default=None, ge=0, le=100)
    valence: int | None = Field(default=None, ge=0, le=100)
    format: str | None = Field(default=None, max_length=20)
    cover: str | None = Field(default=None, max_length=1200)
    first_downbeat_sec: float = Field(default=0.0, ge=0.0, le=36000.0)
    lufs: float | None = Field(default=None, ge=-60.0, le=0.0)
    version_type: str | None = Field(default=None, max_length=60)
    hot_cues: list[TrackCueMarker] = Field(default_factory=list, max_length=16)


class TrackCuePlan(SessionTrack):
    position: int = Field(..., ge=1)
    genre_bpm: float | None
    synced_bpm: float
    tempo_adjust_pct: float | None
    tempo_ratio: float | None
    harmonic_to_next: float | None
    beat_duration_sec: float
    source_beat_sec: float = Field(default=0.5, gt=0.0)
    beats_per_bar: int = Field(default=4, ge=1)
    phrase_duration_sec: float
    cue_in_sec: float
    cue_out_sec: float
    cue_in_label: str = "Intro"
    cue_out_label: str = "Outro"
    gain_trim_db: float = 0.0
    transition_start_sec: float
    transition_duration_sec: float
    eq_low_swap_sec: float | None
    filter_type: str
    crossfade_curve: str
    key_lock: bool = True
    reggaeton_edition: str | None = None
    transition_technique: str | None = None
    vocal_safe_hint: str | None = None
    echo_out_sec: float | None = None
    loop_base_bars: int | None = None


class SessionRequest(BaseModel):
    genre: DJGenre
    records: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_SESSION_RECORDS)
    target_track_count: int = Field(default=MAX_SESSION_TRACKS, ge=2, le=MAX_SESSION_TRACKS)
    master_bpm_override: float | None = Field(default=None, gt=50.0, le=240.0)
    reorder_harmonic: bool = True
    filter_by_genre: bool = False
    genre_filter: list[str] | None = Field(default=None, max_length=50)
    mix_mode: MixMode = "club"


class SessionResponse(BaseModel):
    genre: DJGenre
    genre_label: str
    mix_mode: MixMode = "club"
    master_bpm: float
    master_bpm_is_default: bool
    total_est_sec: float
    requested_count: int
    returned_count: int
    shortfall_reason: str | None = None
    warnings: list[str] = Field(default_factory=list)
    tracks: list[TrackCuePlan]
