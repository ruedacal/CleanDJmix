"""Caso de uso de planificación de sesiones AutoDj sobre fuentes locales."""

from __future__ import annotations

from services.autodj.models import SessionRequest, SessionResponse, SessionTrack
from services.autodj.planner import (
    build_session_cues,
    filter_tracks_by_genre,
    normalize_record,
    select_tracks,
    sequence_tracks,
)
from services.autodj.profiles import GENRE_LABELS, GENRE_PROFILES


def create_session(request: SessionRequest) -> SessionResponse:
    profile = GENRE_PROFILES[request.genre]
    normalized: list[SessionTrack] = []
    skipped = 0
    for record in request.records:
        track = normalize_record(record)
        if track is None:
            skipped += 1
        else:
            normalized.append(track)

    use_genre_filter = bool(request.filter_by_genre or (request.genre_filter and len(request.genre_filter) > 0))
    pool = filter_tracks_by_genre(normalized, request.genre, request.genre_filter) if use_genre_filter else normalized
    genre_excluded = len(normalized) - len(pool)

    selected = select_tracks(pool, profile, request.target_track_count)
    ordered = sequence_tracks(selected, profile) if request.reorder_harmonic else selected
    plan = build_session_cues(
        ordered,
        profile,
        request.master_bpm_override,
        mix_mode=request.mix_mode,
    )

    warnings: list[str] = []
    if skipped > 0:
        warnings.append(f"{skipped} registros omitidos: sin ruta válida o sin duración")
    if genre_excluded > 0:
        warnings.append(f"{genre_excluded} pistas omitidas por filtro de género")
    if plan.master_bpm_is_default:
        warnings.append(
            f"No hay BPM conocidos; se usa el BPM por defecto del género ({plan.master_bpm})."
        )

    shortfall_reason: str | None = None
    if len(selected) < request.target_track_count:
        shortfall_reason = (
            f"Solo hay {len(selected)} pistas válidas de {request.target_track_count} solicitadas"
        )

    return SessionResponse(
        genre=request.genre,
        genre_label=GENRE_LABELS[request.genre],
        mix_mode=request.mix_mode,
        master_bpm=plan.master_bpm,
        master_bpm_is_default=plan.master_bpm_is_default,
        total_est_sec=plan.total_est_sec,
        requested_count=request.target_track_count,
        returned_count=len(plan.cues),
        shortfall_reason=shortfall_reason,
        warnings=warnings,
        tracks=plan.cues,
    )
