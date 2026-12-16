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


def test_create_session_filters_by_genre_and_reports_excluded_count():
    records = [
        {"path": "/m/t1.flac", "title": "Tech 1", "bpm": "134.0", "genre": "Techno", "duration": "5:00"},
        {"path": "/m/t2.flac", "title": "Tech 2", "bpm": "135.0", "genre": "Techno", "duration": "5:00"},
        {"path": "/m/h1.flac", "title": "House 1", "bpm": "125.0", "genre": "House", "duration": "5:00"},
    ]
    resp = create_session(
        SessionRequest(
            genre=DJGenre.TECHNO,
            records=records,
            target_track_count=10,
            filter_by_genre=True,
        )
    )
    assert [t.name for t in resp.tracks] == ["Tech 1", "Tech 2"]
    assert any("1 pistas omitidas por filtro de género" in w for w in resp.warnings)


def test_create_session_filters_by_explicit_genre_filter_tags():
    records = [
        {"path": "/m/t1.flac", "title": "Tech 1", "bpm": "134.0", "genre": "Techno", "duration": "5:00"},
        {"path": "/m/h1.flac", "title": "House 1", "bpm": "125.0", "genre": "House", "duration": "5:00"},
        {"path": "/m/tr1.flac", "title": "Trance 1", "bpm": "138.0", "genre": "Trance", "duration": "5:00"},
    ]
    resp = create_session(
        SessionRequest(
            genre=DJGenre.TECHNO,
            records=records,
            target_track_count=10,
            genre_filter=["Trance"],
        )
    )
    assert [t.name for t in resp.tracks] == ["Trance 1"]


def test_create_session_returns_all_colored_hot_cues_with_entry_role():
    records = [
        {
            "path": "/m/uno.flac",
            "title": "Uno",
            "bpm": "134.0",
            "duration": "6:00",
            "cues": [
                {"id": 1, "short_name": "Kick / Intro", "pos_ms": 100, "color": "#ef4444", "bar": 1},
                {"id": 2, "short_name": "Hi-Hats In", "pos_ms": 28756, "color": "#f97316", "bar": 17},
                {"id": 8, "short_name": "Outro", "pos_ms": 300000, "color": "#ec4899", "bar": 161},
            ],
        },
        {
            "path": "/m/dos.flac",
            "title": "Dos",
            "bpm": "134.0",
            "duration": "6:00",
        },
    ]
    resp = create_session(
        SessionRequest(
            genre=DJGenre.TECHNO,
            records=records,
            target_track_count=2,
            mix_mode="club",
        )
    )
    assert len(resp.tracks[0].hot_cues) == 3
    assert resp.tracks[0].hot_cues[0].role == "cue_in"
    assert resp.tracks[0].hot_cues[0].color == "#ef4444"
    assert len(resp.tracks[1].hot_cues) == 8
    assert any(c.role == "cue_in" for c in resp.tracks[1].hot_cues)
