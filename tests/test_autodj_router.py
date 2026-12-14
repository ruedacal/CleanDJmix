"""Pruebas HTTP mínimas del router FastAPI de AutoDj."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers.autodj import router as autodj_router


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(autodj_router)
    return TestClient(app)


def test_get_autodj_genres_returns_200_and_initial_genres():
    client = _client()
    res = client.get("/api/autodj/genres")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "success"
    assert len(body["genres"]) == 8
    first = body["genres"][0]
    assert {"value", "label", "default_bpm", "bpm_min", "bpm_max"} <= set(first.keys())
    assert "tag_aliases" in first
    assert len(body["all_genres"]) == 11


def test_post_autodj_session_returns_200():
    client = _client()
    payload = {
        "genre": "techno",
        "records": [
            {"path": "/m/a.flac", "title": "Alpha", "bpm": "134.00", "k": "8A", "genre": "Techno", "duration": "5:00"},
            {"path": "/m/b.flac", "title": "Beta", "bpm": "135.00", "k": "9A", "genre": "Techno", "duration": "4:30"},
            {"path": "/m/c.flac", "title": "Gamma", "bpm": "124.00", "k": "8A", "genre": "House", "duration": "4:30"},
        ],
        "target_track_count": 3,
        "filter_by_genre": True,
    }
    res = client.post("/api/autodj/session", json=payload)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "success"
    assert body["data"]["returned_count"] == 2
    assert body["data"]["genre"] == "techno"


def test_post_autodj_session_invalid_genre_returns_422():
    client = _client()
    res = client.post("/api/autodj/session", json={"genre": "invalid_genre", "records": []})
    assert res.status_code == 422
