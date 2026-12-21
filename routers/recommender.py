from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from services.recommender_service import (
    DEFAULT_RECOMMENDATION_LIMIT,
    MAX_RECOMMENDATION_LIMIT,
    recommender_service,
)

router = APIRouter(tags=["recommender"])


class LiveRecommenderRequest(BaseModel):
    current_track: Optional[Dict[str, Any]] = None
    candidate_tracks: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=2500)
    limit: int = Field(default=DEFAULT_RECOMMENDATION_LIMIT, ge=1, le=MAX_RECOMMENDATION_LIMIT)


@router.get("/api/recommender/status")
async def get_recommender_live_status():
    """Detección ligera de sesión DJ activa externa (Copilot / Serato / ProDJLink / OS2L)."""
    live = recommender_service.detect_live_state()
    return {"status": "ok", **live}


@router.get("/api/recommender/live")
async def get_live_recommendations(
    limit: int = Query(default=DEFAULT_RECOMMENDATION_LIMIT, ge=1, le=MAX_RECOMMENDATION_LIMIT),
):
    """Obtiene pista actual en vivo y hasta 10 pistas recomendadas desde fuentes locales."""
    return recommender_service.build_live_payload(limit=limit)


@router.post("/api/recommender/live")
async def post_live_recommendations(req: LiveRecommenderRequest):
    """Calcula top-10 recomendaciones en vivo combinando deck activo + colección/carpeta abierta."""
    return recommender_service.build_live_payload(
        current_track=req.current_track,
        candidate_tracks=req.candidate_tracks,
        limit=req.limit,
    )
