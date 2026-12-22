import json
import os
import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient
from mutagen.flac import FLAC

import server_api
import services.audit_service as audit_mod
from domain.music_taxonomy import MusicTaxonomy
from infrastructure.audio_processor import AudioProcessorService
from services.audit_service import AuditCacheDB, AuditService
from services.genre_classifier_service import GenreClassifierDSP


def _make_flac(path: str, sr: int = 44100, dur_s: float = 1.5, title: str = "T", artist: str = "A", genre: str = "", subgenre: str = ""):
    n = int(sr * dur_s)
    t = np.arange(n, dtype=np.float32) / sr
    sig = 0.25 * np.sin(2.0 * np.pi * 65.0 * t)
    sf.write(path, np.column_stack([sig, sig]), sr, format="FLAC", subtype="PCM_16")
    f = FLAC(path)
    f["TITLE"] = [title]
    f["ARTIST"] = [artist]
    if genre:
        f["GENRE"] = [genre]
    if subgenre:
        f["SUBGENRE"] = [subgenre]
    f.save()


def test_tech_house_lives_strictly_under_techno_not_house():
    # 1) MusicTaxonomy
    assert "Tech House" in MusicTaxonomy.ELECTRONIC_TAXONOMY["Techno"]
    assert "Tech House" not in MusicTaxonomy.ELECTRONIC_TAXONOMY["House"]
    assert MusicTaxonomy.normalizar_genero_y_subgenero(raw_genre="House", raw_subgenre="Tech House") == ("Techno", "Tech House")
    assert MusicTaxonomy.normalizar_genero_y_subgenero(raw_genre="House / Tech House") == ("Techno", "Tech House")
    assert MusicTaxonomy.normalizar_genero_y_subgenero(artist="Fisher", title="Losing It") == ("Techno", "Tech House")

    # 2) Evitar falsos positivos por subcadenas cortas ("dub" en "Dublin", "wade" en "Evade")
    assert MusicTaxonomy.normalizar_genero_y_subgenero(artist="Swadesh", title="Dublin Streets") == ("Desconocido", "Desconocido")

    # 3) GenreClassifierDSP y árbol unificado
    tree = GenreClassifierDSP.obtener_arbol_taxonomia()
    assert "Tech House" in tree["Techno"]
    assert "Tech House" not in tree["House"]
    assert GenreClassifierDSP.canonicalizar_para_export("Techno", "Tech House") == ("TECHNO", "Tech House")
    assert GenreClassifierDSP.canonicalizar_para_export("House", "Tech House") == ("Desconocido", "Desconocido")

    sug = GenreClassifierDSP.sugerir_taxonomia("tech house")
    assert any(s["genre"] == "TECHNO" and s["subgenre"] == "Tech House" for s in sug)
    assert all(s["genre"] != "HOUSE" for s in sug)


def test_audit_preserves_subgenre_and_user_labels(monkeypatch, tmp_path):
    db_file = str(tmp_path / "audit.db")

    class _IsoDB(AuditCacheDB):
        def __init__(self, db_path=db_file):
            super().__init__(db_path=db_file)

    monkeypatch.setattr(audit_mod, "AuditCacheDB", _IsoDB)
    svc = AuditService()

    music_dir = tmp_path / "tracks"
    music_dir.mkdir()
    f_tech = str(music_dir / "Fisher - Losing It.flac")
    f_user = str(music_dir / "Unlabeled_Acid.flac")
    _make_flac(f_tech, title="Losing It", artist="Fisher", genre="House", subgenre="Tech House")
    _make_flac(f_user, title="Midnight Groove", artist="Unknown Artist")

    # Usuario etiqueta manualmente la pista sin tags como Techno / Tech House
    svc.db_cache.set_genre_label(f_user, "Techno", "Tech House", source="user")

    loaded = svc.cargar_metadatos_directorio(str(music_dir))
    by_name = {os.path.basename(t["path"]): t for t in loaded["tracks"]}

    assert by_name["Fisher - Losing It.flac"]["genre"] == "Techno"
    assert by_name["Fisher - Losing It.flac"]["subgenre"] == "Tech House"
    assert by_name["Unlabeled_Acid.flac"]["genre"] == "Techno"
    assert by_name["Unlabeled_Acid.flac"]["subgenre"] == "Tech House"

    # Auditar debe respetar subgénero real y no sobrescribir subgenre = genre
    audited = svc.iniciar_auditoria(
        str(music_dir),
        opts={"fftLossless": False, "beatgrid": False, "hotCues8": False, "trimSilences": False},
    )
    by_name_a = {os.path.basename(t["path"]): t for t in audited["tracks"]}
    assert by_name_a["Fisher - Losing It.flac"]["genre"] == "Techno"
    assert by_name_a["Fisher - Losing It.flac"]["subgenre"] == "Tech House"
    assert by_name_a["Unlabeled_Acid.flac"]["genre"] == "Techno"
    assert by_name_a["Unlabeled_Acid.flac"]["subgenre"] == "Tech House"


