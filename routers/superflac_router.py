# routers/superflac_router.py
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from routers.spotify_router import _json_body
from services.superflac_service import SuperFlacService

router = APIRouter(tags=["superflac"])
flac_service = SuperFlacService()


@router.post("/api/superflac/analyze")
async def analyze_track(request: Request):
    data = await _json_body(request)
    file_path = data.get("path")

    if not file_path:
        return JSONResponse({"error": "Ruta de archivo requerida"}, status_code=400)

    result = flac_service.analyze_flac_file(file_path)
    return JSONResponse(result, status_code=200 if result.get("success") else 400)
