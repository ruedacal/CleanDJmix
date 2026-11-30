"""Routers migrados de Flask a FastAPI: códigos de respuesta y montaje."""
import sys
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    sp_mod, flac_mod, itunes_mod = MagicMock(), MagicMock(), MagicMock()
    sp_mod.SpotifyService.return_value.get_client.return_value = "cli"
    sp_mod.SpotifyService.return_value.search_track.return_value = {"title": "t"}
    flac_mod.SuperFlacService.return_value.analyze_flac_file.return_value = {"success": False}
    itunes_mod.iTunesService.return_value.parse_library_xml.return_value = {"success": True}
    monkeypatch.setitem(sys.modules, "services.spotify_client", sp_mod)
    monkeypatch.setitem(sys.modules, "services.superflac_service", flac_mod)
    monkeypatch.setitem(sys.modules, "services.itunes_service", itunes_mod)
    for name in ("routers.spotify_router", "routers.superflac_router", "routers.itunes_router", "routers"):
        sys.modules.pop(name, None)
    from routers import include_all
    app = FastAPI()
    include_all(app)
    return TestClient(app)


def test_spotify_sin_query_400(client):
    assert client.post("/api/spotify/search", json={}).status_code == 400


def test_spotify_encontrada_200(client):
    r = client.post("/api/spotify/search", json={"query": "x"})
    assert r.status_code == 200 and r.json()["success"] is True


def test_flac_sin_path_400(client):
    assert client.post("/api/superflac/analyze", json={}).status_code == 400


def test_flac_fallo_400(client):
    assert client.post("/api/superflac/analyze", json={"path": "/a.flac"}).status_code == 400


def test_itunes_cuerpo_invalido_400(client):
    assert client.post("/api/itunes/library", content="no-json").status_code == 400


def test_itunes_ok_200(client):
    assert client.post("/api/itunes/library", json={"xml_path": "/x.xml"}).status_code == 200
