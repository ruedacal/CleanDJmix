"""
Política CORS centralizada para el servidor local.

Reglas (de más a menos específica):
1. Sin cabecera ``Origin`` (petición no-navegador o same-origin): nada que autorizar.
2. Origen explícito en ``ALLOWED_ORIGINS`` (lista separada por comas).
3. Host del origen local/loopback o protocolo de escritorio (Tauri).
4. Host del origen igual al host que sirvió la petición (modo LAN / tablet).

Cualquier otro origen no recibe ``Access-Control-Allow-Origin`` y el navegador
bloqueará la lectura de la respuesta.
"""

from __future__ import annotations

import os
from typing import Iterable, Optional
from urllib.parse import urlparse

# Hosts considerados siempre locales.
_HOSTS_LOCALES = frozenset(
    {"localhost", "127.0.0.1", "::1", "0.0.0.0", "tauri.localhost"}
)

_CABECERAS_PERMITIDAS = "X-Session-Token, Content-Type, Range, Authorization"


def origenes_permitidos_por_entorno() -> set[str]:
    """Orígenes extra declarados en ``ALLOWED_ORIGINS`` (coma-separados)."""
    raw = os.environ.get("ALLOWED_ORIGINS", "")
    return {origen.strip() for origen in raw.split(",") if origen.strip()}


def origen_permitido(
    origin: str,
    server_name: str = "",
    extra: Optional[Iterable[str]] = None,
) -> bool:
    """Devuelve True si el navegador puede leer respuestas desde ``origin``."""
    if not isinstance(origin, str):
        return False
    if origin == "":
        return True  # sin Origin: no es una petición cross-origin de navegador
    if extra and origin in extra:
        return True
    if origin in origenes_permitidos_por_entorno():
        return True
    try:
        host = (urlparse(origin).hostname or "").lower()
    except Exception:
        return False
    if not host:
        # "Origin: null" (file://, iframes sandbox) no se considera de confianza.
        return False
    if host in _HOSTS_LOCALES:
        return True
    return bool(server_name) and host == str(server_name).lower()


def aplicar_cabeceras_cors(request=None, response=None,
                           cabeceras_permitidas: str = _CABECERAS_PERMITIDAS) -> None:
    """Aplica las cabeceras CORS a la respuesta Bottle actual."""
    if request is None or response is None:
        import bottle  # import perezoso: permite testear sin Bottle instalado

        request = request if request is not None else bottle.request
        response = response if response is not None else bottle.response

    origin = request.environ.get("HTTP_ORIGIN", "") or ""
    server_name = request.environ.get("SERVER_NAME", "") or ""
    if not isinstance(origin, str):
        origin = ""
    if not isinstance(server_name, str):
        server_name = ""

    if origin and origen_permitido(origin, server_name):
        response.set_header("Access-Control-Allow-Origin", origin)

    response.set_header("Access-Control-Allow-Methods", "GET, HEAD, POST, OPTIONS")
    response.set_header("Access-Control-Allow-Headers", cabeceras_permitidas)
    response.set_header("Vary", "Origin")
