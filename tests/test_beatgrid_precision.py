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
