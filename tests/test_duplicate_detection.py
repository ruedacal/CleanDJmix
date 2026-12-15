from services.audit_service import AuditService


def test_detectar_duplicados_incluye_todos_los_tracks_del_grupo():
    """Regresión: detectar_duplicados_biblioteca no debe truncar los grupos a un solo elemento."""
    audit = AuditService()
    tracks = [
        {
            "id": 1,
            "path": "/music/Dany Bpm - Sound of Love - Dany Bpm Rmx.flac",
            "f": "Dany Bpm - Sound of Love - Dany Bpm Rmx.flac",
            "filename": "Dany Bpm - Sound of Love - Dany Bpm Rmx.flac",
            "artist": "Chasis",
            "title": "Sound of Love (Dany Bpm Rmx)",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1411,
            "cutoff_khz": 22.0,
            "filesize": 56871584,
        },
        {
            "id": 2,
            "path": "/music/Chasis - Sound of Love (Dany Bpm Rmx).flac",
            "f": "Chasis - Sound of Love (Dany Bpm Rmx).flac",
            "filename": "Chasis - Sound of Love (Dany Bpm Rmx).flac",
            "artist": "Chasis",
            "title": "Sound of Love (Dany Bpm Rmx)",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1411,
            "cutoff_khz": 22.0,
            "filesize": 56374168,
        },
    ]
    res = audit.detectar_duplicados_biblioteca(tracks, proteger_versiones_hermanas=True)
    assert res["total_grupos"] == 1
    assert res["total_duplicados"] == 1
    assert len(res["grupos"][0]["tracks"]) == 2


def test_detectar_duplicados_con_artista_desconocido_y_titulo_compuesto():
    """Si TPE1 es 'Desconocido' y TIT2 es 'Artista - Título', debe agrupar FLAC vs MP3 y conservar FLAC."""
    audit = AuditService()
    tracks = [
        {
            "id": 1,
            "path": "/music/Blue Alphabet - Cybertrance.flac",
            "f": "Blue Alphabet - Cybertrance.flac",
            "filename": "Blue Alphabet - Cybertrance.flac",
            "artist": "Blue Alphabet",
            "title": "Cybertrance",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1411,
            "cutoff_khz": 22.0,
        },
        {
            "id": 2,
            "path": "/music/Blue Alphabet - Cybertrance.mp3",
            "f": "Blue Alphabet - Cybertrance.mp3",
            "filename": "Blue Alphabet - Cybertrance.mp3",
            "artist": "Desconocido",
            "title": "Blue Alphabet - Cybertrance",
            "format": "MP3",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 320,
            "cutoff_khz": 20.0,
        },
    ]
    res = audit.detectar_duplicados_biblioteca(tracks, proteger_versiones_hermanas=True)
    assert res["total_grupos"] == 1
    assert res["total_duplicados"] == 1
    grupo = res["grupos"][0]
    assert grupo["winner"]["format"] == "FLAC"
    inferiors = [t for t in grupo["tracks"] if not t["is_winner"]]
    assert len(inferiors) == 1
    assert inferiors[0]["format"] == "MP3"
    assert inferiors[0]["delete_selected"] is True
