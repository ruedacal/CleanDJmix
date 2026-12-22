"""Tests para SessionGraphAdvisorService con metadatos incompletos o '--'."""

from services.session_graph_advisor_service import SessionGraphAdvisorService


def test_generar_grafo_playlist_handles_placeholder_bpm_and_energy():
    svc = SessionGraphAdvisorService()
    set_tracks = [
        {"id": 1, "title": "Sin BPM", "artist": "Artista A", "bpm": "--", "key": "--", "energy": "--"},
        {"id": 2, "title": "Con BPM", "artist": "Artista B", "bpm": "126.00", "key": "8A", "energy": 80},
    ]
    lib_tracks = [
        {"id": 3, "title": "Puente", "artist": "Artista C", "bpm": "N/A", "key": "8A", "energy": ""},
        {"id": 4, "title": "Valid Lib", "artist": "Artista D", "b": "127.0", "k": "9A", "e": 82},
    ]

    result = svc.generar_grafo_playlist(set_tracks, lib_tracks)

    assert len(result["nodes"]) >= 2
    assert result["nodes"][0]["bpm"] == 126.0
    assert result["nodes"][0]["energy"] == 75
    assert result["nodes"][1]["bpm"] == 126.0
    assert len(result["edges"]) >= 1


def test_auditar_calidad_sesion_handles_placeholder_values():
    svc = SessionGraphAdvisorService()
    set_tracks = [
        {"title": "Track A", "bpm": "--", "key": "--", "energy": "--"},
        {"title": "Track B", "bpm": "128", "key": "9A", "energy": "85"},
    ]
    lib_tracks = [
        {"title": "Lib C", "bpm": "--", "key": "9A", "energy": 70},
    ]

    report = svc.auditar_calidad_sesion(set_tracks, lib_tracks, user_gemini_key="")

    assert report["status"] == "ok"
    assert len(report["transiciones"]) == 1
    assert len(report["propuestas"]) == 3
