"""Puente servidor -> interfaz sin dependencias de Eel.

``@expose`` registra una función invocable desde la interfaz por
``POST /api/rpc/<nombre>``. ``ui.<evento>(...)`` envía un ``rpc_callback``
por el WebSocket de telemetría; si no hay emisor fijado, es un no-op.
"""

from typing import Callable, Dict, Optional

_registro: Dict[str, Callable] = {}
_emisor: Optional[Callable[[str, tuple], None]] = None


def expose(fn: Callable) -> Callable:
    _registro[fn.__name__] = fn
    return fn


def registro() -> Dict[str, Callable]:
    return _registro


def fijar_emisor(emisor: Callable[[str, tuple], None]) -> None:
    global _emisor
    _emisor = emisor


class _Interfaz:
    def __getattr__(self, nombre: str):
        if nombre.startswith("_"):
            raise AttributeError(nombre)

        def _emitir(*args):
            if _emisor is not None:
                _emisor(nombre, args)

        return _emitir


ui = _Interfaz()
