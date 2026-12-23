import json
import sqlite3
import time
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
        serato_db_path=str(tmp_path / "missing_serato.sqlite"),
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
        serato_db_path=str(tmp_path / "missing_serato.sqlite"),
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
        serato_db_path=str(tmp_path / "missing_serato.sqlite"),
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
    new_comment = {
        "comment": "Ubicación DJ: Hora punta después del breakdown. Estructura: Intro 32b -> Drop c.17 -> Break c.33 -> Outro 32b."
    }
    res_new = extract_dj_placement(new_comment)
    assert "Hora punta después del breakdown" in res_new
    assert "Intro 32b -> Drop c.17" in res_new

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
        json={
            "current_track": current,
            "candidate_tracks": candidates,
            "limit": 10,
            "session_elapsed_sec": 4200,
            "session_duration_min": 120,
        },
    )
    assert live_post.status_code == 200
    body = live_post.json()
    assert body["is_djing"] is True
    assert body["source"] == "AUTODJ"
    assert body["current_track"]["remaining_sec"] == 180.0
    assert len(body["recommendations"]) == 10
    assert body["session_context"]["phase"] == "explosion"
    assert body["session_context"]["duration_min"] == 120

    stale_chrono_post = client.post(
        "/api/recommender/live",
        json={
            "current_track": current,
            "candidate_tracks": candidates,
            "limit": 10,
            "session_elapsed_sec": 96360,
            "session_duration_min": 120,
        },
    )
    assert stale_chrono_post.status_code == 200
    assert stale_chrono_post.json()["session_context"]["phase"] == "cierre"


def test_recommender_replaces_zero_energy_and_unknown_genre(tmp_path):
    svc = RecommenderService(
        saved_library_path=str(tmp_path / "missing.json"),
        audit_db_path=str(tmp_path / "missing.db"),
        serato_db_path=str(tmp_path / "missing_serato.sqlite"),
    )
    norm = svc.normalize_track(
        {
            "path": "/Users/admin/Music/La Morocha.mp3",
            "title": "La Morocha",
            "artist": "Luck Ra",
            "bpm": 149.0,
            "key": "7A",
            "genre": "Desconocido",
            "energy": 0,
            "danceability": 0,
            "duration_sec": 134.0,
        }
    )
    assert norm is not None
    assert norm["energy"] >= 50
    assert norm["danceability"] >= 55
    assert norm["genre"] == ""


def test_recommender_reads_live_serato_sqlite_timing_and_deck_switch(tmp_path):
    serato_db = tmp_path / "master.sqlite"
    now = time.time()
    with sqlite3.connect(serato_db) as conn:
        conn.execute(
            """
            CREATE TABLE history_entry (
                id INTEGER PRIMARY KEY, deck TEXT, name TEXT, file_name TEXT,
                artist TEXT, portable_id TEXT, bpm REAL, key TEXT, genre TEXT,
                length_sec REAL, length_ms INTEGER, start_time REAL, end_time REAL,
                played INTEGER, session_id INTEGER
            )
            """
        )
        # Pista anterior de la sesión ya cerrada (marca inicio real de sesión hace ~18 min)
        conn.execute(
            "INSERT INTO history_entry VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (100, "1", "Apertura", "Apertura.mp3", "DJ A", "Users/admin/Music/a.mp3", 124.0, "8A", "House", None, 200000, now - 1080, now - 800, 1, 99),
        )
        # Deck 1 sonando hace 35s
        conn.execute(
            "INSERT INTO history_entry VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (101, "1", "Tema Deck 1", "Tema1.mp3", "Art 1", "Users/admin/Music/1.mp3", 126.0, "8A", "House", None, 200000, now - 35, -1, 1, 99),
        )
        # Deck 2 lanzado recién hace 10s (debe ganar por start_time más reciente y played=1)
        conn.execute(
            "INSERT INTO history_entry VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (102, "2", "Tema Deck 2 Vivo", "Tema2.mp3", "Art 2", "Users/admin/Music/2.mp3", 127.0, "9A", "Tech House", None, 210000, now - 10, -1, 1, 99),
        )

    svc = RecommenderService(
        saved_library_path=str(tmp_path / "missing.json"),
        audit_db_path=str(tmp_path / "missing.db"),
        serato_db_path=str(serato_db),
    )
    fake_state = {
        "platform_mode": "serato",
        "is_app_open": True,
        "master_deck": 1,
        "decks": {1: {"title": "Tema Deck 1", "is_playing": False}},
    }
    fake_engine = SimpleNamespace(state=SimpleNamespace(decks={1: SimpleNamespace(_serato_entry_id=101, title="Tema Deck 1")}))
    live = svc.detect_live_state(copilot_state=fake_state, engine_instance=fake_engine)

    assert live["is_djing"] is True
    assert live["source"] == "SERATO_LIVE"
    assert live["current_track"]["title"] == "Tema Deck 2 Vivo"
    assert live["current_track"]["deck_num"] == 2
    assert 8.5 <= live["current_track"]["elapsed_sec"] <= 14.0
    assert 195.0 <= live["current_track"]["remaining_sec"] <= 202.0
    assert live["current_track"]["is_live_clock"] is True
    assert live["serato_session_started_at"] is not None
    assert abs(live["serato_session_started_at"] - (now - 1080)) < 1.0


