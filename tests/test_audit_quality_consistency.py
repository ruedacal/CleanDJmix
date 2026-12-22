import json
import os
import time
import numpy as np
import soundfile as sf

import services.audit_service as audit_mod
from services.audit_service import AuditCacheDB, AuditService


def _brickwall_lowpass(signal: np.ndarray, sr: int, cutoff_hz: float) -> np.ndarray:
    spec = np.fft.rfft(signal)
    freqs = np.fft.rfftfreq(len(signal), 1.0 / sr)
    spec[freqs > cutoff_hz] = 0.0
    return np.fft.irfft(spec, n=len(signal))


def _write_synthetic_flac(path: str, *, sr: int = 44100, duration_s: float = 14.0, mode: str = "dark_intro"):
    rng = np.random.default_rng(12345)
    n = int(sr * duration_s)
    t = np.arange(n, dtype=np.float64) / sr
    bass = 0.35 * np.sin(2.0 * np.pi * 60.0 * t) + 0.15 * np.sin(2.0 * np.pi * 120.0 * t)
    noise = rng.normal(0.0, 0.08, size=n)

    if mode == "dark_intro":
        # Primeros 4.5s filtrados a <= 11 kHz (intro oscura), resto con extensión hasta 21.3 kHz
        split = int(4.5 * sr)
        low_part = _brickwall_lowpass(bass[:split] + noise[:split] * 0.4, sr, 11000.0)
        hi_part = bass[split:] + _brickwall_lowpass(noise[split:], sr, 21300.0)
        mono = np.concatenate([low_part, hi_part])
    elif mode == "fake_128k":
        # Todo el archivo con corte brickwall de MP3 128k a 16.0 kHz dentro de contenedor FLAC
        mono = _brickwall_lowpass(bass + noise, sr, 16000.0)
    elif mode == "minimal_low_bitrate":
        # Señal minimalista dinámica que FLAC comprime < 650 kbps pero conserva armónicos hasta 21.2 kHz
        sparse_tone = 0.04 * np.sin(2.0 * np.pi * 65.0 * t)
        # Hi-hats periódicos suaves con extensión a 21.2 kHz
        env = np.where((np.arange(n) % (sr // 4)) < int(0.025 * sr), 1.0, 0.0)
        hats = _brickwall_lowpass(rng.normal(0.0, 0.02, size=n), sr, 21200.0) * env
        mono = sparse_tone + hats
    else:
        mono = bass + _brickwall_lowpass(noise, sr, 21400.0)

    mono = np.clip(mono, -0.95, 0.95)
    stereo = np.column_stack([mono, mono]).astype(np.float32)
    sf.write(path, stereo, sr, format="FLAC", subtype="PCM_16")


def _make_isolated_service(monkeypatch, tmp_path):
    orig_cls = AuditCacheDB
    db_file = str(tmp_path / "isolated_audit_cache.db")

    class _IsolatedAuditCacheDB(orig_cls):
        def __init__(self, db_path=db_file):
            super().__init__(db_path=db_file)

    monkeypatch.setattr(audit_mod, "AuditCacheDB", _IsolatedAuditCacheDB)
    svc = AuditService()
    return svc


def test_welch_intro_filtered_track_not_flagged_as_fake(monkeypatch, tmp_path):
    svc = _make_isolated_service(monkeypatch, tmp_path)
    music_dir = tmp_path / "music"
    music_dir.mkdir()
    dark_intro_path = str(music_dir / "Dark_Intro_Real_Master.flac")
    _write_synthetic_flac(dark_intro_path, mode="dark_intro")

    single = svc.analizar_espectro_fft(dark_intro_path)
    assert single["es_fake"] is False
    assert single["cutoff_khz"] >= 20.0
    assert single["status"] == "FLAC VERDADERO"
    assert single["calidad"] == "Alta"

    batch = svc.iniciar_auditoria(
        str(music_dir),
        opts={"fftLossless": True, "beatgrid": False, "hotCues8": False, "trimSilences": False},
    )
    assert batch["errors"] == 0
    assert len(batch["tracks"]) == 1
    trk = batch["tracks"][0]
    assert trk["es_fake"] is False
    assert trk["cutoff_khz"] == single["cutoff_khz"]
    assert trk["status"] == single["status"]
    assert trk["calidad"] == single["calidad"]


def test_true_mp3_transcode_flac_flagged_consistently(monkeypatch, tmp_path):
    svc = _make_isolated_service(monkeypatch, tmp_path)
    music_dir = tmp_path / "music"
    music_dir.mkdir()
    fake_path = str(music_dir / "Transcode_128k_Fake.flac")
    _write_synthetic_flac(fake_path, mode="fake_128k")

    # 1) Escaneo batch en frío
    batch_cold = svc.iniciar_auditoria(
        str(music_dir),
        opts={"fftLossless": True, "beatgrid": False, "hotCues8": False, "trimSilences": False},
    )
    assert batch_cold["errors"] == 1
    row_cold = batch_cold["tracks"][0]
    assert row_cold["es_fake"] is True
    assert 14.5 <= row_cold["cutoff_khz"] <= 16.5

    # 2) Escaneo batch desde caché SQLite
    batch_warm = svc.iniciar_auditoria(
        str(music_dir),
        opts={"fftLossless": True, "beatgrid": False, "hotCues8": False, "trimSilences": False},
    )
    row_warm = batch_warm["tracks"][0]

    # 3) Inspección individual FFT
    single = svc.analizar_espectro_fft(fake_path)

    for field in ("es_fake", "cutoff_khz", "status", "calidad", "perdida", "perdida_pct", "compresion"):
        assert row_cold[field] == row_warm[field]
        assert single[field] == row_cold[field]


def test_low_bitrate_lossless_flac_not_penalized(monkeypatch, tmp_path):
    svc = _make_isolated_service(monkeypatch, tmp_path)
    music_dir = tmp_path / "music"
    music_dir.mkdir()
    minimal_path = str(music_dir / "Minimal_Dynamic_TrueLossless.flac")
    _write_synthetic_flac(minimal_path, mode="minimal_low_bitrate")

    tech = svc.extraer_info_tecnica_audio(minimal_path)
    assert tech["bitrate_kbps"] < 650

    res_single = svc.analizar_espectro_fft(minimal_path)
    assert res_single["es_fake"] is False
    assert res_single["cutoff_khz"] >= 20.0
    assert res_single["calidad"] == "Alta"
    assert res_single["perdida_pct"] == 0.0

    # Asegurar que la regla legacy bitrate < 650 kbps en FLAC ya no existe en el frontend
    ui_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "web", "js", "workspaces", "AuditWorkspace.jsx")
    with open(ui_path, "r", encoding="utf-8") as fh:
        jsx = fh.read()
    assert "bitrate < 650" not in jsx


def test_consecutive_scans_after_deletion_stay_consistent_and_no_stealth_audit(monkeypatch, tmp_path):
    svc = _make_isolated_service(monkeypatch, tmp_path)
    music_dir = tmp_path / "library"
    music_dir.mkdir()
    good_a = str(music_dir / "01_Real_Dark_Intro.flac")
    good_b = str(music_dir / "02_Real_Minimal.flac")
    bad_c = str(music_dir / "03_Fake_128k.flac")
    _write_synthetic_flac(good_a, mode="dark_intro")
    _write_synthetic_flac(good_b, mode="minimal_low_bitrate")
    _write_synthetic_flac(bad_c, mode="fake_128k")

    # No debe arrancar auditoría silenciosa automática al cargar directorio
    stealth_calls = []
    monkeypatch.setattr(svc, "lanzar_auditoria_silenciosa_segundo_plano", lambda d: stealth_calls.append(d))
    loaded = svc.cargar_metadatos_directorio(str(music_dir))
    assert loaded["total"] == 3
    assert stealth_calls == []

    # Escaneo 1: detecta solo el fake real
    scan1 = svc.iniciar_auditoria(
        str(music_dir),
        opts={"fftLossless": True, "beatgrid": False, "hotCues8": False, "trimSilences": False},
    )
    assert scan1["total"] == 3
    assert scan1["errors"] == 1
    bad_paths_1 = [t["path"] for t in scan1["tracks"] if t["es_fake"]]
    assert bad_paths_1 == [bad_c]

    # Eliminar pista mala -> debe limpiarse también de RAM y SQLite
    del_res = svc.eliminar_pistas_disco([bad_c], permanente=True)
    assert del_res["eliminados"] == 1
    assert not os.path.exists(bad_c)
    assert svc.db_cache.get(bad_c) is None
    assert svc.db_cache.get_metadata_batch([(bad_c, 0, 0)]) == {}

    # Escaneo 2: no aparecen falsas "nuevas" pistas malas
    scan2 = svc.iniciar_auditoria(
        str(music_dir),
        opts={"fftLossless": True, "beatgrid": False, "hotCues8": False, "trimSilences": False},
    )
    assert scan2["total"] == 2
    assert scan2["errors"] == 0
    for trk in scan2["tracks"]:
        assert trk["es_fake"] is False
        fft_single = svc.analizar_espectro_fft(trk["path"])
        assert fft_single["es_fake"] is False
        assert fft_single["cutoff_khz"] == trk["cutoff_khz"]
        assert fft_single["status"] == trk["status"]


def test_stale_v1_audit_and_ram_metadata_cache_invalidated(monkeypatch, tmp_path):
    svc = _make_isolated_service(monkeypatch, tmp_path)
    music_dir = tmp_path / "upgrade"
    music_dir.mkdir()
    track_path = str(music_dir / "Dark_Intro_Valid.flac")
    _write_synthetic_flac(track_path, mode="dark_intro")

    mtime = os.path.getmtime(track_path)
    fsize = os.path.getsize(track_path)

    # Simular registro antiguo v1 (buggy single-window 13.0 kHz fake) en SQLite
    with svc.db_cache._get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO audit_cache (
                filepath, file_hash, mtime, filesize, cutoff_khz, lufs, true_peak,
                low_ratio, mid_ratio, high_ratio, acoustic_role, format,
                bitrate_kbps, sample_rate_khz, calidad, status, es_fake,
                acoustic_fp, spectrum_json, audit_version
            ) VALUES (?, '', ?, ?, 13.0, -10.0, -0.5, 33.3, 33.3, 33.4, 'Balanced Full-Range', 'FLAC', 900, 44.1, 'Baja (Origen MP3 128k)', 'FLAC FAKE', 1, '', '[]', 1)
            """,
            (track_path, mtime, fsize),
        )

    stale_meta = {
        "id": 1,
        "path": track_path,
        "f": os.path.basename(track_path),
        "is_audited": True,
        "es_fake": True,
        "cutoff_khz": 13.0,
        "status": "FLAC FAKE",
        "calidad": "Baja",
        "audit_version": 1,
    }
    svc.db_cache.set_metadata_batch([(track_path, mtime, fsize, json.dumps(stale_meta))])
    svc.db_cache.warm_up_ram_cache()

    # Tanto v1 en audit_cache como metadata v1 auditada deben ser invalidados
    assert svc.db_cache.get(track_path, mtime, fsize) is None
    assert svc.db_cache.get_audit_batch([(track_path, mtime, fsize)]) == {}
    assert svc.db_cache.get_metadata_batch([(track_path, mtime, fsize)]) == {}

    # Auditar debe recalcular con Welch v2 y obtener resultado limpio real
    res = svc.iniciar_auditoria(
        str(music_dir),
        opts={"fftLossless": True, "beatgrid": False, "hotCues8": False, "trimSilences": False},
    )
    assert res["errors"] == 0
    assert res["tracks"][0]["es_fake"] is False
    assert res["tracks"][0]["cutoff_khz"] >= 20.0

    # Validar invalidación RAM cuando cambia tamaño/mtime en disco
    now_meta = {"id": 1, "path": track_path, "is_audited": False}
    svc.db_cache.set_metadata_batch([(track_path, mtime, fsize, json.dumps(now_meta))])
    assert track_path in svc.db_cache.get_metadata_batch([(track_path, mtime, fsize)])
    assert svc.db_cache.get_metadata_batch([(track_path, mtime + 5.0, fsize)]) == {}
    assert svc.db_cache.get_metadata_batch([(track_path, mtime, fsize + 128)]) == {}


def test_post_audit_tag_and_cover_injection_keeps_cache_valid(monkeypatch, tmp_path):
    from PIL import Image

    svc = _make_isolated_service(monkeypatch, tmp_path)
    music_dir = tmp_path / "cached_flow"
    music_dir.mkdir()
    track_path = str(music_dir / "Artist - Track.flac")
    _write_synthetic_flac(track_path, mode="dark_intro")

    cover_file = music_dir / "folder.jpg"
    Image.new("RGB", (200, 200), color=(30, 120, 220)).save(str(cover_file), format="JPEG")

    opts = {"fftLossless": True, "beatgrid": True, "hotCues8": True, "trimSilences": True}
    scan1 = svc.iniciar_auditoria(str(music_dir), opts=opts)
    assert scan1["total"] == 1
    assert scan1["tracks"][0]["beatgrid_v6"] is True
    assert scan1["tracks"][0]["audit_cached"] is False

    # Inyectar carátula + metadatos cambia tamaño y mtime en disco
    res_cov = svc.inyectar_caratulas_lote(scan1["tracks"])
    assert res_cov["actualizadas"] == 1
    res_meta = svc.inyectar_lote_metadatos(scan1["tracks"])
    assert res_meta["inyectados"] == 1

    # Un segundo escaneo inmediato debe reutilizar al 100% la caché SQLite/RAM sin recalcular DSP
    scan2 = svc.iniciar_auditoria(str(music_dir), opts=opts)
    assert scan2["total"] == 1
    trk2 = scan2["tracks"][0]
    assert trk2["audit_cached"] is True
    assert trk2["beatgrid_v6"] is True
    assert trk2["is_audited"] is True
    assert trk2["es_fake"] is False
    assert trk2["cutoff_khz"] == scan1["tracks"][0]["cutoff_khz"]


def test_v3_audit_cache_recovers_stripped_beatgrid_flag_and_upgrades_pending(monkeypatch, tmp_path):
    svc = _make_isolated_service(monkeypatch, tmp_path)
    music_dir = tmp_path / "recover_v3"
    music_dir.mkdir()
    track_path = str(music_dir / "Artist - Track.flac")
    _write_synthetic_flac(track_path, mode="dark_intro")

    opts_on = {"fftLossless": True, "beatgrid": True, "hotCues8": True, "trimSilences": True}
    opts_off = {"fftLossless": True, "beatgrid": False, "hotCues8": False, "trimSilences": False}

    # 1) Auditoría v3 sin beatgrid (grid_status="pending") sí debe actualizarse al activar beatgrid=True
    scan_no_grid = svc.iniciar_auditoria(str(music_dir), opts=opts_off)
    assert scan_no_grid["tracks"][0]["grid_status"] == "pending"
    scan_upgraded = svc.iniciar_auditoria(str(music_dir), opts=opts_on)
    assert scan_upgraded["tracks"][0]["audit_cached"] is False
    assert scan_upgraded["tracks"][0]["beatgrid_v6"] is True

    # 2) Simular metadatos previos con v3 en audit_cache pero sin flag beatgrid_v6 (p. ej. colección 'flacs')
    mtime = os.path.getmtime(track_path)
    fsize = os.path.getsize(track_path)
    stripped_meta = {
        "id": 1,
        "path": track_path,
        "f": os.path.basename(track_path),
        "bpm": "126.00",
        "key": "8A",
        "first_downbeat_ms": 0.0,
    }
    svc.db_cache.set_metadata_batch([(track_path, mtime, fsize, json.dumps(stripped_meta))])

    scan_recovered = svc.iniciar_auditoria(str(music_dir), opts=opts_on)
    trk = scan_recovered["tracks"][0]
    assert trk["audit_cached"] is True
    assert trk["beatgrid_v6"] is True


def test_hydrate_collection_tracks_from_audit_cache_restores_quality_and_loss(monkeypatch, tmp_path):
    svc = _make_isolated_service(monkeypatch, tmp_path)
    music_dir = tmp_path / "collection_cache"
    music_dir.mkdir()
    track_path = str(music_dir / "Artist - Mastered.flac")
    _write_synthetic_flac(track_path, mode="dark_intro")

    audit_res = svc.iniciar_auditoria(
        str(music_dir),
        opts={"fftLossless": True, "beatgrid": True, "hotCues8": True, "trimSilences": True},
    )
    assert audit_res["total"] == 1
    audited = audit_res["tracks"][0]

    # Simular registro antiguo guardado en saved_library.json antes de auditar
    stale_collection_track = {
        "id": 99,
        "path": track_path,
        "f": os.path.basename(track_path),
        "title": "Mastered",
        "calidad": "Pendiente Auditoría",
        "perdida": "Sin auditar",
        "status": "FLAC (Cargado)",
        "cutoff_khz": 0,
        "filesize": os.path.getsize(track_path),
        "comment": "Estructura: Intro 32b -> Drop c.17 -> Break c.33 -> Outro 32b. Ubicación DJ: Hora punta.",
    }

    hydrated, count = svc.db_cache.hydrate_tracks_from_audit_cache([stale_collection_track])
    assert count == 1
    h = hydrated[0]
    assert h["calidad"] == audited["calidad"]
    assert h["perdida"] == audited["perdida"]
    assert h["status"] == audited["status"]
    assert h["cutoff_khz"] == audited["cutoff_khz"]
    assert h["is_audited"] is True
    assert h["audit_cached"] is True
    assert h["comment"].index("Ubicación DJ:") < h["comment"].index("Estructura:")

    # Recargar carpeta también debe hidratar la calidad/pérdida desde audit_cache
    reloaded = svc.cargar_metadatos_directorio(str(music_dir))
    assert reloaded["total"] == 1
    assert reloaded["tracks"][0]["is_audited"] is True
    assert reloaded["tracks"][0]["perdida"] == audited["perdida"]


def test_api_audit_hydrate_endpoint_enriches_pending_tracks(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import server_api

    svc = _make_isolated_service(monkeypatch, tmp_path)
    music_dir = tmp_path / "ep_cache"
    music_dir.mkdir()
    track_path = str(music_dir / "Artist - Club.flac")
    _write_synthetic_flac(track_path, mode="dark_intro")
    svc.iniciar_auditoria(
        str(music_dir),
        opts={"fftLossless": True, "beatgrid": False, "hotCues8": False, "trimSilences": False},
    )

    monkeypatch.setattr(server_api, "get_main_web", lambda: type("MW", (), {"audit_svc": svc})())
    client = TestClient(server_api.app)

    resp = client.post(
        "/api/audit/hydrate",
        json={
            "tracks": [
                {
                    "path": track_path,
                    "calidad": "Pendiente Auditoría",
                    "perdida": "Sin auditar",
                    "filesize": os.path.getsize(track_path),
                    "comment": "Estructura: Intro 32b -> Drop c.17 -> Break c.33 -> Outro 32b. Ubicación DJ: Peak time.",
                }
            ]
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["hydrated_count"] == 1
    tr = body["tracks"][0]
    assert tr["is_audited"] is True
    assert tr["calidad"] != "Pendiente Auditoría"
    assert tr["perdida"] != "Sin auditar"
    assert tr["comment"].startswith("Ubicación DJ: Peak time.")


def test_quality_thresholds_tolerate_soft_flac_195_and_high_vbr_mp3(monkeypatch, tmp_path):
    from services.export_service import ExportService

    svc = _make_isolated_service(monkeypatch, tmp_path)
    exp = ExportService()

    # 1) FLAC con caída suave 19.7 kHz -> NO se marca FLAC FAKE
    flac_soft = svc.diagnosticar_calidad_audio(
        filepath="classic_90s.flac",
        cutoff_khz=19.7,
        samplerate=44100,
        bit_depth=16,
        bitrate_kbps=890,
        fmt="FLAC",
    )
    assert flac_soft["es_fake"] is False
    assert flac_soft["status"] == "FLAC (Corte Suave)"
    assert exp._bad_quality_reason({**flac_soft, "title": "Classic", "path": "/m/classic.flac"}) == ""

    # 2) Caché antigua de FLAC 19.7 kHz marcada como FAKE se actualiza al hidratar
    upgraded = AuditCacheDB.apply_audit_cache_row(
        {"path": "/m/classic.flac", "format": "FLAC"},
        {
            "filepath": "/m/classic.flac",
            "format": "FLAC",
            "cutoff_khz": 19.7,
            "bitrate_kbps": 890,
            "sample_rate_khz": 44.1,
            "status": "FLAC FAKE",
            "calidad": "Media-Alta (Origen MP3 320k)",
            "es_fake": 1,
            "filesize": 35_000_000,
        },
        normalize_comment=False,
    )
    assert upgraded["es_fake"] is False
    assert upgraded["status"] == "FLAC (Corte Suave)"
    assert exp._bad_quality_reason(upgraded) == ""

    # 3) MP3 VBR >= 250 kbps con corte >= 19.5 kHz -> calidad Alta sin alerta
    mp3_vbr = svc.diagnosticar_calidad_audio(
        filepath="vbr_ok.mp3",
        cutoff_khz=19.8,
        samplerate=48000,
        bit_depth=16,
        bitrate_kbps=256,
        fmt="MP3",
    )
    assert mp3_vbr["calidad"] == "Alta"
    assert exp._bad_quality_reason({**mp3_vbr, "title": "VBR OK", "path": "/m/vbr.mp3"}) == ""

    # 4) MP3 320 kbps falso (corte 15.8 kHz) -> Baja y alertado en Excel
    mp3_upscaled = svc.diagnosticar_calidad_audio(
        filepath="upscaled_320.mp3",
        cutoff_khz=15.8,
        samplerate=44100,
        bit_depth=16,
        bitrate_kbps=320,
        fmt="MP3",
    )
    assert mp3_upscaled["calidad"] == "Baja"
    assert exp._bad_quality_reason({**mp3_upscaled, "title": "Upscaled", "path": "/m/up.mp3"}) != ""
