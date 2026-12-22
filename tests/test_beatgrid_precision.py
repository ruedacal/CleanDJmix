import numpy as np
import soundfile as sf

from infrastructure.audio_processor import AudioProcessorService
from services.audit_service import AuditService


def _synth_kick_track(tmp_path, name: str, bpm: float, downbeat_ms: float, sr: int = 44100, dur_sec: float = 50.0, silent_intro_kicks: int = 0) -> str:
    """Genera un WAV sintético con bombos subgraves reales a exactamente `bpm` y `downbeat_ms`."""
    total = int(dur_sec * sr)
    audio = np.zeros(total, dtype=np.float32)

    beat_sec = 60.0 / bpm
    kick_len = int(0.14 * sr)
    t_k = np.arange(kick_len, dtype=np.float64) / sr
    # Pitch drop típico de bombo 130 Hz -> 48 Hz con ataque limpio al frente
    freq = 48.0 + 90.0 * np.exp(-t_k / 0.018)
    phase = 2.0 * np.pi * np.cumsum(freq) / sr
    amp = np.exp(-t_k / 0.045) * np.minimum(1.0, t_k / 0.002)
    kick = (np.sin(phase) * amp * 0.85).astype(np.float32)

    t_start = downbeat_ms / 1000.0
    n_beats = int((dur_sec - t_start - 0.3) / beat_sec)
    for b in range(silent_intro_kicks, n_beats):
        pos = int(round((t_start + b * beat_sec) * sr))
        if 0 <= pos and pos + kick_len < total:
            audio[pos:pos + kick_len] += kick

    # Silencio inicial muy leve/ruido mínimo antes del primer golpe si hay silent_intro_kicks
    path = tmp_path / name
    sf.write(str(path), audio, sr, format="WAV")
    return str(path)


def test_44100_bpm_zero_hop_drift_and_kick_downbeat(tmp_path):
    """A 44.1 kHz, hop=22 -> actual_fs=2004.545 Hz: no debe derivar -0.30 BPM y debe clavar el downbeat."""
    wav_125 = _synth_kick_track(tmp_path, "house_125.wav", bpm=125.00, downbeat_ms=245.0, sr=44100, dur_sec=55.0)

    bpm_est = AudioProcessorService.calcular_bpm_acustico_exacto(wav_125, bpm_hint=0.0)
    trim_ms, db_ms = AudioProcessorService.detectar_trim_y_downbeat(wav_125, bpm=bpm_est)

    assert abs(bpm_est - 125.00) <= 0.02, f"Expected 125.00, got {bpm_est}"
    assert db_ms >= trim_ms
    assert abs(db_ms - 245.0) <= 10.0, f"Expected downbeat near 245.0ms kick attack, got {db_ms}ms"


def test_analog_non_integer_and_slow_tempo_detection(tmp_path):
    """Soporta tempos <105 BPM (94.00 Reggaetón) y tempos decimales analógicos (159.06)."""
    wav_94 = _synth_kick_track(tmp_path, "reggaeton_94.wav", bpm=94.00, downbeat_ms=120.0, sr=44100, dur_sec=50.0)
    wav_159 = _synth_kick_track(tmp_path, "acid_159_06.wav", bpm=159.06, downbeat_ms=80.0, sr=44100, dur_sec=55.0)

    bpm_94 = AudioProcessorService.calcular_bpm_acustico_exacto(wav_94, bpm_hint=0.0)
    bpm_159 = AudioProcessorService.calcular_bpm_acustico_exacto(wav_159, bpm_hint=159.02)

    assert abs(bpm_94 - 94.00) <= 0.05, f"Expected 94.00 BPM, got {bpm_94}"
    assert abs(bpm_159 - 159.06) <= 0.04, f"Expected ~159.06 BPM, got {bpm_159}"


def test_delayed_kick_intro_projects_back_to_beat_lattice(tmp_path):
    """Cuando la intro dura >12s sin bombos (16 compases=32 beats), proyecta la fase del bombo hacia la cabecera."""
    # Pista 125 BPM (beat=480ms): primer bombo tras 15s (32 beats -> 15.36s + 180ms = 15.54s)
    wav_delayed = _synth_kick_track(tmp_path, "delayed_intro.wav", bpm=125.00, downbeat_ms=180.0, sr=44100, dur_sec=55.0, silent_intro_kicks=32)

    bpm_est, trim_ms, db_ms, _ = AudioProcessorService._resolver_bpm_y_downbeat_acustico(wav_delayed, bpm_hint=125.0)
    assert abs(bpm_est - 125.00) <= 0.02
    # Verificar congruencia de fase modulo beat_sec con el primer bombo en 15.54s
    beat_ms = 60000.0 / 125.0
    phase_diff = abs(((15540.0 - db_ms) % beat_ms))
    if phase_diff > beat_ms * 0.5:
        phase_diff = beat_ms - phase_diff
    assert phase_diff <= 10.0, f"Expected grid in phase with kicks at 15.54s, db={db_ms}ms, diff={phase_diff:.1f}ms"


