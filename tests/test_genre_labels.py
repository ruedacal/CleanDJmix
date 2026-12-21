from services.audit_service import AuditCacheDB


def _sig(bpm=150.0, centroid=2700.0):
    return {
        "bpm": bpm, "crest_factor_db": 7.5, "sub_rumble_ratio": 0.36,
        "kick_punch_ratio": 0.28, "harsh_industrial_ratio": 0.055,
        "flatness_mid": 0.44, "centroid_hz": centroid,
    }


def test_set_y_get_genre_label_upsert(tmp_path):
    db = AuditCacheDB(str(tmp_path / "audit.db"))
    db.set_genre_label("/m/a.mp3", "TECHNO", "Hard Techno", source="user", signature=_sig())
    assert db.get_genre_label("/m/a.mp3") == {"genre": "TECHNO", "subgenre": "Hard Techno", "source": "user"}

    db.set_genre_label("/m/a.mp3", "TECHNO", "Tech House", source="user")
    label = db.get_genre_label("/m/a.mp3")
    assert label["genre"] == "TECHNO"
    assert label["subgenre"] == "Tech House"


def test_get_genre_label_inexistente(tmp_path):
    db = AuditCacheDB(str(tmp_path / "audit.db"))
    assert db.get_genre_label("/no/existe.mp3") is None


def test_knn_sin_suficientes_vecinos_devuelve_none(tmp_path):
    db = AuditCacheDB(str(tmp_path / "audit.db"))
    db.set_genre_label("/m/1.mp3", "TECHNO", "Hard Techno", signature=_sig())
    db.set_genre_label("/m/2.mp3", "TECHNO", "Hard Techno", signature=_sig())
    assert db.predict_genre_by_neighbors(_sig()) is None


def test_knn_consenso_predice_genero(tmp_path):
    db = AuditCacheDB(str(tmp_path / "audit.db"))
    for i in range(4):
        db.set_genre_label(f"/m/t{i}.mp3", "TECHNO", "Hard Techno", signature=_sig(bpm=150.0 + i))
    resultado = db.predict_genre_by_neighbors(_sig(bpm=151.0))
    assert resultado == {"genre": "TECHNO", "subgenre": "Hard Techno", "neighbours": 4}


def test_knn_ignora_etiquetas_no_de_usuario(tmp_path):
    db = AuditCacheDB(str(tmp_path / "audit.db"))
    for i in range(4):
        db.set_genre_label(f"/m/auto{i}.mp3", "TECHNO", "Hard Techno", source="auto", signature=_sig())
    assert db.predict_genre_by_neighbors(_sig()) is None


def test_knn_sin_consenso_devuelve_none(tmp_path):
    db = AuditCacheDB(str(tmp_path / "audit.db"))
    db.set_genre_label("/m/a.mp3", "TECHNO", "Hard Techno", signature=_sig(bpm=150.0))
    db.set_genre_label("/m/b.mp3", "TECHNO", "Tech House", signature=_sig(bpm=151.0))
    db.set_genre_label("/m/c.mp3", "TRANCE", "Uplifting / Psy-Trance", signature=_sig(bpm=152.0))
    assert db.predict_genre_by_neighbors(_sig(bpm=151.0)) is None
