"""Acceso remoto (tablet/móvil en LAN): token de sesión efímero.

Solo activo con ``--remote``. Entonces cada petición a ``/api``, ``/ws`` o ``/previews``
debe presentar el token en ``X-Session-Token`` o en ``?token=``.
"""

import secrets
from urllib.parse import parse_qs

_estado = {"remoto": False, "token": secrets.token_hex(24)}


def activar_modo_remoto() -> None:
    _estado["remoto"] = True


def modo_remoto() -> bool:
    return _estado["remoto"]


def token_sesion() -> str:
    return _estado["token"]


def token_valido(token: str) -> bool:
    return bool(token) and secrets.compare_digest(token, _estado["token"])


class ExigirTokenRemoto:
    """Middleware ASGI: en modo remoto rechaza /api y /ws sin token válido."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not _estado["remoto"]:
            return await self.app(scope, receive, send)
        ruta = scope.get("path", "")
        if not ruta.startswith(("/api/", "/ws/", "/previews/")):
            return await self.app(scope, receive, send)

        cabeceras = dict(scope.get("headers", []))
        token = cabeceras.get(b"x-session-token", b"").decode("latin-1")
        if not token:
            consulta = parse_qs(scope.get("query_string", b"").decode("latin-1"))
            token = consulta.get("token", [""])[0]

        if token_valido(token):
            return await self.app(scope, receive, send)

        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        cuerpo = b'{"status":"error","msg":"Token de sesi\\u00f3n inv\\u00e1lido o ausente."}'
        await send({
            "type": "http.response.start",
            "status": 403,
            "headers": [(b"content-type", b"application/json")],
        })
        await send({"type": "http.response.body", "body": cuerpo})
