"""Pruebas de integración del caso de uso create_session de AutoDj."""

from application.autodj_session import create_session
from services.autodj.models import SessionRequest
from services.autodj.profiles import DJGenre


def test_create_session_mixed_sources_dedupes_warns_and_reports_shortfall():
    records = [
        # Forma carpeta
        {
            "file_path": "/Users/admin/Music/uno.flac",
            "title": "Uno",
            "artist": "Artista A",
            "bpm": "134.00",
            "key": "8A",
            "duration": "5:00",
        },
        # Duplicado en segunda biblioteca (forma colección) -> gana la primera
        {
            "path": "/Users/admin/Music/uno.flac",
            "t": "Uno Duplicado",
            "a": "Otro",
            "b": "140.00",
            "k": "9A",
            "duration": "4:00",
        },
        # Pista válida de colección
        {
            "path": "/Users/admin/Music/dos.flac",
            "t": "Dos",
            "a": "Artista B",
            "b": "135.00",
            "k": "9A",
            "duration": "4:30",
        },
        # Registro incompleto descartado
        {
            "path": "/Users/admin/Music/roto.flac",
            "title": "Test Title",
            "duration": None,
        },
    ]

    resp = create_session(
        SessionRequest(genre=DJGenre.TECHNO, records=records, target_track_count=5)
    )
    assert resp.requested_count == 5
    assert resp.returned_count == 2
    assert resp.shortfall_reason == "Solo hay 2 pistas válidas de 5 solicitadas"
    assert any("1 registros omitidos" in w for w in resp.warnings)
    assert [t.name for t in resp.tracks] == ["Uno", "Dos"]


def test_create_session_reorder_harmonic_false_preserves_ranking_order():
    records = [
        {"path": "/m/1.mp3", "title": "Far", "bpm": "141.00", "key": "8A", "duration": "4:00"},
        {"path": "/m/2.mp3", "title": "Close", "bpm": "134.00", "key": "1A", "duration": "4:00"},
        {"path": "/m/3.mp3", "title": "Mid", "bpm": "136.00", "key": "8A", "duration": "4:00"},
    ]
    resp = create_session(
        SessionRequest(
            genre=DJGenre.TECHNO,
            records=records,
            target_track_count=3,
            reorder_harmonic=False,
        )
    )
    assert [t.name for t in resp.tracks] == ["Close", "Mid", "Far"]
