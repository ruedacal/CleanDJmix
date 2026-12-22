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


def test_detectar_duplicados_colaboraciones_y_prefijo_dj():
    """Agrupa colaboraciones ('Marco Bailey / Tom Hades' vs 'Marco Bailey') y prefijos 'DJ ' sin mezclar artistas distintos."""
    audit = AuditService()
    tracks = [
        {
            "id": 1,
            "path": "/music/Marco Bailey - Bogota.flac",
            "f": "Marco Bailey - Bogota.flac",
            "artist": "Marco Bailey",
            "title": "Bogota",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1411,
            "cutoff_khz": 22.0,
            "filesize": 42237530,
        },
        {
            "id": 2,
            "path": "/music/Marco Bailey - Tom Hades - Bogota.flac",
            "f": "Marco Bailey - Tom Hades - Bogota.flac",
            "artist": "Marco Bailey / Tom Hades",
            "title": "Bogota",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1411,
            "cutoff_khz": 22.0,
            "filesize": 42265575,
        },
        {
            "id": 3,
            "path": "/music/DJ Marco Bailey - Scorpia (Original Remastered Mix).flac",
            "f": "DJ Marco Bailey - Scorpia (Original Remastered Mix).flac",
            "artist": "DJ Marco Bailey",
            "title": "Scorpia (Original Remastered Mix)",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1411,
            "cutoff_khz": 22.0,
        },
        {
            "id": 4,
            "path": "/music/Marco Bailey - Scorpia.flac",
            "f": "Marco Bailey - Scorpia.flac",
            "artist": "Marco Bailey",
            "title": "Scorpia",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1411,
            "cutoff_khz": 22.0,
        },
        {
            "id": 5,
            "path": "/music/Amelie Lens - Higher.flac",
            "f": "Amelie Lens - Higher.flac",
            "artist": "Amelie Lens",
            "title": "Higher",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1411,
            "cutoff_khz": 22.0,
        },
        {
            "id": 6,
            "path": "/music/Charlotte de Witte - Higher.flac",
            "f": "Charlotte de Witte - Higher.flac",
            "artist": "Charlotte de Witte",
            "title": "Higher",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1411,
            "cutoff_khz": 22.0,
        },
    ]
    res = audit.detectar_duplicados_biblioteca(tracks, proteger_versiones_hermanas=True)
    claves = {g["clave"]: g for g in res["grupos"]}
    assert res["total_grupos"] == 2
    assert any("bogota" in k and len(g["tracks"]) == 2 and g["duplicados_a_eliminar"] == 1 for k, g in claves.items())
    assert any("scorpia" in k and len(g["tracks"]) == 2 for k, g in claves.items())
    assert not any("higher" in k for k in claves)


def test_detectar_duplicados_limpia_extensiones_palabras_live_y_unifica_por_huella():
    """Ignora .flac/.mp3 en claves de versión, no confunde 'Live Fast' y unifica clones por acoustic_fp."""
    audit = AuditService()
    tracks = [
        # 1) Extensiones no deben romper coincidencia del mismo remix
        {
            "id": 1,
            "path": "/music/Hector Diez - Oh My Ghost (Diego Sosa Remix).flac",
            "f": "Hector Diez - Oh My Ghost (Diego Sosa Remix).flac",
            "artist": "Hector Diez",
            "title": "Oh My Ghost (Diego Sosa Remix)",
            "format": "FLAC",
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 1026,
            "cutoff_khz": 22.1,
            "filesize": 49_430_000,
        },
        {
            "id": 2,
            "path": "/music/Hector Diez, Diego Sosa - Oh My Ghost - Diego Sosa Remix.flac",
            "f": "Hector Diez, Diego Sosa - Oh My Ghost - Diego Sosa Remix.flac",
            "artist": "Hector Diez, Diego Sosa",
            "title": "Oh My Ghost - Diego Sosa Remix",
            "format": "FLAC",
            "sample_rate_khz": 96.0,
            "bit_depth": 24,
            "bitrate_kbps": 1847,
            "cutoff_khz": 24.0,
            "filesize": 88_610_000,
        },
        # 2) 'Live Fast' no debe dividirse por la palabra 'Live' ni extensión
        {
            "id": 3,
            "path": "/music/Beau Didier - Live Fast.flac",
            "f": "Beau Didier - Live Fast.flac",
            "artist": "Beau Didier",
            "title": "Live Fast",
            "format": "FLAC",
            "bitrate_kbps": 1007,
            "cutoff_khz": 21.1,
            "filesize": 33_380_000,
        },
        {
            "id": 4,
            "path": "/music/Live Fast - Beau Didier.flac",
            "f": "Live Fast - Beau Didier.flac",
            "artist": "Beau Didier",
            "title": "Live Fast",
            "format": "FLAC",
            "bitrate_kbps": 1007,
            "cutoff_khz": 21.1,
            "filesize": 33_350_000,
        },
        # 3) Clones exactos con distinto título agrupados por huella acústica y duración idéntica
        {
            "id": 5,
            "path": "/music/Chlär - Fixated.flac",
            "f": "Chlär - Fixated.flac",
            "artist": "Chlär",
            "title": "Fixated",
            "duration_sec": 3550.5,
            "acoustic_fp": "aabbccddeeff11223344556677889900_1234567890abcdef",
            "format": "FLAC",
            "bitrate_kbps": 1798,
            "cutoff_khz": 20.4,
            "filesize": 799_130_000,
        },
        {
            "id": 6,
            "path": "/music/Chlär - Silver Skin.flac",
            "f": "Chlär - Silver Skin.flac",
            "artist": "Chlär",
            "title": "Silver Skin",
            "duration_sec": 3550.5,
            "acoustic_fp": "aabbccddeeff11223344556677889900_1234567890abcdef",
            "format": "FLAC",
            "bitrate_kbps": 1798,
            "cutoff_khz": 20.4,
            "filesize": 799_150_000,
        },
    ]
    res = audit.detectar_duplicados_biblioteca(tracks, proteger_versiones_hermanas=True)
    assert res["total_grupos"] == 3
    assert res["total_duplicados"] == 3
    for g in res["grupos"]:
        assert g["duplicados_a_eliminar"] == 1
        dels = [t for t in g["tracks"] if t["delete_selected"]]
        assert len(dels) == 1
        assert dels[0]["path"] != "/music/Hector Diez, Diego Sosa - Oh My Ghost - Diego Sosa Remix.flac"
