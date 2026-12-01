import pytest
from fastapi.testclient import TestClient

import server_api
import services.audit_service as audit_service
from services.audit_service import AuditCacheDB
from services.genre_classifier_service import GenreClassifierDSP


SIG = {
    "bpm": 150.0, "crest_factor_db": 7.5, "sub_rumble_ratio": 0.36,
    "kick_punch_ratio": 0.28, "harsh_industrial_ratio": 0.055,
    "flatness_mid": 0.44, "centroid_hz": 2700.0,
}


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    ruta = str(tmp_path / "audit.db")
    monkeypatch.setattr(audit_service, "AuditCacheDB", lambda *a, **k: AuditCacheDB(ruta))
    monkeypatch.setattr(
        GenreClassifierDSP, "classify_track",
        classmethod(lambda cls, fp, known_bpm=0.0: {"signature": SIG}),
    )
    return ruta


@pytest.fixture
def cliente(db_path):
    return TestClient(server_api.app)


def test_endpoint_rechaza_par_no_mapeado(cliente):
    r = cliente.post("/api/genre/label", json={"filepath": "/m/a.mp3", "genre": "Inventado", "subgenre": "Nada"})
    assert r.status_code == 422


def test_endpoint_guarda_etiqueta_de_usuario(cliente, db_path):
    r = cliente.post("/api/genre/label", json={"filepath": "/m/a.mp3", "genre": "TECHNO", "subgenre": "Hard Techno"})
    assert r.status_code == 200
    assert AuditCacheDB(db_path).get_genre_label("/m/a.mp3") == {
        "genre": "TECHNO", "subgenre": "Hard Techno", "source": "user",
    }


def test_sugerencias_taxonomia_coinciden_por_subgenero(cliente):
    r = cliente.get("/api/genre/taxonomy", params={"q": "hard tech"})
    assert r.status_code == 200
    pares = [(s["genre"], s["subgenre"]) for s in r.json()["suggestions"]]
    assert ("TECHNO", "Hard Techno") in pares


def test_sugerencias_taxonomia_consulta_vacia(cliente):
    r = cliente.get("/api/genre/taxonomy", params={"q": "   "})
    assert r.json() == {"suggestions": []}
