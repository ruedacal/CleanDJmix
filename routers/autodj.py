from fastapi import APIRouter

from application.autodj_session import create_session
from services.autodj.models import SessionRequest
from services.autodj.profiles import (
    DJGenre,
    GENRE_LABELS,
    GENRE_PROFILES,
    GENRE_TAG_ALIASES,
    INITIAL_GENRES,
)

router = APIRouter(tags=["autodj"])


def _serialize_genre(genre: DJGenre) -> dict:
    profile = GENRE_PROFILES[genre]
    return {
        "value": genre.value,
        "label": GENRE_LABELS[genre],
        "default_bpm": profile.default_bpm,
        "bpm_min": profile.bpm_min,
        "bpm_max": profile.bpm_max,
        "beats_per_bar": profile.beats_per_bar,
        "phrase_bars": profile.phrase_bars,
        "transition_bars": profile.transition_bars,
        "max_tempo_stretch_pct": profile.max_tempo_stretch_pct,
        "eq_strategy": profile.eq_strategy,
        "transition_style": profile.transition_style,
        "energy_curve": profile.energy_curve,
        "low_cut_swap": profile.low_cut_swap,
        "filter_type": profile.filter_type,
        "crossfade_curve": profile.crossfade_curve,
        "tag_aliases": list(GENRE_TAG_ALIASES.get(genre, ())),
    }


@router.get("/api/autodj/genres")
def api_autodj_genres():
    return {
        "status": "success",
        "genres": [_serialize_genre(g) for g in INITIAL_GENRES],
        "all_genres": [_serialize_genre(g) for g in DJGenre],
    }


@router.post("/api/autodj/session")
def api_autodj_session(req: SessionRequest):
    return {"status": "success", "data": create_session(req).model_dump(mode="json")}