def test_api_genre_tree_and_batch_label_and_write_tags(monkeypatch, tmp_path):
    db_file = str(tmp_path / "batch_genre.db")
    monkeypatch.setattr(audit_mod, "AuditCacheDB", lambda *a, **k: AuditCacheDB(db_file))
    monkeypatch.setattr(server_api, "get_main_web", lambda: None)

    f1 = str(tmp_path / "track1.flac")
    f2 = str(tmp_path / "track2.flac")
    _make_flac(f1, title="One", artist="DJ A")
    _make_flac(f2, title="Two", artist="DJ B")

    db = AuditCacheDB(db_file)
    db.set_metadata_batch([
        (f1, os.path.getmtime(f1), os.path.getsize(f1), json.dumps({"id": 1, "path": f1, "genre": "Desconocido", "subgenre": "Desconocido"})),
        (f2, os.path.getmtime(f2), os.path.getsize(f2), json.dumps({"id": 2, "path": f2, "genre": "Desconocido", "subgenre": "Desconocido"})),
    ])
    fake_mw = type("MW", (), {"audit_svc": type("AS", (), {"db_cache": db})()})()
    monkeypatch.setattr(server_api, "get_main_web", lambda: fake_mw)

    client = TestClient(server_api.app)

    # 1) Árbol de taxonomía desde API
    r_tree = client.get("/api/genre/tree")
    assert r_tree.status_code == 200
    tree = r_tree.json()["tree"]
    assert "Tech House" in tree["Techno"]
    assert "Tech House" not in tree["House"]

    # 2) Rechazar Tech House bajo House con 422
    r_bad = client.post("/api/genre/label/batch", json={"filepaths": [f1, f2], "genre": "House", "subgenre": "Tech House"})
    assert r_bad.status_code == 422

    # 3) Batch con write_tags=False (solo Colección/BD, no modifica audio en disco)
    r_ok = client.post(
        "/api/genre/label/batch",
        json={"filepaths": [f1, f2], "genre": "Techno", "subgenre": "Tech House", "write_tags": False},
    )
    assert r_ok.status_code == 200
    data = r_ok.json()
    assert data["updated"] == 2
    assert data["written_files"] == 0
    assert data["genre"] == "Techno"
    assert data["subgenre"] == "Tech House"
    assert db.get_genre_label(f1) == {"genre": "Techno", "subgenre": "Tech House", "source": "user"}
    assert db.get_genre_label(f2) == {"genre": "Techno", "subgenre": "Tech House", "source": "user"}

    cached = db.get_metadata_batch([(f1, os.path.getmtime(f1), os.path.getsize(f1))])
    assert cached[f1]["genre"] == "Techno"
    assert cached[f1]["subgenre"] == "Tech House"
    assert FLAC(f1).get("GENRE") is None

    # 4) Batch con write_tags=True (escribe GENRE/SUBGENRE físicos en FLAC)
    r_disk = client.post(
        "/api/genre/label/batch",
        json={"filepaths": [f1, f2], "genre": "Techno", "subgenre": "Tech House", "write_tags": True},
    )
    assert r_disk.status_code == 200
    assert r_disk.json()["written_files"] == 2
    assert FLAC(f1).get("GENRE") == ["Techno / Tech House"]
    assert FLAC(f1).get("SUBGENRE") == ["Tech House"]
    assert FLAC(f2).get("SUBGENRE") == ["Tech House"]


def test_biblioteca_delete_invalidates_load_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(server_api, "BASE_DIR", str(tmp_path))
    server_api._LIB_LOAD_CACHE["mtime"] = None
    server_api._LIB_LOAD_CACHE["bytes"] = None
    server_api._LIB_LOAD_CACHE["gzip_bytes"] = None

    client = TestClient(server_api.app)
    libs = [
        {"id": "lib_1", "name": "Principal", "tracks": [{"id": 1, "path": "/m/1.flac"}], "folders": []},
        {"id": "lib_2", "name": "Temporal", "tracks": [{"id": 2, "path": "/m/2.flac"}], "folders": []},
    ]
    r1 = client.post("/api/biblioteca/guardar", json={"libraries": libs, "active_id": "lib_1"})
    assert r1.status_code == 200

    c1 = client.get("/api/biblioteca/cargar")
    assert c1.status_code == 200
    assert len(c1.json()["data"]["libraries"]) == 2

    # Borrar lib_2 y volver a guardar incluso dentro del mismo instante de mtime
    r2 = client.post("/api/biblioteca/guardar", json={"libraries": [libs[0]], "active_id": "lib_1"})
    assert r2.status_code == 200
    c2 = client.get("/api/biblioteca/cargar")
    assert c2.status_code == 200
    assert [l["id"] for l in c2.json()["data"]["libraries"]] == ["lib_1"]


def test_reggaeton_and_afro_house_remix_not_misclassified_as_techno(tmp_path):
    assert MusicTaxonomy.normalizar_genero_y_subgenero(
        artist="Bad Bunny, Los Pleneros", title="CAFÉ CON RON - Afro House Remix - KLAAN"
    ) == ("House", "Afro House")
    assert MusicTaxonomy.normalizar_genero_y_subgenero(
        artist="Nicky Jam", title="Yo No Soy Tu Marido"
    ) == ("Reggaeton / Urbano", "Desconocido")

    # Audio lento sintético (<116 BPM) sin tags jamás debe inventar TECHNO / Detroit / Peak-Time
    sr = 44100
    t = np.arange(int(sr * 10.0), dtype=np.float32) / sr
    y = 0.35 * np.sin(2.0 * np.pi * 60.0 * t)
    wav_slow = str(tmp_path / "slow_unknown.wav")
    sf.write(wav_slow, np.column_stack([y, y]), sr, format="WAV")
    dsp_res = GenreClassifierDSP.classify_track(wav_slow, known_bpm=95.0)
    assert dsp_res["genre"] != "TECHNO"

