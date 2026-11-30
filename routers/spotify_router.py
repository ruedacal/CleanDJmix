# routers/spotify_router.py
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from services.spotify_client import SpotifyService

router = APIRouter(tags=["spotify"])
spotify_service = SpotifyService()


@router.post("/api/spotify/search")
async def search_spotify_track(request: Request):
    data = await _json_body(request)
    query = data.get("query")

    if not query:
        return JSONResponse({"error": "Parámetro 'query' requerido"}, status_code=400)

    sp = spotify_service.get_client()
    if not sp:
        return JSONResponse(
            {"error": "Credenciales de Spotify no configuradas o token inválido"},
            status_code=401,
        )

    result = spotify_service.search_track(sp, query)
    if result:
        return JSONResponse({"success": True, "track": result}, status_code=200)
    return JSONResponse({"success": False, "message": "Pista no encontrada"}, status_code=404)


async def _json_body(request: Request) -> dict:
    """Equivalente a ``request.get_json() or {}`` de Flask: cuerpo vacío o inválido -> {}."""
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}
