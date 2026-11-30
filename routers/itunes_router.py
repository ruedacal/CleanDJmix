# routers/itunes_router.py
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from routers.spotify_router import _json_body
from services.itunes_service import iTunesService

router = APIRouter(tags=["itunes"])
itunes_service = iTunesService()


@router.post("/api/itunes/library")
async def load_library(request: Request):
    data = await _json_body(request)
    xml_path = data.get("xml_path")

    if not xml_path:
        return JSONResponse({"error": "Ruta del archivo XML de iTunes requerida"}, status_code=400)

    result = itunes_service.parse_library_xml(xml_path)
    return JSONResponse(result, status_code=200 if result.get("success") else 400)
