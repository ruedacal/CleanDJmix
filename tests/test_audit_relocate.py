from pathlib import Path
from services.audit_service import AuditService


def test_resolver_ruta_relocalizada_encuentra_archivo_movido_a_music(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    music_dir = tmp_path / "Music" / "tech_house"
    music_dir.mkdir(parents=True)
    moved_file = music_dir / "Encore Une Fois.mp3"
    moved_file.write_bytes(b"ID3" + b"\x00" * 128)

    old_path = str(tmp_path / "Downloads" / "tech_house" / "Encore Une Fois.mp3")
    resolved = AuditService.resolver_ruta_relocalizada(old_path, use_index=False)
    assert resolved == str(moved_file)


def test_resolver_ruta_relocalizada_indice_subcarpeta_anidada(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    nested = tmp_path / "Music" / "FLACs" / "Sub"
    nested.mkdir(parents=True)
    target = nested / "Tarkno - Impulse.flac"
    target.write_bytes(b"fLaC" + b"\x00" * 128)

    old_path = str(tmp_path / "Downloads" / "DESC FLACORA" / "Tarkno - Impulse.flac")
    resolved = AuditService.resolver_ruta_relocalizada(old_path, use_index=True)
    assert resolved == str(target)


def test_escanear_archivos_relocaliza_y_registra_origen(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    dest = tmp_path / "Music" / "tech_house"
    dest.mkdir(parents=True)
    real_track = dest / "Track01.mp3"
    real_track.write_bytes(b"ID3" + b"\x00" * 64)

    old_path = str(tmp_path / "Downloads" / "tech_house" / "Track01.mp3")
    missing_path = str(tmp_path / "Downloads" / "tech_house" / "NoExiste.mp3")
    relocated_map = {}

    scanned = AuditService._escanear_archivos_audio_recursivo(
        [old_path, missing_path],
        (".mp3", ".flac"),
        relocated_map=relocated_map,
    )
    assert len(scanned) == 1
    assert scanned[0][0] == str(real_track)
    assert relocated_map == {str(real_track): old_path}