def test_analizar_trim_downbeat_returns_verified_bpm(tmp_path):
    """AuditService.analizar_trim_downbeat devuelve el BPM acústico verificado junto al downbeat."""
    wav_125 = _synth_kick_track(tmp_path, "verify_bpm.wav", bpm=125.00, downbeat_ms=110.0, sr=44100, dur_sec=50.0)
    svc = AuditService()
    res = svc.analizar_trim_downbeat(wav_125, track_id=7)
    assert res["status"] == "ok"
    assert abs(float(res["bpm"]) - 125.00) <= 0.02
    assert abs(float(res["first_downbeat_ms"]) - 110.0) <= 10.0


def test_hard_techno_170_not_halved_to_85(tmp_path):
    """Pistas rápidas de 170 BPM no deben dividirse a 85 BPM (octava correcta)."""
    wav_170 = _synth_kick_track(tmp_path, "hardtechno_170.wav", bpm=170.00, downbeat_ms=65.0, sr=44100, dur_sec=50.0)
    bpm_est = AudioProcessorService.calcular_bpm_acustico_exacto(wav_170, bpm_hint=0.0)
    assert abs(bpm_est - 170.00) <= 0.05, f"Expected ~170.00 BPM, got {bpm_est}"


def test_truncated_flac_flagged_as_corrupt(tmp_path):
    """Un FLAC con cabecera de duración larga pero stream truncado se marca como corrupto."""
    wav_src = _synth_kick_track(tmp_path, "long_src.wav", bpm=140.00, downbeat_ms=50.0, sr=44100, dur_sec=10.0)
    flac_path = tmp_path / "truncated.flac"
    sf.write(str(flac_path), sf.read(wav_src)[0], 44100, format="FLAC")
    raw = flac_path.read_bytes()
    # Truncar la mitad final del bitstream FLAC conservando cabecera STREAMINFO
    flac_path.write_bytes(raw[: len(raw) // 2])

    svc = AuditService()
    res = svc.analizar_espectro_fft(str(flac_path))
    assert res["es_fake"] is True
    assert res["calidad"] == "Corrupto"
    assert res["badge_color"] == "red"
    assert "Corrupto" in res["status"] or "Truncado" in res["status"]


def test_rolling_sub_bass_and_sample_zero_kick_stay_locked_on_attack(tmp_path):
    """Un subgrave retardado (+120ms, estilo sidechain/rumble) no debe desplazar el BeatGrid fuera del ataque del bombo."""
    import base64
    import struct
    from mutagen.flac import FLAC

    sr = 44100
    dur = 50.0
    total = int(dur * sr)
    bpm = 135.0
    beat_sec = 60.0 / bpm

    def _build_rolling_track(name: str, downbeat_ms: float) -> str:
        audio = np.zeros(total, dtype=np.float32)
        kick_len = int(0.08 * sr)
        t_k = np.arange(kick_len, dtype=np.float64) / sr
        kick_freq = 65.0 + 140.0 * np.exp(-t_k / 0.012)
        kick_amp = np.exp(-t_k / 0.025) * np.minimum(1.0, t_k / 0.001)
        kick = (np.sin(2.0 * np.pi * np.cumsum(kick_freq) / sr) * kick_amp * 0.65).astype(np.float32)

        # Sub-bass retardado fuerte a +120ms del bombo (55 Hz puro, sin punch alto)
        sub_len = int(0.16 * sr)
        t_s = np.arange(sub_len, dtype=np.float64) / sr
        sub_env = np.sin(np.pi * np.minimum(1.0, t_s / 0.14))
        sub_bass = (np.sin(2.0 * np.pi * 55.0 * t_s) * sub_env * 0.78).astype(np.float32)

        t_start = downbeat_ms / 1000.0
        n_beats = int((dur - t_start - 0.3) / beat_sec)
        for b in range(n_beats):
            pos = int(round((t_start + b * beat_sec) * sr))
            if 0 <= pos and pos + kick_len < total:
                audio[pos:pos + kick_len] += kick
            s_pos = pos + int(0.120 * sr)
            if 0 <= s_pos and s_pos + sub_len < total:
                audio[s_pos:s_pos + sub_len] += sub_bass

        out_flac = tmp_path / name
        sf.write(str(out_flac), np.clip(audio, -0.95, 0.95), sr, format="FLAC")
        return str(out_flac)

    f_offset = _build_rolling_track("rolling_120ms.flac", 120.0)
    bpm_est, _, db_ms, _ = AudioProcessorService._resolver_bpm_y_downbeat_acustico(f_offset, bpm_hint=135.0)
    assert abs(bpm_est - 135.0) <= 0.03
    assert abs(db_ms - 120.0) <= 10.0, f"Expected front kick lock near 120ms, got {db_ms}ms"

    # Downbeat en sample 0 (0.0ms) debe quedarse en <=12ms sin saltar a 444ms ni 120ms,
    # y escribir_metadatos_pro no debe perder 0.0 por falsy ni conservar tags obsoletos.
    f_zero = _build_rolling_track("rolling_zero.flac", 0.0)
    bpm_z, _, db_z, _ = AudioProcessorService._resolver_bpm_y_downbeat_acustico(f_zero, bpm_hint=135.0)
    assert abs(bpm_z - 135.0) <= 0.03
    assert db_z <= 12.0, f"Expected Beat 1 near 0.0ms instead of jumping beat/sub, got {db_z}ms"

    flac_obj = FLAC(f_zero)
    flac_obj["FIRST_DOWNBEAT_MS"] = ["120.1"]
    flac_obj.save()

    ok = AudioProcessorService.escribir_metadatos_pro(
        f_zero,
        {"title": "Zero Kick", "artist": "Test", "bpm": "135.00", "key": "6A", "first_downbeat_ms": 0.0, "trim_start_ms": 0.0, "skip_cover": True},
        modo_serato=True,
    )
    assert ok is True
    updated = FLAC(f_zero)
    assert updated["FIRST_DOWNBEAT_MS"][0] == "0.0"
    b64_raw = updated["SERATO_BEATGRID"][0]
    pad_len = (-len(b64_raw)) % 4
    bg_raw = base64.b64decode(b64_raw + ("=" * pad_len))
    marker_off = bg_raw.find(b"Serato BeatGrid\x00") + 16 + 6
    pos_sec, bg_bpm = struct.unpack(">ff", bg_raw[marker_off:marker_off + 8])
    assert pos_sec == 0.0 and abs(bg_bpm - 135.0) < 1e-3


def test_validar_beatgrid_acustico_flags_offgrid_and_confirms_ok(tmp_path):
    sr = 44100
    beat_sec = 60.0 / 135.0
    total = int(sr * 12.0)
    y = np.zeros(total, dtype=np.float32)
    t_s = 0.0
    while t_s + 0.14 < 12.0:
        idx = int(round(t_s * sr))
        tk = np.arange(int(0.06 * sr), dtype=np.float32) / sr
        env = np.exp(-tk * 38.0)
        freq = 50.0 + 130.0 * np.exp(-tk * 55.0)
        y[idx:idx + len(tk)] += 0.85 * env * np.sin(2 * np.pi * freq * tk).astype(np.float32)
        t_s += beat_sec

    fpath = str(tmp_path / "kick_grid_check.flac")
    sf.write(fpath, y, sr, format="FLAC", subtype="PCM_16")

    ok_res = AudioProcessorService.validar_beatgrid_acustico(fpath, 135.0, 0.0)
    assert ok_res["grid_status"] == "ok"
    assert ok_res["phase_err_ms"] < 15.0

    bad_res = AudioProcessorService.validar_beatgrid_acustico(fpath, 135.0, 120.0)
    assert bad_res["grid_status"] == "offgrid"
    assert bad_res["phase_err_ms"] >= 90.0


def test_auditar_beatgrids_lote_recalibrates_offgrid_track(tmp_path):
    from services.audit_service import AuditService

    sr = 44100
    beat_sec = 60.0 / 135.0
    y = np.zeros(int(sr * 12.0), dtype=np.float32)
    t_s = 0.0
    while t_s + 0.14 < 12.0:
        idx = int(round(t_s * sr))
        tk = np.arange(int(0.06 * sr), dtype=np.float32) / sr
        env = np.exp(-tk * 38.0)
        freq = 50.0 + 130.0 * np.exp(-tk * 55.0)
        y[idx:idx + len(tk)] += 0.85 * env * np.sin(2 * np.pi * freq * tk).astype(np.float32)
        t_s += beat_sec

    fpath = str(tmp_path / "recalib_test.flac")
    sf.write(fpath, y, sr, format="FLAC", subtype="PCM_16")

    svc = AuditService()
    res = svc.auditar_beatgrids_lote(
        [{"id": 1, "path": fpath, "b": "135.00", "first_downbeat_ms": 120.0, "duration_sec": 12.0}],
        recalibrar_offgrid=True,
    )
    assert res["status"] == "ok"
    assert res["counts"]["recalibrated"] == 1
    assert res["counts"]["ok"] == 1
    patch = res["patches"][0]
    assert patch["grid_status"] == "ok"
    assert patch["first_downbeat_ms"] <= 12.0
    assert patch["recalibrated"] is True


def _synth_reggaeton_dembow_track(tmp_path, name: str, bpm: float = 95.0, dur_sec: float = 36.0, downbeat_ms: float = 0.0) -> str:
    """Genera un FLAC sintético de reggaetón con dembow real (bombo 4/4 + caja síncopa 3/8 y 3/4 de compás)."""
    sr = 44100
    total = int(dur_sec * sr)
    audio = np.zeros(total, dtype=np.float32)
    beat_sec = 60.0 / bpm

    kick_len = int(0.14 * sr)
    t_k = np.arange(kick_len, dtype=np.float64) / sr
    kick = (np.sin(2.0 * np.pi * np.cumsum(48.0 + 85.0 * np.exp(-t_k / 0.018)) / sr) * np.exp(-t_k / 0.045) * 0.85).astype(np.float32)

    snare_len = int(0.08 * sr)
    t_s = np.arange(snare_len, dtype=np.float64) / sr
    snare = (np.sin(2.0 * np.pi * 210.0 * t_s) * np.exp(-t_s / 0.025) * 0.72).astype(np.float32)

    t_start = downbeat_ms / 1000.0
    n_beats = int((dur_sec - t_start - 0.3) / beat_sec)
    for b in range(n_beats):
        t_b = t_start + b * beat_sec
        pos_k = int(round(t_b * sr))
        if pos_k + kick_len < total:
            audio[pos_k:pos_k + kick_len] += kick
        # Tresillo dembow: golpe de caja en +0.375 beat (si b par) o siempre +0.375 y +0.75 beat
        for frac in (0.375, 0.75):
            pos_s = int(round((t_b + frac * beat_sec) * sr))
            if pos_s + snare_len < total:
                audio[pos_s:pos_s + snare_len] += snare

    out = tmp_path / name
    sf.write(str(out), np.clip(audio, -0.95, 0.95), sr, format="FLAC", subtype="PCM_16")
    return str(out)


def test_dembow_tresillo_95_not_misdetected_as_126_67_and_recalibrates(tmp_path):
    """Un patrón dembow real a 95 BPM (con síncopa 4/3 = 126.67) debe resolverse a 95.00 BPM
    y validar_beatgrid_acustico/auditar_beatgrids_lote deben detectar y recalibrar 126.67 -> 95.00."""
    dembow_flac = _synth_reggaeton_dembow_track(tmp_path, "dembow_95.flac", bpm=95.00, dur_sec=38.0)

    bpm_est = AudioProcessorService.calcular_bpm_acustico_exacto(dembow_flac, bpm_hint=126.67)
    assert abs(bpm_est - 95.00) <= 0.10, f"Expected ~95.00 BPM (not 4/3=126.67), got {bpm_est}"

    bad_grid = AudioProcessorService.validar_beatgrid_acustico(dembow_flac, 126.67, 0.0)
    assert bad_grid["grid_status"] == "offbeat", f"Expected 4/3 BPM metric error to flag offbeat, got {bad_grid}"

    svc = AuditService()
    res = svc.auditar_beatgrids_lote(
        [{"id": 1, "path": dembow_flac, "b": "126.67", "first_downbeat_ms": 0.0, "duration_sec": 38.0}],
        recalibrar_offgrid=True,
    )
    assert res["status"] == "ok"
    assert res["counts"]["recalibrated"] == 1
    patch = res["patches"][0]
    assert abs(float(patch["bpm"]) - 95.00) <= 0.10, f"Expected recalibrated BPM ~95.00, got {patch['bpm']}"
    assert patch["grid_status"] == "ok"


def test_slow_reggaeton_84_with_offbeat_hats_not_doubled_to_168(tmp_path):
    """Un reggaetón lento a 84 BPM con hi-hats/caja a +0.5 beat no debe duplicarse a 168 BPM."""
    sr = 44100
    dur = 38.0
    total = int(dur * sr)
    audio = np.zeros(total, dtype=np.float32)
    beat_sec = 60.0 / 84.0
    kick_len = int(0.14 * sr)
    t_k = np.arange(kick_len, dtype=np.float64) / sr
    kick = (np.sin(2.0 * np.pi * np.cumsum(48.0 + 85.0 * np.exp(-t_k / 0.018)) / sr) * np.exp(-t_k / 0.045) * 0.85).astype(np.float32)
    hat_len = int(0.05 * sr)
    t_h = np.arange(hat_len, dtype=np.float64) / sr
    hat = (np.sin(2.0 * np.pi * 240.0 * t_h) * np.exp(-t_h / 0.015) * 0.55).astype(np.float32)

    for b in range(int((dur - 0.3) / beat_sec)):
        pos_k = int(round((b * beat_sec) * sr))
        if pos_k + kick_len < total:
            audio[pos_k:pos_k + kick_len] += kick
        pos_h = int(round(((b + 0.5) * beat_sec) * sr))
        if pos_h + hat_len < total:
            audio[pos_h:pos_h + hat_len] += hat

    fpath = str(tmp_path / "slow_reggaeton_84.flac")
    sf.write(fpath, np.clip(audio, -0.95, 0.95), sr, format="FLAC", subtype="PCM_16")
    bpm_est = AudioProcessorService.calcular_bpm_acustico_exacto(fpath, bpm_hint=168.0)
    assert abs(bpm_est - 84.00) <= 0.15, f"Expected ~84.00 BPM (not 2x=168.0), got {bpm_est}"


def test_acoustic_key_detection_and_stale_tag_override(tmp_path):
    """El detector CQT nativo identifica La menor (8A) sin depender de librosa/pkg_resources,
    corrige un tag INITIALKEY/KEY erróneo (12A) en analizar_track_avanzado y escribir_metadatos_pro."""
    from mutagen.flac import FLAC

    sr = 44100
    dur = 12.0
    t = np.arange(int(dur * sr), dtype=np.float64) / sr
    # Progresión inequívoca en La menor (Am - F - G - Am): fundamentales + armónicos claros
    audio = np.zeros_like(t, dtype=np.float32)
    chords = [
        (0.0, 3.0, [110.0, 220.0, 261.63, 329.63, 440.0]),   # Am (A2, A3, C4, E4, A4)
        (3.0, 6.0, [87.31, 174.61, 220.0, 261.63, 349.23]),  # F
        (6.0, 9.0, [98.0, 196.0, 246.94, 293.66, 392.0]),    # G
        (9.0, 12.0, [110.0, 220.0, 261.63, 329.63, 440.0]),  # Am
    ]
    for s0, s1, freqs in chords:
        mask = (t >= s0) & (t < s1)
        sig = np.zeros(np.sum(mask), dtype=np.float64)
        for idx_f, hz in enumerate(freqs):
            w = 0.28 if idx_f == 0 else 0.16
            sig += w * np.sin(2.0 * np.pi * hz * t[mask])
        audio[mask] = sig.astype(np.float32)

    fpath = str(tmp_path / "am_progression.flac")
    sf.write(fpath, np.column_stack([audio, audio]), sr, format="FLAC", subtype="PCM_16")
    f_obj = FLAC(fpath)
    f_obj["TITLE"] = ["Prog Am"]
    f_obj["ARTIST"] = ["Test"]
    f_obj["INITIALKEY"] = ["12A"]  # Tag erróneo previo
    f_obj["KEY"] = ["12A"]
    f_obj.save()

    k_res = AudioProcessorService.detectar_tonalidad_acustica(fpath, existing_key="12A")
    assert k_res["status"] == "ok"
    assert k_res["key"] == "8A", f"Expected 8A (A minor), got {k_res}"
    assert k_res["confidence"] >= 0.60

    svc = AuditService()
    lib_res = svc.detectar_bpm_tonalidad_librosa(fpath)
    assert lib_res["status"] == "ok"
    assert lib_res["key"] == "8A"

    adv = AudioProcessorService.analizar_track_avanzado(fpath, fast_mode=False)
    assert adv["key"] == "8A", f"Expected analizar_track_avanzado to replace stale 12A with 8A, got {adv['key']}"

    ok_wr = AudioProcessorService.escribir_metadatos_pro(
        fpath, {"title": "Prog Am", "artist": "Test", "bpm": "120.00", "key": "8A", "skip_cover": True}
    )
    assert ok_wr is True
    updated = FLAC(fpath)
    assert updated["INITIALKEY"] == ["8A"]
    assert updated["KEY"] == ["8A"]