def test_recommender_session_phases_shift_recommendations(tmp_path):
    svc = RecommenderService(
        saved_library_path=str(tmp_path / "missing.json"),
        audit_db_path=str(tmp_path / "missing.db"),
        serato_db_path=str(tmp_path / "missing_serato.sqlite"),
    )
    current = {
        "path": "/m/cur.flac",
        "title": "Current",
        "artist": "DJ",
        "bpm": 126.0,
        "key": "8A",
        "genre": "House",
        "energy": 74,
        "danceability": 80,
        "duration": "5:00",
        "is_playing": True,
        "source": "APP_DECK",
    }
    candidates = [
        {
            "path": "/m/warmup.flac",
            "title": "Warm Groove",
            "artist": "Open",
            "bpm": 126.0,
            "key": "8A",
            "genre": "House",
            "energy": 58,
            "danceability": 78,
            "mood": "Deep Groove",
            "comment": "Ubicación DJ: Warm-Up ideal para inicio de sesión.",
            "duration": "5:00",
        },
        {
            "path": "/m/peak.flac",
            "title": "Peak Bomb",
            "artist": "Club",
            "bpm": 126.0,
            "key": "8A",
            "genre": "House",
            "energy": 95,
            "danceability": 86,
            "mood": "Clímax Peak Time",
            "comment": "Ubicación DJ: Hora punta explosión total.",
            "duration": "5:00",
        },
        {
            "path": "/m/closing.flac",
            "title": "Emotional Closing",
            "artist": "End",
            "bpm": 126.0,
            "key": "8A",
            "genre": "House",
            "energy": 66,
            "danceability": 74,
            "mood": "Melancólico Cierre",
            "comment": "Ubicación DJ: Cierre melódico emocional.",
            "duration": "5:00",
        },
    ]

    p_start = svc.build_live_payload(
        current_track=current,
        candidate_tracks=candidates,
        session_elapsed_sec=240,  # 4 min de 120 -> Inicio
        session_duration_min=120,
    )
    assert p_start["session_context"]["phase"] == "inicio"
    assert p_start["recommendations"][0]["title"] == "Warm Groove"
    assert p_start["recommendations"][0]["phase_fit"] == "Ideal Inicio"

    p_boom = svc.build_live_payload(
        current_track=current,
        candidate_tracks=candidates,
        session_elapsed_sec=4500,  # 75 min de 120 -> Explosión
        session_duration_min=120,
    )
    assert p_boom["session_context"]["phase"] == "explosion"
    assert p_boom["recommendations"][0]["title"] == "Peak Bomb"
    assert p_boom["recommendations"][0]["phase_fit"] == "Bomba Explosión"

    p_close = svc.build_live_payload(
        current_track=current,
        candidate_tracks=candidates,
        session_elapsed_sec=6700,  # 111 min de 120 -> Cierre
        session_duration_min=120,
    )
    assert p_close["session_context"]["phase"] == "cierre"
    assert p_close["recommendations"][0]["title"] == "Emotional Closing"
    assert p_close["recommendations"][0]["phase_fit"] == "Ideal Cierre"
