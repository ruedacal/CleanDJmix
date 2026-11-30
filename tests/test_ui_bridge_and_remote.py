import pytest
from fastapi.testclient import TestClient

from infrastructure import ui_bridge
from server import remote


@pytest.fixture
def cliente_remoto():
    import server_api
    remote._estado["remoto"] = True
    try:
        yield TestClient(server_api.app)
    finally:
        remote._estado["remoto"] = False


@pytest.fixture
def cliente_local():
    import server_api
    remote._estado["remoto"] = False
    return TestClient(server_api.app)


def test_expose_registra_funcion_por_nombre():
    @ui_bridge.expose
    def funcion_de_prueba_rpc(valor):
        return valor * 2

    assert ui_bridge.registro()["funcion_de_prueba_rpc"](3) == 6
    ui_bridge.registro().pop("funcion_de_prueba_rpc")


def test_ui_emite_evento_al_emisor_fijado():
    recibidos = []
    ui_bridge.fijar_emisor(lambda nombre, args: recibidos.append((nombre, args)))
    try:
        ui_bridge.ui.actualizar_progreso_batch(50, "mitad")
    finally:
        ui_bridge.fijar_emisor(None)
    assert recibidos == [("actualizar_progreso_batch", (50, "mitad"))]


def test_ui_sin_emisor_es_noop():
    ui_bridge.fijar_emisor(None)
    assert ui_bridge.ui.log_to_console("hola") is None


def test_ui_no_expone_atributos_privados():
    with pytest.raises(AttributeError):
        ui_bridge.ui._privado


def test_modo_local_no_exige_token(cliente_local):
    assert cliente_local.get("/api/health").status_code == 200


def test_modo_remoto_rechaza_sin_token(cliente_remoto):
    r = cliente_remoto.get("/api/health")
    assert r.status_code == 403


def test_modo_remoto_acepta_token_en_cabecera(cliente_remoto):
    r = cliente_remoto.get("/api/health", headers={"X-Session-Token": remote.token_sesion()})
    assert r.status_code == 200


def test_modo_remoto_acepta_token_en_query(cliente_remoto):
    r = cliente_remoto.get(f"/api/health?token={remote.token_sesion()}")
    assert r.status_code == 200


def test_modo_remoto_protege_previews(cliente_remoto):
    assert cliente_remoto.get("/previews/no_existe.mp3").status_code == 403


def test_token_incorrecto_se_rechaza(cliente_remoto):
    r = cliente_remoto.get("/api/health", headers={"X-Session-Token": "x" * 48})
    assert r.status_code == 403


def test_rpc_desconocido_devuelve_404(cliente_local):
    r = cliente_local.post("/api/rpc/no_existe_xyz", json={"args": []})
    assert r.status_code in (404, 503)


def test_ruta_bottle_sigue_servida():
    import server_api
    rutas = {getattr(r, "path", "") for r in server_api.app.routes}
    assert "/previews/{ruta:path}" in rutas
    assert "/api/{ruta:path}" in rutas
