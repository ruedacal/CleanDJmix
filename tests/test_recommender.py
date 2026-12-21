import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers.recommender import router as recommender_router
from services.copilot.engine import CopilotEngine
from services.recommender_service import RecommenderService, extract_dj_placement


def _make_candidates(count: int = 14):
    keys = ["8A", "9A", "8B", "7A", "10A", "8A", "2A", "9B", "8A", "7B", "11A", "8A", "9A", "4A"]
    genres = ["Techno", "Techno", "Tech House", "Techno", "Hard Techno", "Techno", "House", "Techno", "Techno", "Minimal", "Trance", "Techno", "Techno", "Pop"]
    bpms = [132.0, 131.5, 129.0, 133.0, 138.0, 132.2, 120.0, 131.0, 132.0, 127.0, 140.0, 132.5, 130.5, 100.0]
    tracks = []
    for i in range(count):
        k = keys[i % len(keys)]
        g = genres[i % len(genres)]
        b = bpms[i % len(bpms)]
        tracks.append(
            {
                "id": f"trk_{i}",
                "path": f"/Users/admin/Music/FLACs/track_{i:02d}.flac",
                "title": f"Track {i:02d}",
                "artist": f"Artist {i:02d}",
                "bpm": b,
                "key": k,
                "genre": g,
                "subgenre": "Raw Techno" if g == "Techno" else g,
                "energy": 78 + (i % 15),
                "danceability": 74 + (i % 16),
                "mood": "Peak Time" if i % 2 == 0 else "Hipnótico",
                "duration": "5:30",
                "comment": f"Estructura: Intro 32b -> Drop c.17 -> Break c.33 -> Outro 32b. Ubicación DJ: Zona {i + 1} del bloque.",
            }
        )
    return tracks


def test_recommender_idle_when_no_deck_playing(tmp_path):
    svc = RecommenderService(
        saved_library_path=str(tmp_path / "missing.json"),
        audit_db_path=str(tmp_path / "missing.db"),
    )
    eng = CopilotEngine()
    try:
        payload = svc.build_live_payload(engine_instance=eng)
        assert payload["status"] == "ok"
        assert payload["is_djing"] is False
        assert payload["source"] == "IDLE"
        assert payload["current_track"] is None
        assert payload["recommendations"] == []
    finally:
        eng._running = False


def test_recommender_app_deck_top_10_fields_and_exclusion(tmp_path):
    svc = RecommenderService(
        saved_library_path=str(tmp_path / "missing.json"),
        audit_db_path=str(tmp_path / "missing.db"),
    )
    candidates = _make_candidates(15)
    # Incluir la pista actualmente sonando en candidatos para verificar exclusión
    current = dict(candidates[0])
    current.update({"is_playing": True, "source": "APP_DECK", "elapsed_sec": 90.0, "duration_sec": 330.0})

    payload = svc.build_live_payload(current_track=current, candidate_tracks=candidates, limit=10)
    assert payload["is_djing"] is True
    assert payload["source"] == "APP_DECK"
    assert payload["current_track"]["remaining_sec"] == 240.0
    assert payload["current_track"]["elapsed_sec"] == 90.0
    assert len(payload["recommendations"]) == 10

    returned_paths = {r["path"] for r in payload["recommendations"]}
    assert candidates[0]["path"] not in returned_paths

    top = payload["recommendations"][0]
    for required in (
        "title",
        "artist",
        "camelot",
        "bpm",
        "energy",
        "danceability",
        "mood",
        "dj_placement",
        "cover",
        "match_score",
    ):
        assert required in top and top[required] not in (None, ""), f"Falta campo {required}"
    assert top["cover"].startswith("/cover?path=")
    assert "Zona" in top["dj_placement"]
    assert payload["recommendations"][-1]["match_score"] <= top["match_score"]


def test_recommender_detects_copilot_deck_and_serato_live(tmp_path):
    svc = RecommenderService(
        saved_library_path=str(tmp_path / "missing.json"),
        audit_db_path=str(tmp_path / "missing.db"),
    )
    eng = CopilotEngine()
    try:
        # Caso 1: Deck 2 tocando en vivo
        eng.state.master_deck = 2
        d2 = eng.state.decks[2]
        d2.is_playing = True
        d2.title = "Live Cabin Track"
        d2.artist = "Live DJ"
        d2.bpm = 132.0
        d2.effective_bpm = 132.0
        d2.key = "8A"
        d2.duration_sec = 300.0
        d2.elapsed_sec = 120.0
        d2.remaining_sec = 180.0

        eng.loaded_library_tracks = _make_candidates(12)
        payload = svc.build_live_payload(engine_instance=eng)
        assert payload["is_djing"] is True
        assert payload["current_track"]["title"] == "Live Cabin Track"
        assert payload["current_track"]["remaining_sec"] == 180.0
        assert len(payload["recommendations"]) == 10

        # Caso 2: Serato abierto con historial activo sin flag MIDI play
        d2.is_playing = False
        d2.title = ""
        d1 = eng.state.decks[1]
        d1.title = "Serato Session Track"
        d1.artist = "Serato Artist"
        d1.bpm = 130.0
        d1.key = "9A"
        d1.duration_sec = 250.0
        d1.elapsed_sec = 50.0
        d1.remaining_sec = 200.0
        d1._serato_entry_id = 77
        eng._serato_watcher_status = SimpleNamespace(is_open=True, app_id="serato", app_name="Serato DJ Pro")

        live_state = eng.get_live_state()
        live_state["platform_mode"] = "serato"
        live_state["is_app_open"] = True
        detected = svc.detect_live_state(copilot_state=live_state, engine_instance=eng)
        assert detected["is_djing"] is True
        assert detected["source"] == "SERATO_LIVE"
        assert detected["current_track"]["title"] == "Serato Session Track"
        assert detected["current_track"]["remaining_sec"] == 200.0
    finally:
        eng._running = False


def test_recommender_extract_dj_placement_formats():
    full_comment = {
        "comment": "Estructura: Intro 32b -> Drop c.17 -> Break c.33 -> Outro 32b. Ubicación DJ: Hora punta después del breakdown."
    }
    res = extract_dj_placement(full_comment)
    assert "Hora punta después del breakdown" in res
    assert "Intro 32b -> Drop c.17" in res

    legacy_comment = {"comment": "[132.00 BPM | 8A | CAÑA] Intro 32b • Drop contundente • Outro 64b", "recomendacion_dj": "Peak Time"}
    res_legacy = extract_dj_placement(legacy_comment)
    assert "Intro 32b" in res_legacy and "Peak Time" in res_legacy

    fallback = extract_dj_placement({}, mood_info={"fase_badge": "CLÍMAX", "recomendacion": "Bloque principal"}, cues=[{"name": "Cue 1", "time": "00:32"}])
    assert "Bloque principal" in fallback and "Cue 1" in fallback


def test_recommender_dedupes_saved_library_and_handles_unknown_key(tmp_path):
    lib_file = tmp_path / "saved_library.json"
    rows = _make_candidates(6)
    rows.append({"path": rows[0]["path"], "title": "Duplicada", "artist": "Otro", "bpm": "125.00", "key": "--"})
    rows.append({"path": "/Users/admin/Music/unknown_key.flac", "title": "Mystery", "artist": "Anon", "bpm": "128.00", "key": "--"})
    lib_file.write_text(json.dumps({"active_id": "lib1", "libraries": [{"id": "lib1", "name": "Club", "tracks": rows}]}), encoding="utf-8")

    svc = RecommenderService(saved_library_path=str(lib_file), audit_db_path=str(tmp_path / "missing.db"))
    collected = svc.collect_candidates(engine_instance=SimpleNamespace(loaded_library_tracks=[]))
    paths = [c["path"] for c in collected]
    assert len(paths) == 7
    mystery = next(c for c in collected if c["title"] == "Mystery")
    assert mystery["camelot"] == "--"


def test_recommender_router_endpoints():
    app = FastAPI()
    app.include_router(recommender_router)
    client = TestClient(app)

    status_res = client.get("/api/recommender/status")
    assert status_res.status_code == 200
    assert status_res.json()["status"] == "ok"
    assert isinstance(status_res.json()["is_djing"], bool)

    live_get = client.get("/api/recommender/live")
    assert live_get.status_code == 200

    candidates = _make_candidates(12)
    current = dict(candidates[0])
    current.update({"is_playing": True, "source": "AUTODJ", "elapsed_sec": 60.0, "duration_sec": 240.0})

    live_post = client.post(
        "/api/recommender/live",
        json={"current_track": current, "candidate_tracks": candidates, "limit": 10},
    )
    assert live_post.status_code == 200
    body = live_post.json()
    assert body["is_djing"] is True
    assert body["source"] == "AUTODJ"
    assert body["current_track"]["remaining_sec"] == 180.0
    assert len(body["recommendations"]) == 10
