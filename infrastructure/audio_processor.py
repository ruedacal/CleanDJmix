import os
import re
import math
import struct
import base64
from mutagen import File as MutagenFile
from mutagen.flac import FLAC, FLACNoHeaderError, Picture
from mutagen.mp3 import MP3
from mutagen.id3 import ID3, TIT1, TIT2, TPE1, TALB, TBPM, TKEY, COMM, TCON, TSRC, GEOB, TXXX, APIC, TPE4, TCOM, TYER, TPUB, ID3NoHeaderError
from mutagen.aiff import AIFF
from mutagen.mp4 import MP4, MP4Cover

CAMELOT_MAP = {
    "C": "8B", "Am": "8A", "G": "9B", "Em": "9A", "D": "10B", "Bm": "10A",
    "A": "11B", "F#m": "11A", "Gb": "2B", "E": "12B", "C#m": "12A", "Dbm": "12A",
    "B": "1B", "G#m": "1A", "Abm": "1A", "F#": "2B", "D#m": "2A", "Ebm": "2A",
    "Db": "3B", "C#": "3B", "Bbm": "3A", "A#m": "3A", "Ab": "4B", "G#": "4B", "Fm": "4A",
    "Eb": "5B", "D#": "5B", "Cm": "5A", "Bb": "6B", "A#": "6B", "Gm": "6A", "F": "7B", "Dm": "7A"
}

class AudioProcessorService:
    @staticmethod
    def normalizar_key(raw_key: str) -> str:
        if not raw_key:
            return ""
        rk = str(raw_key).strip()
        valid = {f"{i}{L}" for i in range(1, 13) for L in ("A", "B")}
        if rk.upper() in valid:
            return rk.upper()
        return CAMELOT_MAP.get(rk, rk.upper())

    @staticmethod
    def _parsear_nombre(filename: str):
        base = os.path.splitext(filename)[0]
        base = re.sub(r"^\d+[\s._-]+", "", base)
        if " - " in base:
            partes = base.split(" - ", 1)
            return partes[0].strip(), partes[1].strip()
        return "Desconocido", base.strip()

    @staticmethod
    def detectar_formato_audio(ruta: str) -> str:
        """Determina de forma ultrarrápida y precisa el formato real del contenedor de audio
        analizando sus magic bytes iniciales en lugar de fiarse a ciegas de la extensión de archivo.
        Resuelve archivos con extensión alterada (ej. MP3 o M4A guardados como .flac).
        Retorna: 'flac', 'mp3', 'm4a', 'aiff', 'wav', 'ogg' o la extensión normalizada."""
        if not ruta or not os.path.exists(ruta):
            return ""
        try:
            with open(ruta, "rb") as fp:
                head = fp.read(128)
            
            # 1. FLAC nativo canónico
            if head.startswith(b"fLaC"):
                return "flac"
            
            # 2. Cabecera ID3v2 (puede ser MP3 legítimo o un stream FLAC con tag ID3 previo)
            if head.startswith(b"ID3"):
                if len(head) >= 10:
                    tag_size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
                    total_id3 = 10 + tag_size
                    try:
                        with open(ruta, "rb") as fp2:
                            fp2.seek(total_id3)
                            if fp2.read(4) == b"fLaC":
                                return "flac"
                    except Exception:
                        pass
                return "mp3"
            
            # 3. Frames de sincronización MPEG ADTS / MP3 sin ID3 (0xFF 0xEx / 0xFx)
            if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
                return "mp3"
            
            # 4. Contenedores MP4 / M4A / AAC (ftyp o moov atom en los primeros 32 bytes)
            if b"ftyp" in head[:32] or b"moov" in head[:32]:
                return "m4a"
            
            # 5. AIFF / AIF (FORM + AIFF o AIFC)
            if head.startswith(b"FORM") and (b"AIFF" in head[:16] or b"AIFC" in head[:16]):
                return "aiff"
            
            # 6. WAV (RIFF + WAVE)
            if head.startswith(b"RIFF") and b"WAVE" in head[:16]:
                return "wav"
            
            # 7. Ogg Vorbis / Opus (OggS)
            if head.startswith(b"OggS"):
                return "ogg"
        except Exception:
            pass

        # Fallback a la extensión de archivo normalizada
        ext = os.path.splitext(ruta)[1].lower().replace(".", "")
        if ext in ("aif", "aiff"):
            return "aiff"
        if ext in ("mp4", "m4a", "aac", "alac"):
            return "m4a"
        return ext

    @staticmethod
    def _cargar_contexto_audio(ruta: str) -> dict:
        """Decodifica en una sola pasada de disco (single-open) las ventanas representativas
        e integridad física del archivo para compartirlas entre BPM, Key, Energy, Mood, GenreDSP y Welch FFT."""
        if not ruta or not os.path.exists(ruta):
            return None
        fsize = os.path.getsize(ruta)
        if fsize < 1024:
            return None
        ext = os.path.splitext(ruta)[1].lower()
        is_lossless_sf = ext in (".flac", ".wav", ".aiff", ".aif")
        try:
            import soundfile as sf
            import numpy as np

            with sf.SoundFile(ruta) as f:
                sr = int(f.samplerate or 0)
                total_frames = int(len(f) or 0)
                if sr <= 0 or total_frames <= 0:
                    return {"sr": 0, "total_frames": 0, "dur_total": 0.0, "fsize": fsize, "integ_checked": True, "integ_ok": False, "integ_msg": "Cabecera de audio inválida"}
                dur_total = float(total_frames) / float(sr)
                if is_lossless_sf and dur_total > 45.0 and fsize < 400_000:
                    return {"sr": sr, "total_frames": total_frames, "dur_total": dur_total, "fsize": fsize, "integ_checked": True, "integ_ok": False, "integ_msg": f"Archivo truncado ({fsize // 1024} KB para {dur_total:.0f}s)"}

                def _to_mono(arr):
                    if arr.ndim <= 1:
                        return arr
                    if arr.shape[1] == 2:
                        return (arr[:, 0] + arr[:, 1]) * np.float32(0.5)
                    return np.mean(arr, axis=1)

                head_sec = min(32.0 if dur_total > 110.0 else (36.0 if dur_total > 50.0 else 44.0), dur_total)
                head_frames = min(total_frames, max(1, int(round(head_sec * sr))))
                f.seek(0)
                d_head = f.read(head_frames, dtype="float32")
                head_mono = _to_mono(d_head)

                windows = []
                if dur_total > 110.0:
                    for w_frac, w_sec in ((0.30, 16.0), (0.66, 16.0)):
                        off_w = round(dur_total * w_frac, 3)
                        st_w = min(total_frames - 1, int(round(off_w * sr)))
                        fr_w = min(total_frames - st_w, int(round(min(w_sec, max(8.0, dur_total - off_w - 1.5)) * sr)))
                        if fr_w > sr * 8:
                            f.seek(st_w)
                            dw = f.read(fr_w, dtype="float32")
                            if len(dw) == 0:
                                return {"sr": sr, "total_frames": total_frames, "dur_total": dur_total, "fsize": fsize, "integ_checked": True, "integ_ok": False, "integ_msg": "Tramo intermedio ilegible"}
                            windows.append((off_w, _to_mono(dw)))
                elif dur_total > 50.0:
                    off_w = round(dur_total * 0.55, 3)
                    st_w = min(total_frames - 1, int(round(off_w * sr)))
                    fr_w = min(total_frames - st_w, int(round(16.0 * sr)))
                    if fr_w > sr * 8:
                        f.seek(st_w)
                        dw = f.read(fr_w, dtype="float32")
                        if len(dw) == 0:
                            return {"sr": sr, "total_frames": total_frames, "dur_total": dur_total, "fsize": fsize, "integ_checked": True, "integ_ok": False, "integ_msg": "Tramo intermedio ilegible"}
                        windows.append((off_w, _to_mono(dw)))
                elif is_lossless_sf and total_frames > 2048:
                    mid_start = total_frames // 2
                    mid_frames = min(max(1024, sr // 4), total_frames - mid_start)
                    f.seek(mid_start)
                    d_mid = f.read(mid_frames, dtype="float32")
                    if len(d_mid) == 0:
                        return {"sr": sr, "total_frames": total_frames, "dur_total": dur_total, "fsize": fsize, "integ_checked": True, "integ_ok": False, "integ_msg": "Tramo intermedio ilegible"}

                tail_mono = None
                tail_start_frame = 0
                tail_sec = min(4.5, dur_total * 0.5)
                tail_frames = int(tail_sec * sr)
                if tail_frames > 0 and total_frames > tail_frames:
                    tail_start_frame = total_frames - tail_frames
                    f.seek(tail_start_frame)
                    td = f.read(tail_frames, dtype="float32")
                    if len(td) == 0 and is_lossless_sf:
                        return {"sr": sr, "total_frames": total_frames, "dur_total": dur_total, "fsize": fsize, "integ_checked": True, "integ_ok": False, "integ_msg": "Cola de audio vacía / truncada"}
                    tail_mono = _to_mono(td)
                elif is_lossless_sf and total_frames > 0:
                    tail_start_frame = max(0, total_frames - max(1, sr))
                    tf_chk = min(max(1024, sr // 4), total_frames - tail_start_frame)
                    f.seek(tail_start_frame)
                    d_tail = f.read(tf_chk, dtype="float32")
                    if len(d_tail) == 0:
                        return {"sr": sr, "total_frames": total_frames, "dur_total": dur_total, "fsize": fsize, "integ_checked": True, "integ_ok": False, "integ_msg": "Cola de audio vacía / truncada"}

                subtype = str(getattr(f, "subtype", "") or "")
                return {
                    "ruta": ruta,
                    "sr": sr,
                    "total_frames": total_frames,
                    "dur_total": dur_total,
                    "fsize": fsize,
                    "channels": int(getattr(f, "channels", 2) or 2),
                    "subtype": subtype,
                    "format": str(getattr(f, "format", "") or ""),
                    "head_mono": head_mono,
                    "windows": windows,
                    "tail_mono": tail_mono,
                    "tail_start_frame": tail_start_frame,
                    "integ_checked": True,
                    "integ_ok": True,
                    "integ_msg": "",
                }
        except Exception as exc:
            if is_lossless_sf:
                return {"sr": 0, "total_frames": 0, "dur_total": 0.0, "fsize": fsize, "integ_checked": True, "integ_ok": False, "integ_msg": f"Stream truncado/corrupto ({type(exc).__name__})"}
            return None

    @staticmethod
    def calcular_dsp_energia_y_bailabilidad(ruta: str, bpm: float = 126.0, audio_ctx: dict = None) -> tuple:
        """Calcula de forma acústica real la Energía (⚡) y Bailabilidad (🕺) mediante
        RMS, Crest Factor y estabilidad del flujo rítmico.
        Erradica fórmulas sintéticas de BPM. Devuelve (energy_pct, danceability_pct)."""
        try:
            import numpy as np
            mono = None
            sr = 44100
            if isinstance(audio_ctx, dict) and audio_ctx.get("head_mono") is not None and audio_ctx.get("sr"):
                sr = int(audio_ctx["sr"])
                hm = audio_ctx["head_mono"]
                mono = hm[:min(len(hm), int(round(14.0 * sr)))]
            else:
                mono, sr = AudioProcessorService._cargar_audio_head_resiliente(ruta, max_sec=14.0)
            if mono is not None and len(mono) >= sr * 2:
                peak = float(np.max(np.abs(mono)) + 1e-12)
                rms = float(np.sqrt(np.mean(mono ** 2)) + 1e-12)
                rms_db = 20.0 * np.log10(rms)
                peak_db = 20.0 * np.log10(peak)
                crest_db = max(3.0, peak_db - rms_db)

                # 1. Energía acústica real (sonoridad RMS + Crest Factor)
                norm_crest = np.clip(1.0 - (crest_db - 4.5) / 16.0, 0.0, 1.0)
                norm_rms = np.clip((rms_db + 26.0) / 18.0, 0.0, 1.0)
                calc_energy = int(np.clip(round((norm_crest * 0.55 + norm_rms * 0.45) * 100), 30, 98))

                # 2. Bailabilidad real vectorizada (flujo rítmico y congruencia de tempo bailable)
                hop = 512
                frame_len = 1024
                num_frames = (len(mono) - frame_len) // hop
                if num_frames > 10:
                    mono_c = np.ascontiguousarray(mono, dtype=np.float32)
                    frames = np.lib.stride_tricks.as_strided(
                        mono_c,
                        shape=(num_frames, frame_len),
                        strides=(mono_c.strides[0] * hop, mono_c.strides[0]),
                    )
                    energies = np.sqrt(np.mean(frames ** 2, axis=1))
                    diffs = np.maximum(0.0, energies[1:] - energies[:-1])
                    rhythm_flux = float(np.std(diffs) / (np.mean(energies) + 1e-6))
                else:
                    rhythm_flux = 0.35

                # Rango de tempo bailable humano (reggaeton, funk, hip hop, house, techno, dnb)
                b = float(bpm) if bpm and float(bpm) > 0 else 126.0
                if 82.0 <= b <= 145.0:
                    tempo_factor = 1.0
                elif 65.0 <= b < 82.0 or 145.0 < b <= 165.0:
                    tempo_factor = 0.90
                else:
                    tempo_factor = 0.78

                norm_flux = np.clip(rhythm_flux * 2.5, 0.25, 1.0)
                calc_dance = int(np.clip(round((norm_flux * 0.65 + norm_rms * 0.35) * tempo_factor * 100), 35, 96))
                return calc_energy, calc_dance
        except Exception:
            pass
        return 70, 75

    @staticmethod
    def normalizar_genero_y_subgenero_canonico(
        raw_genre: str = "",
        raw_subgenre: str = "",
        bpm: float = 126.0,
        filepath: str = "",
        title: str = "",
        artist: str = "",
        intensity: float = None,
        allow_online: bool = True,
    ) -> tuple:
        """
        Resuelve y normaliza (Género, Subgénero) bajo MusicTaxonomy canónica:
        1. Consulta primero reglas locales deterministas (artistas icónicos + tags/estilos) sin latencia de red.
        2. Si sigue 'Desconocido' y allow_online=True, consulta DiscogsService como fallback.
        """
        from domain.music_taxonomy import MusicTaxonomy

        g_in = str(raw_genre or "").strip()
        s_in = str(raw_subgenre or "").strip()
        g_in_low = g_in.lower()
        is_atomic_canonical = (
            g_in_low in MusicTaxonomy.STYLE_MAPPING
            or any(ne.lower() == g_in_low for ne in MusicTaxonomy.NON_ELECTRONIC_GENRES)
            or any(ef.lower() == g_in_low for ef in MusicTaxonomy.ELECTRONIC_TAXONOMY)
        )
        if " / " in g_in and not is_atomic_canonical:
            parts = [p.strip() for p in g_in.split(" / ") if p.strip()]
            if parts:
                g_in = parts[0]
                if len(parts) > 1 and (not s_in or s_in.lower() in ("desconocido", "general", "unknown")):
                    s_in = parts[1]

        styles_extra = [s_in] if s_in else None
        g, sub = MusicTaxonomy.normalizar_genero_y_subgenero(
            raw_genre=g_in or None,
            raw_subgenre=s_in or None,
            raw_styles=styles_extra,
            artist=artist,
            title=title,
            bpm=bpm,
        )
        if g != "Desconocido" and (sub != "Desconocido" or g in MusicTaxonomy.NON_ELECTRONIC_GENRES):
            return g, sub

        if allow_online:
            try:
                from services.discogs_service import DiscogsService
                dg, dsub = DiscogsService.resolver_genero_disco(
                    artist=artist,
                    title=title,
                    raw_genre=g_in or None,
                    raw_subgenre=s_in or None,
                    bpm=bpm,
                )
                if dg != "Desconocido":
                    if dsub == "Desconocido" and sub != "Desconocido":
                        dsub = sub
                    return dg, dsub
            except Exception:
                pass
        return g, sub

    @staticmethod
    def normalizar_genero_canonico(raw_genre: str = "", bpm: float = 126.0, filepath: str = "", title: str = "", artist: str = "", intensity: float = None) -> str:
        """Normaliza cualquier tag, metadato o consulta a un ÚNICO género canónico de la taxonomía universal."""
        g, _ = AudioProcessorService.normalizar_genero_y_subgenero_canonico(
            raw_genre=raw_genre,
            bpm=bpm,
            filepath=filepath,
            title=title,
            artist=artist,
            intensity=intensity,
            allow_online=True,
        )
        return g

    @staticmethod
    def _cargar_audio_head_resiliente(ruta: str, max_sec: float = 12.0) -> tuple:
        """Carga los primeros segundos de audio de forma resiliente con fallback multi-tier.
        Soporta FLAC, WAV, AIFF, MP3 (incluso con cabeceras ID3 gigantes > 64KB), M4A, AAC, OGG."""
        if not ruta or not os.path.exists(ruta) or os.path.getsize(ruta) < 1024:
            return None, 44100
        
        # 1. Intentar soundfile (ultrarrápido C-level)
        try:
            import soundfile as sf
            import numpy as np
            data, sr = sf.read(ruta, frames=int(max_sec * 44100), dtype="float32")
            if data is not None and len(data) > 0:
                mono = np.mean(data, axis=1) if data.ndim > 1 else data
                return mono, sr
        except Exception:
            pass

        # 2. Fallback ultrarrápido vía ffmpeg pipe en memoria (sin audioread ni warnings de contenedor)
        try:
            import subprocess, shutil, numpy as np
            ffmpeg_bin = shutil.which("ffmpeg") or ("/usr/local/bin/ffmpeg" if os.path.exists("/usr/local/bin/ffmpeg") else "ffmpeg")
            cmd = [
                ffmpeg_bin, "-nostats", "-loglevel", "error",
                "-t", str(max_sec), "-i", ruta,
                "-f", "f32le", "-ac", "1", "-ar", "44100", "pipe:1"
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=10**6)
            raw_pcm, _ = proc.communicate(timeout=3)
            if raw_pcm and len(raw_pcm) >= 4096:
                mono = np.frombuffer(raw_pcm, dtype=np.float32)
                return mono, 44100
        except Exception:
            pass

        # 3. Fallback a pydub / librosa como última alternativa silenciosa
        try:
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                import librosa
                mono, sr = librosa.load(ruta, sr=44100, mono=True, duration=max_sec)
                if mono is not None and len(mono) > 0:
                    return mono, sr
        except Exception:
            pass

        # 3. Fallback a pydub / ffmpeg
        try:
            from pydub import AudioSegment
            import numpy as np
            seg = AudioSegment.from_file(ruta)[:int(max_sec * 1000)]
            if len(seg) > 0:
                samples = np.array(seg.get_array_of_samples(), dtype=np.float32)
                if seg.channels > 1:
                    samples = samples.reshape((-1, seg.channels)).mean(axis=1)
                max_val = float(1 << (seg.sample_width * 8 - 1))
                mono = samples / max_val
                return mono, seg.frame_rate
        except Exception:
            pass

        return None, 44100

    @staticmethod
    def _extraer_envolventes_bpm_grid(mono, sr: int):
        """Extrae envolventes de ataque de bombo (55-260 Hz punch), banda ancha y nivel sub (40-120 Hz).
        Usa actual_fs = sr / hop exacto (sin asumir 2000 Hz) y filtrado cero-fase sosfiltfilt."""
        import numpy as np
        from scipy.signal import butter, sosfiltfilt

        hop = max(1, int(round(float(sr) / 2000.0)))
        actual_fs = float(sr) / float(hop)
        n_hops = len(mono) // hop
        if n_hops < 24:
            return None, None, None, actual_fs

        usable = n_hops * hop
        mono_u = mono[:usable]
        # Broadband se calcula a resolución nativa completa antes de decimar subbandas graves (<260 Hz)
        env_bb = np.sqrt(np.mean(mono_u.reshape((n_hops, hop)) ** 2, axis=1))

        # Decimar por un divisor exacto de `hop` manteniendo sr_sub >= 3500 Hz (>13x la frecuencia máxima 260 Hz)
        # para acelerar ~10x sosfiltfilt sin introducir aliasing ni desalinear frames por hop.
        dec = 1
        for k_div in range(hop, 1, -1):
            if hop % k_div == 0 and (float(sr) / float(k_div)) >= 3500.0:
                dec = k_div
                break
        if dec > 1:
            sr_filt = float(sr) / float(dec)
            k_per_hop = hop // dec
            mono_filt = np.mean(mono_u.reshape((n_hops * k_per_hop, dec)), axis=1)
        else:
            sr_filt = float(sr)
            k_per_hop = hop
            mono_filt = mono_u

        hi_punch = min(260.0, sr_filt * 0.45)
        lo_punch = min(55.0, hi_punch * 0.5)
        hi_sub = min(120.0, sr_filt * 0.45)
        lo_sub = min(40.0, hi_sub * 0.5)
        try:
            sos_p = butter(3, [lo_punch, hi_punch], btype='bandpass', fs=sr_filt, output='sos')
            punch = sosfiltfilt(sos_p, mono_filt)
        except Exception:
            punch = mono_filt
        try:
            sos_s = butter(2, [lo_sub, hi_sub], btype='bandpass', fs=sr_filt, output='sos')
            sub = sosfiltfilt(sos_s, mono_filt)
        except Exception:
            sub = punch

        env_punch = np.sqrt(np.mean(punch.reshape((n_hops, k_per_hop)) ** 2, axis=1))
        env_sub = np.sqrt(np.mean(sub.reshape((n_hops, k_per_hop)) ** 2, axis=1))

        on_punch = np.maximum(0.0, np.diff(env_punch, prepend=env_punch[0]))
        on_bb = np.maximum(0.0, np.diff(env_bb, prepend=env_bb[0]))

        # Núcleo impar simétrico (~3ms) -> retardo de grupo cero exacto sin ensanchar el transiente
        k_win = max(3, int(round(0.003 * actual_fs)) | 1)
        kernel = np.ones(k_win, dtype=np.float64) / float(k_win)
        on_punch_s = np.convolve(on_punch, kernel, mode='same')
        on_bb_s = np.convolve(on_bb, kernel, mode='same')
        return on_punch_s, on_bb_s, env_sub, actual_fs

    @staticmethod
    def _calcular_silence_trim_cabecera_y_cola(ruta: str, sr: int, total_frames: int, mono_head, sr_head: int, incluir_cola: bool = False, audio_ctx: dict = None):
        """Calcula trim_start_ms (cruce por cero -48 dBFS) y opcionalmente trim_end_ms."""
        import numpy as np
        import soundfile as sf

        dur_total_ms = round((float(total_frames) / float(sr)) * 1000.0, 1) if sr > 0 else 0.0
        trim_start_ms = 0.0

        hop_silence = max(1, int(sr_head * 0.002))
        num_blocks = len(mono_head) // hop_silence
        if num_blocks > 0:
            sliced = mono_head[:num_blocks * hop_silence].reshape((num_blocks, hop_silence))
            block_rms = np.sqrt(np.mean(sliced ** 2, axis=1))

            audible_blocks = np.where(block_rms > 0.00398)[0]
            if len(audible_blocks) == 0:
                audible_blocks = np.where(block_rms > 0.00150)[0]
            if len(audible_blocks) == 0:
                audible_blocks = np.where(block_rms > 0.00080)[0]

            if len(audible_blocks) > 0:
                first_aud_sample = int(audible_blocks[0]) * hop_silence
                back = first_aud_sample
                while back > 0 and abs(mono_head[back]) > 0.0015:
                    back -= 1
                trim_start_ms = round(float(back) / float(sr_head) * 1000.0, 1)

        trim_end_ms = dur_total_ms
        if incluir_cola and sr > 0 and total_frames > 0:
            mono_tail = None
            start_tail_frame = 0
            if isinstance(audio_ctx, dict) and audio_ctx.get("tail_mono") is not None and len(audio_ctx["tail_mono"]) > 0:
                mono_tail = audio_ctx["tail_mono"]
                start_tail_frame = int(audio_ctx.get("tail_start_frame") or max(0, total_frames - len(mono_tail)))
            else:
                tail_sec = min(8.0, (dur_total_ms / 1000.0) * 0.5)
                tail_frames = int(tail_sec * sr)
                if tail_frames > 0 and total_frames > tail_frames:
                    try:
                        start_tail_frame = total_frames - tail_frames
                        tail_data, _ = sf.read(ruta, start=start_tail_frame, stop=total_frames, dtype='float32')
                        mono_tail = np.mean(tail_data, axis=1) if tail_data.ndim > 1 else tail_data
                    except Exception:
                        mono_tail = None
                        trim_end_ms = dur_total_ms
            if mono_tail is not None and len(mono_tail) > 0:
                hop_tail = max(1, int(sr * 0.01))
                num_tail_blocks = len(mono_tail) // hop_tail
                if num_tail_blocks > 0:
                    tail_blocks = mono_tail[:num_tail_blocks * hop_tail].reshape((num_tail_blocks, hop_tail))
                    tail_rms = np.sqrt(np.mean(tail_blocks ** 2, axis=1))
                    audible_tail = np.where(tail_rms > 0.0020)[0]
                    if len(audible_tail) == 0:
                        audible_tail = np.where(tail_rms > 0.0010)[0]
                    if len(audible_tail) > 0:
                        last_block = int(audible_tail[-1])
                        abs_sample = start_tail_frame + (last_block + 1) * hop_tail
                        trim_end_ms = min(dur_total_ms, round(float(abs_sample) / float(sr) * 1000.0, 1))

        return trim_start_ms, trim_end_ms

    @staticmethod
    def detectar_tonalidad_acustica(ruta: str, existing_key: str = "", audio_ctx: dict = None) -> dict:
        """Detecta la tonalidad musical real (Camelot + notación clásica) en NumPy/SciPy puro
        mediante espectrograma HPSS, calibración fina A4, banco CQT normalizado por semitono
        (MIDI 36..91), raíz de subgraves y consenso Temperley + Krumhansl-Schmuckler.
        Sin dependencia de librosa/pkg_resources."""
        empty = {"status": "ok", "key": "", "classical_key": "", "confidence": 0.0, "margin": 0.0, "scores": {}}
        if not audio_ctx and (not ruta or not os.path.exists(ruta) or os.path.getsize(ruta) < 1024):
            return empty
        try:
            import numpy as np
            import soundfile as sf
            from scipy.ndimage import median_filter

            k_maj_prof = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88], dtype=np.float64)
            k_min_prof = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17], dtype=np.float64)
            t_maj_prof = np.array([5.0,  2.0,  3.5,  2.0,  4.5,  4.0,  2.0,  4.5,  2.0,  3.5,  1.5,  4.0], dtype=np.float64)
            t_min_prof = np.array([5.0,  2.0,  3.5,  4.5,  2.0,  4.0,  2.0,  4.5,  3.5,  2.0,  1.5,  4.0], dtype=np.float64)
            pitches = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
            camelot_lut = {
                ("C", "maj"): "8B", ("G", "maj"): "9B", ("D", "maj"): "10B", ("A", "maj"): "11B",
                ("E", "maj"): "12B", ("B", "maj"): "1B", ("F#", "maj"): "2B", ("C#", "maj"): "3B",
                ("G#", "maj"): "4B", ("D#", "maj"): "5B", ("A#", "maj"): "6B", ("F", "maj"): "7B",
                ("A", "min"): "8A", ("E", "min"): "9A", ("B", "min"): "10A", ("F#", "min"): "11A",
                ("C#", "min"): "12A", ("G#", "min"): "1A", ("D#", "min"): "2A", ("A#", "min"): "3A",
                ("F", "min"): "4A", ("C", "min"): "5A", ("G", "min"): "6A", ("D", "min"): "7A",
            }

            chunks = []
            if isinstance(audio_ctx, dict) and audio_ctx.get("sr") and audio_ctx.get("head_mono") is not None:
                sr = int(audio_ctx["sr"])
                hm = audio_ctx["head_mono"]
                wins = audio_ctx.get("windows") or ()
                dur = float(audio_ctx.get("dur_total") or 0.0)
                if dur <= 22.0:
                    chunks.append((hm, sr))
                elif wins:
                    if len(hm) >= sr * 4:
                        st_h = min(max(0, len(hm) - sr * 12), int(dur * 0.14 * sr)) if len(hm) > sr * 12 else 0
                        chunks.append((hm[st_h : st_h + sr * 12], sr))
                    for _, wm in wins:
                        if wm is not None and len(wm) >= sr * 4:
                            chunks.append((wm[: min(len(wm), sr * 12)], sr))
                else:
                    for frac in (0.18, 0.42, 0.68):
                        st = min(max(0, len(hm) - 1), int(len(hm) * frac))
                        fr = min(len(hm) - st, sr * 20)
                        if fr >= sr * 4:
                            chunks.append((hm[st : st + fr], sr))
            if not chunks:
                try:
                    info = sf.info(ruta)
                    sr = int(info.samplerate)
                    tf = int(info.frames)
                    dur = float(tf) / float(sr) if sr > 0 else 0.0
                    if dur <= 22.0 and tf > 0:
                        d, _ = sf.read(ruta, start=0, frames=tf, dtype="float32")
                        chunks.append((np.mean(d, axis=1) if d.ndim > 1 else d, sr))
                    elif tf > 0 and sr > 0:
                        for frac in (0.18, 0.42, 0.68):
                            st = min(tf - 1, int(tf * frac))
                            fr = min(tf - st, int(20.0 * sr))
                            if fr >= sr * 4:
                                d, _ = sf.read(ruta, start=st, frames=fr, dtype="float32")
                                chunks.append((np.mean(d, axis=1) if d.ndim > 1 else d, sr))
                except Exception:
                    mono_fb, sr_fb = AudioProcessorService._cargar_audio_head_resiliente(ruta, max_sec=45.0)
                    if mono_fb is not None and len(mono_fb) > 0:
                        chunks.append((mono_fb, sr_fb))

            if not chunks:
                return empty

            sr0 = chunks[0][1]
            dec = 4 if sr0 >= 40000 else (2 if sr0 >= 20000 else 1)
            sr_eff = float(sr0) / float(dec)
            n_fft = 8192 if len(chunks[0][0]) // dec >= 8192 else 4096
            hop = max(512, n_fft // 2)
            freqs = np.fft.rfftfreq(n_fft, 1.0 / sr_eff)
            fmask = (freqs >= 55.0) & (freqs <= 1850.0)
            f_v = freqs[fmask]
            if len(f_v) < 12:
                return empty
            semi_base = 69.0 + 12.0 * np.log2(f_v / 440.0)

            specs = []
            win = np.hanning(n_fft).astype(np.float32)
            win_idx_base = np.arange(n_fft)[None, :]
            for mono_c, sr_c in chunks:
                y = mono_c
                c_dec = dec if sr_c == sr0 else (4 if sr_c >= 40000 else (2 if sr_c >= 20000 else 1))
                if c_dec > 1:
                    y = y[:(len(y) // c_dec) * c_dec].reshape(-1, c_dec).mean(axis=1)
                if len(y) < n_fft:
                    if len(y) < n_fft // 2:
                        continue
                    y = np.pad(y, (0, n_fft - len(y)))
                n_fr = 1 + (len(y) - n_fft) // hop
                if n_fr < 1:
                    continue
                idx = win_idx_base + (np.arange(n_fr) * hop)[:, None]
                power = (np.abs(np.fft.rfft(y[idx] * win, n=n_fft, axis=1))[:, fmask]) ** 2
                if float(np.max(power)) <= 1e-12:
                    continue
                if n_fr >= 5:
                    h_part = median_filter(power, size=(5, 1))
                    p_part = median_filter(power, size=(1, 5))
                    power = power * (h_part / (h_part + 0.6 * p_part + 1e-12))
                specs.append(power)

            if not specs:
                return empty

            p_mat = np.concatenate(specs, axis=0)
            mean_pow = np.mean(p_mat, axis=0)
            if float(np.sum(mean_pow)) <= 1e-12:
                return empty

            rem = ((semi_base + 0.5) % 1.0) - 0.5
            bins = np.linspace(-0.5, 0.5, 25)
            h_idx = np.clip(np.digitize(rem, bins) - 1, 0, 23)
            h_val = np.bincount(h_idx, weights=mean_pow, minlength=24)
            tune = float(bins[int(np.argmax(h_val))] + (bins[1] - bins[0]) * 0.5)
            semi_corr = semi_base - tune

            midi_notes = np.arange(36, 92, dtype=np.float64)
            dist_m = np.abs(semi_corr[:, None] - midi_notes[None, :])
            sel_m = dist_m <= 0.48
            weights_m = np.where(sel_m, np.exp(-0.5 * (dist_m / 0.18) ** 2), 0.0)
            weights_m = weights_m / np.maximum(1e-12, np.sum(weights_m, axis=0, keepdims=True))
            note_energies = p_mat @ weights_m

            note_mag = np.sqrt(np.maximum(0.0, note_energies))
            chroma_proj = np.zeros((len(midi_notes), 12), dtype=np.float64)
            for k in range(12):
                cols = (midi_notes % 12) == k
                n_cols = int(np.sum(cols))
                if n_cols > 0:
                    chroma_proj[cols, k] = 1.0 / float(n_cols)
            chroma_f = note_mag @ chroma_proj

            fe = np.sum(chroma_f, axis=1)
            if float(np.max(fe)) <= 1e-12:
                return empty
            act = chroma_f[fe >= np.percentile(fe, 20)]
            if len(act) == 0:
                act = chroma_f
            norms = np.linalg.norm(act, axis=1, keepdims=True)
            act = act[norms[:, 0] > 1e-9]
            if len(act) == 0:
                return empty
            act = act / np.linalg.norm(act, axis=1, keepdims=True)
            cv = np.mean(act, axis=0)
            if float(np.std(cv)) < 1e-9:
                return empty

            b_cols = midi_notes <= 55
            b_mean = np.mean(note_mag[:, b_cols], axis=0)
            b_notes = midi_notes[b_cols]
            bass = np.zeros(12, dtype=np.float64)
            for k in range(12):
                m = (b_notes % 12) == k
                if np.any(m):
                    bass[k] = float(np.mean(b_mean[m]))
            b_sum = float(np.sum(bass))
            if b_sum > 1e-9:
                bass = bass / b_sum

            cv_z = cv - float(np.mean(cv))
            cv_norm = float(np.linalg.norm(cv_z))
            if cv_norm > 1e-12:
                cv_z = cv_z / cv_norm
            else:
                cv_z = np.zeros(12, dtype=np.float64)

            def _roll_norm_mat(prof):
                mat = np.array([np.roll(prof, i) for i in range(12)], dtype=np.float64)
                mat -= np.mean(mat, axis=1, keepdims=True)
                norms_r = np.maximum(1e-12, np.linalg.norm(mat, axis=1, keepdims=True))
                return mat / norms_r

            r_tmaj = _roll_norm_mat(t_maj_prof) @ cv_z
            r_tmin = _roll_norm_mat(t_min_prof) @ cv_z
            r_kmaj = _roll_norm_mat(k_maj_prof) @ cv_z
            r_kmin = _roll_norm_mat(k_min_prof) @ cv_z

            scores_map = {}
            cands = []
            for i in range(12):
                for mode, rt_v, rk_v in (("maj", float(r_tmaj[i]), float(r_kmaj[i])), ("min", float(r_tmin[i]), float(r_kmin[i]))):
                    if math.isnan(rt_v):
                        rt_v = 0.0
                    if math.isnan(rk_v):
                        rk_v = 0.0
                    sc = 0.5 * rt_v + 0.5 * rk_v + 0.10 * float(bass[i])
                    cam = camelot_lut[(pitches[i], mode)]
                    scores_map[cam] = round(sc, 3)
                    cands.append((sc, cam, f"{pitches[i]} {'Major' if mode == 'maj' else 'minor'}"))

            cands.sort(key=lambda x: x[0], reverse=True)
            best_sc, best_cam, best_cls = cands[0]
            second_sc = cands[1][0] if len(cands) > 1 else 0.0
            tag_norm = AudioProcessorService.normalizar_key(existing_key) if existing_key else ""
            tag_sc = scores_map.get(tag_norm, -1.0) if tag_norm else -1.0
            return {
                "status": "ok",
                "key": best_cam,
                "classical_key": best_cls,
                "confidence": round(float(best_sc), 3),
                "margin": round(float(best_sc - second_sc), 3),
                "tag_confidence": tag_sc,
                "scores": scores_map,
            }
        except Exception as exc:
            return {"status": "error", "msg": str(exc), "key": "", "classical_key": "", "confidence": 0.0, "margin": 0.0, "scores": {}}

    @staticmethod
    def _evaluar_metrica_sub_bpm(t_vec, w_punch, w_sub_on, cand_bpm: float) -> dict:
        """Evalúa simetría subgrave (<120 Hz) de un BPM candidato para distinguir tempo real
        vs errores métricos 4/3 (dembow síncopa), 3/2 y 2x doble-tempo."""
        import numpy as np
        if cand_bpm < 60.0 or cand_bpm > 205.0 or len(t_vec) < 32:
            return {"bpm": cand_bpm, "third_sub": 1.0, "alt_sub": 0.0, "sub_c": 0.0, "punch_c": 0.0}

        if len(t_vec) >= 12000 and (float(t_vec[min(100, len(t_vec) - 1)]) - float(t_vec[0])) < 0.12:
            s_dec = 4
            n_sd = len(t_vec) // s_dec
            t_v = t_vec[: n_sd * s_dec : s_dec]
            w_p_v = np.max(w_punch[: n_sd * s_dec].reshape((n_sd, s_dec)), axis=1)
            w_s_v = np.max(w_sub_on[: n_sd * s_dec].reshape((n_sd, s_dec)), axis=1)
        else:
            t_v = t_vec
            w_p_v = w_punch
            w_s_v = w_sub_on

        nb96 = 96
        k5 = np.array([0.15, 0.22, 0.26, 0.22, 0.15], dtype=np.float64)
        ph96 = (t_v * ((float(cand_bpm) / 60.0) * float(nb96))).astype(np.int32) % nb96
        cnt96_raw = np.bincount(ph96, minlength=nb96).astype(np.float64)
        cnt96 = np.maximum(1.0, cnt96_raw)
        w_s96 = np.bincount(ph96, weights=w_s_v, minlength=nb96)
        w_p96 = np.bincount(ph96, weights=w_p_v, minlength=nb96)
        p96_s = w_s96 / cnt96
        p96_p = w_p96 / cnt96

        # Derivar p24 directamente por agrupación 4:1 sin otro bincount sobre toda la señal
        cnt24 = np.maximum(1.0, cnt96_raw.reshape(24, 4).sum(axis=1))
        p24_s = w_s96.reshape(24, 4).sum(axis=1) / cnt24
        pk_s = int(np.argmax(p24_s))
        ps_a = np.roll(p24_s, -pk_s)
        e0 = max(float(ps_a[0]), float(ps_a[1]), float(ps_a[23]))
        e_third = max(float(np.max(ps_a[7:10])), float(np.max(ps_a[15:18])))
        third_sub = e_third / max(1e-9, e0)

        ph2 = (t_v * (((float(cand_bpm) * 0.5) / 60.0) * 24.0)).astype(np.int32) % 24
        cnt2 = np.maximum(1.0, np.bincount(ph2, minlength=24).astype(np.float64))
        p2_s = np.bincount(ph2, weights=w_s_v, minlength=24) / cnt2
        pk2 = int(np.argmax(p2_s))
        p2_a = np.roll(p2_s, -pk2)
        alt_sub = float(np.max(p2_a[11:14])) / max(1e-9, max(float(p2_a[0]), float(p2_a[1]), float(p2_a[23])))

        s_s = np.convolve(np.concatenate([p96_s[-2:], p96_s, p96_s[:2]]), k5, mode="valid")
        s_p = np.convolve(np.concatenate([p96_p[-2:], p96_p, p96_p[:2]]), k5, mode="valid")
        med_s = max(1e-9, float(np.median(s_s)))
        med_p = max(1e-9, float(np.median(s_p)))
        sub_c = (float(np.max(s_s)) - med_s) / med_s if float(np.max(s_s)) > 1e-9 else 0.0
        punch_c = (float(np.max(s_p)) - med_p) / med_p if float(np.max(s_p)) > 1e-9 else 0.0
        return {"bpm": float(cand_bpm), "third_sub": third_sub, "alt_sub": alt_sub, "sub_c": sub_c, "punch_c": punch_c}

    @staticmethod
    def _desambiguar_subarmonico_bpm(t_vec, w_punch, w_sub_on, cand_bpm: float, allow_refine: bool = True) -> tuple:
        """Detecta y corrige errores 4/3 (0.75x), 3/2 (0.667x) por síncopa dembow
        y errores 2x doble-tempo (0.5x) respetando 4/4 real (Techno/House/Schranz)."""
        import numpy as np
        d_cur = AudioProcessorService._evaluar_metrica_sub_bpm(t_vec, w_punch, w_sub_on, cand_bpm)
        if cand_bpm < 106.0:
            return cand_bpm, "", d_cur

        k5 = np.array([0.15, 0.22, 0.26, 0.22, 0.15], dtype=np.float64)
        dec_sub = 8 if len(w_sub_on) >= 16000 else 4
        n_dec = len(w_sub_on) // dec_sub
        if n_dec >= 64:
            t_fast = t_vec[: n_dec * dec_sub : dec_sub]
            w_fast = np.max(w_sub_on[: n_dec * dec_sub].reshape((n_dec, dec_sub)), axis=1)
        else:
            t_fast = t_vec
            w_fast = w_sub_on

        def _sub_c_fast(cb_val: float) -> float:
            ph = (t_fast * ((float(cb_val) / 60.0) * 96.0)).astype(np.int32) % 96
            p96 = np.bincount(ph, weights=w_fast, minlength=96).astype(np.float64)
            s_s = np.convolve(np.concatenate([p96[-2:], p96, p96[:2]]), k5, mode="valid")
            med_s = max(1e-9, float(np.median(s_s)))
            mx = float(np.max(s_s))
            return (mx - med_s) / med_s if mx > 1e-9 else 0.0

        def _refine_sub_center(center_b: float, span: float = 1.2) -> dict:
            if not allow_refine:
                best_b = center_b
                best_sc = _sub_c_fast(center_b)
                for off in (-0.4, 0.4, -0.8, 0.8):
                    cb = center_b + off
                    if 68.0 <= cb <= 200.0:
                        sc = _sub_c_fast(cb)
                        if sc > best_sc:
                            best_sc = sc
                            best_b = cb
                return AudioProcessorService._evaluar_metrica_sub_bpm(t_vec, w_punch, w_sub_on, best_b)
            best_b = center_b
            best_sc = _sub_c_fast(center_b)
            for cb in np.arange(center_b - span, center_b + span + 0.02, 0.12):
                if 68.0 <= cb <= 200.0:
                    sc = _sub_c_fast(float(cb))
                    if sc > best_sc:
                        best_sc = sc
                        best_b = float(cb)
            b0 = best_b
            for cb in np.arange(b0 - 0.12, b0 + 0.13, 0.03):
                if 68.0 <= cb <= 200.0:
                    sc = _sub_c_fast(float(cb))
                    if sc > best_sc:
                        best_sc = sc
                        best_b = float(cb)
            return AudioProcessorService._evaluar_metrica_sub_bpm(t_vec, w_punch, w_sub_on, best_b)

        if d_cur["third_sub"] >= 0.72:
            for factor, label_f, min_ratio in ((0.75, "4/3", 1.15), (2.0 / 3.0, "3/2", 1.10)):
                c0 = float(cand_bpm) * factor
                if c0 < 72.0:
                    continue
                d_sub = _refine_sub_center(c0, span=1.2)
                third_ok = (
                    d_sub["third_sub"] <= 0.65
                    or (d_sub["third_sub"] <= 0.70 and d_sub["sub_c"] >= 1.50 * max(1e-6, d_cur["sub_c"]))
                )
                if third_ok and d_sub["sub_c"] >= min_ratio * max(1e-6, d_cur["sub_c"]):
                    return d_sub["bpm"], label_f, d_sub

        if cand_bpm >= 150.0 and d_cur["alt_sub"] <= 0.62:
            c0 = float(cand_bpm) * 0.5
            if c0 >= 70.0:
                d_half = _refine_sub_center(c0, span=0.8)
                if d_half["sub_c"] >= 0.85 * max(1e-6, d_cur["sub_c"]):
                    return d_half["bpm"], "2x", d_half

        return cand_bpm, "", d_cur

    @staticmethod
    def _resolver_bpm_y_downbeat_acustico(ruta: str, bpm_hint: float = 0.0, incluir_cola: bool = False, audio_ctx: dict = None) -> tuple:
        """Resuelve en una única pasada decodificada:
        (bpm_exacto, trim_start_ms, first_downbeat_ms, trim_end_ms).
        Combina autocorrelación FFT normalizada (70-185 BPM) con barrido dual de fase plegada
        (Phase-Fold Peak Sharpness) sobre inicio/medio y tramo final para eliminar la deriva de grid
        y anclar el Beatgrid 1.0.0 exactamente en el borde frontal del ataque del bombo."""
        fallback_bpm = round(float(bpm_hint), 2) if bpm_hint and float(bpm_hint) > 20.0 else 128.0
        if not audio_ctx and (not ruta or not os.path.exists(ruta) or os.path.getsize(ruta) < 1024):
            return (fallback_bpm, 0.0, 0.0, 0.0)

        try:
            import soundfile as sf
            import numpy as np

            if isinstance(audio_ctx, dict) and audio_ctx.get("sr") and audio_ctx.get("head_mono") is not None:
                sr = int(audio_ctx["sr"])
                total_frames = int(audio_ctx.get("total_frames") or len(audio_ctx["head_mono"]))
                dur_total = float(audio_ctx.get("dur_total") or (float(total_frames) / float(sr) if sr > 0 else 0.0))
                dur_total_ms = round(dur_total * 1000.0, 1)
                mono_head = audio_ctx["head_mono"]
                extra_windows = list(audio_ctx.get("windows") or [])
            else:
                try:
                    info = sf.info(ruta)
                    sr = int(info.samplerate)
                    total_frames = int(info.frames)
                    dur_total = float(total_frames) / float(sr) if sr > 0 else 0.0
                    dur_total_ms = round(dur_total * 1000.0, 1)

                    head_sec = min(58.0, dur_total)
                    head_frames = min(total_frames, max(1, int(round(head_sec * sr))))
                    d_head, _ = sf.read(ruta, start=0, frames=head_frames, dtype='float32')
                    mono_head = np.mean(d_head, axis=1) if d_head.ndim > 1 else d_head

                    extra_windows = []
                    if dur_total > 110.0:
                        for w_frac, w_sec in ((0.30, 32.0), (0.66, 35.0)):
                            off_w = round(dur_total * w_frac, 3)
                            st_w = min(total_frames - 1, int(round(off_w * sr)))
                            fr_w = min(total_frames - st_w, int(round(min(w_sec, max(8.0, dur_total - off_w - 1.5)) * sr)))
                            if fr_w > sr * 8:
                                dw, _ = sf.read(ruta, start=st_w, frames=fr_w, dtype='float32')
                                mw = np.mean(dw, axis=1) if dw.ndim > 1 else dw
                                extra_windows.append((off_w, mw))
                    elif dur_total > 50.0:
                        off_w = round(dur_total * 0.55, 3)
                        st_w = min(total_frames - 1, int(round(off_w * sr)))
                        fr_w = min(total_frames - st_w, int(round(25.0 * sr)))
                        if fr_w > sr * 8:
                            dw, _ = sf.read(ruta, start=st_w, frames=fr_w, dtype='float32')
                            mw = np.mean(dw, axis=1) if dw.ndim > 1 else dw
                            extra_windows.append((off_w, mw))
                except Exception:
                    mono_head, sr = AudioProcessorService._cargar_audio_head_resiliente(ruta, max_sec=58.0)
                    if mono_head is None or len(mono_head) == 0:
                        return (fallback_bpm, 0.0, 0.0, 0.0)
                    total_frames = len(mono_head)
                    dur_total = float(total_frames) / float(sr)
                    dur_total_ms = round(dur_total * 1000.0, 1)
                    extra_windows = []

            if mono_head is None or len(mono_head) < max(64, int(sr * 0.25)):
                return (fallback_bpm, 0.0, 0.0, dur_total_ms)

            trim_start_ms, trim_end_ms = AudioProcessorService._calcular_silence_trim_cabecera_y_cola(
                ruta, sr, total_frames, mono_head, sr, incluir_cola=incluir_cola, audio_ctx=audio_ctx
            )

            on_early_punch, on_early_bb, env_early_sub, actual_fs = AudioProcessorService._extraer_envolventes_bpm_grid(mono_head, sr)
            if on_early_punch is None or (float(np.max(on_early_punch)) < 1e-6 and float(np.max(on_early_bb)) < 1e-6):
                return (fallback_bpm, trim_start_ms, trim_start_ms, trim_end_ms)

            # Clips muy cortos (< 4s, p. ej. test sintético con un solo kick tras silencio)
            if dur_total < 4.0:
                max_val = float(np.max(on_early_bb))
                if max_val > 1e-5:
                    hi_idx = np.where(on_early_bb > 0.25 * max_val)[0]
                    k_ms = round(float(hi_idx[0]) / actual_fs * 1000.0, 1) if len(hi_idx) > 0 else trim_start_ms
                else:
                    k_ms = trim_start_ms
                downbeat_ms = max(trim_start_ms, k_ms)
                return (fallback_bpm, trim_start_ms, downbeat_ms, trim_end_ms)

            on_early_sub = np.maximum(0.0, np.diff(env_early_sub, prepend=env_early_sub[0]))
            windows_data = [
                (
                    0.0,
                    on_early_punch,
                    on_early_bb,
                    env_early_sub,
                    on_early_sub,
                    float(np.percentile(on_early_punch, 95)),
                )
            ]
            for off_w, mw in extra_windows:
                pw, bw, sw, _ = AudioProcessorService._extraer_envolventes_bpm_grid(mw, sr)
                if pw is not None and len(pw) > 100:
                    osw = np.maximum(0.0, np.diff(sw, prepend=sw[0]))
                    windows_data.append((off_w, pw, bw, sw, osw, float(np.percentile(pw, 95))))

            if isinstance(audio_ctx, dict):
                audio_ctx["_bpm_envelopes"] = {
                    "fs": actual_fs,
                    "windows": windows_data,
                }

            # Autocorrelación FFT por ventana (punch + sub-kick) para no quedar atrapado en intros o síncopas 4/3
            lag_min = max(4, int(actual_fs * 60.0 / 185.0))
            seed_bpms = []
            best_comb_quality = -1.0
            best_comb_data = None
            coarse_bpm = fallback_bpm

            for w_idx_pos, (w_off, pw, bw, sw, osw, wp95) in enumerate(windows_data):
                skip_s = int(min(10.0, dur_total * 0.12) * actual_fs) if (w_idx_pos == 0 and dur_total > 40.0) else 0
                g_sig = pw[skip_s:] if len(pw) - skip_s > int(actual_fs * 12.0) else pw
                if float(np.percentile(g_sig, 99.5)) < 1e-5:
                    continue

                ac_dec = 8 if len(g_sig) >= 2400 else 1
                if ac_dec > 1:
                    n_ac = len(g_sig) // ac_dec
                    g_ac = np.max(g_sig[: n_ac * ac_dec].reshape((n_ac, ac_dec)), axis=1)
                    fs_ac = actual_fs / float(ac_dec)
                else:
                    g_ac = g_sig
                    fs_ac = actual_fs
                lag_min_ac = max(4, int(fs_ac * 60.0 / 185.0))

                xg = g_ac - float(np.mean(g_ac))
                n_fft = 1 << (2 * len(xg) - 1).bit_length()
                fx = np.fft.rfft(xg, n=n_fft)
                ac = np.fft.irfft(fx * np.conj(fx), n=n_fft)[:len(xg)]
                ac = ac / np.maximum(1.0, np.arange(len(xg), 0, -1, dtype=np.float64))
                if ac[0] > 0.0:
                    ac = ac / ac[0]
                w_lag_max = min(len(ac) // 8 - 2, int(fs_ac * 60.0 / 70.0))
                if w_lag_max <= lag_min_ac + 2:
                    continue
                lags = np.arange(lag_min_ac, w_lag_max + 1)
                comb = ac[lags] + 0.85 * ac[2 * lags] + 0.65 * ac[4 * lags] + 0.45 * ac[8 * lags]
                pk_i = int(np.argmax(comb))
                pk = int(lags[pk_i])
                comb_peak = float(comb[pk_i])
                qual = comb_peak * max(1e-6, wp95)

                lag_half = int(round(pk / 2.0))
                lag_3_4 = int(round(pk * 0.75))
                if lag_half >= lag_min_ac and ac[lag_half] >= 0.50 * ac[pk] and (60.0 * fs_ac / float(lag_half)) <= 185.0:
                    pk = lag_half
                elif lag_3_4 >= lag_min_ac and ac[pk] < 0.25 and ac[lag_3_4] >= 1.5 * max(0.01, ac[pk]):
                    pk = lag_3_4

                best_c = (60.0 * fs_ac) / float(pk)
                for mult in (4, 8, 16):
                    approx = mult * pk
                    if approx + 6 < len(ac):
                        w_lo = max(1, int(approx - fs_ac * 0.03))
                        w_hi = min(len(ac) - 2, int(approx + fs_ac * 0.03))
                        if w_hi > w_lo:
                            loc = w_lo + int(np.argmax(ac[w_lo:w_hi]))
                            y0, y1, y2 = ac[loc - 1], ac[loc], ac[loc + 1]
                            den = 2.0 * (2.0 * y1 - y0 - y2)
                            delta = (y0 - y2) / den if den != 0.0 else 0.0
                            best_c = (60.0 * fs_ac * float(mult)) / float(loc + delta)

                seed_bpms.append((qual, float(best_c)))
                if qual > best_comb_quality:
                    best_comb_quality = qual
                    coarse_bpm = float(best_c)
                    best_comb_data = (lag_min_ac, w_lag_max, comb, fs_ac)

                # Semilla adicional directa en envolvente subgrave (<120 Hz) para capturar el bombo dembow real
                s_sig = osw[skip_s:] if len(osw) - skip_s > int(actual_fs * 12.0) else osw
                if float(np.percentile(s_sig, 99.5)) >= 1e-5:
                    if ac_dec > 1 and len(s_sig) >= ac_dec * 64:
                        n_sac = len(s_sig) // ac_dec
                        s_ac = np.max(s_sig[: n_sac * ac_dec].reshape((n_sac, ac_dec)), axis=1)
                    else:
                        s_ac = s_sig
                    xs = s_ac - float(np.mean(s_ac))
                    n_fft_s = 1 << (2 * len(xs) - 1).bit_length()
                    fxs = np.fft.rfft(xs, n=n_fft_s)
                    acs = np.fft.irfft(fxs * np.conj(fxs), n=n_fft_s)[:len(xs)]
                    acs = acs / np.maximum(1.0, np.arange(len(xs), 0, -1, dtype=np.float64))
                    if acs[0] > 0.0:
                        acs = acs / acs[0]
                    comb_s = acs[lags] + 0.85 * acs[2 * lags] + 0.65 * acs[4 * lags]
                    pk_s = int(lags[int(np.argmax(comb_s))])
                    sub_b = (60.0 * fs_ac) / float(pk_s)
                    if 68.0 <= sub_b <= 190.0:
                        seed_bpms.append((qual * 0.9, float(sub_b)))

            # Evaluar también la relación de ritmo percibido en ventanas activas
            max_wp95 = max(wd[5] for wd in windows_data)
            active_windows = [wd for wd in windows_data if wd[5] >= 0.28 * max_wp95] or windows_data

            def _cat_windows(win_list):
                ts = np.concatenate([w_off + np.arange(len(pw), dtype=np.float64) / actual_fs for w_off, pw, _, _, _, _ in win_list])
                ps = np.concatenate([pw for _, pw, _, _, _, _ in win_list])
                bs = np.concatenate([bw for _, _, bw, _, _, _ in win_list])
                ss = np.concatenate([sw for _, _, _, sw, _, _ in win_list])
                ons = np.concatenate([osw for _, _, _, _, osw, _ in win_list])
                return ts, ps, bs, ss, ons

            t_all, w_punch_all, w_bb_all, w_sub_lvl_all, w_sub_on_all = _cat_windows(active_windows)
            w_bpm_all = w_punch_all * 0.65 + w_bb_all * 0.35

            smooth_k = np.array([0.15, 0.22, 0.26, 0.22, 0.15], dtype=np.float64)

            def _fold_profile(cand_bpm: float, bins_count: int = None, weights=None, mean_norm: bool = False, t_vec=None):
                b_sec = 60.0 / float(cand_bpm)
                # Resolución física constante (~3 ms/bin) salvo que se pida otro bins_count explícito
                nb = bins_count if bins_count is not None else max(96, int(round(b_sec * 333.0)))
                tv = t_all if t_vec is None else t_vec
                scale = (float(cand_bpm) / 60.0) * float(nb)
                ph_idx = (tv * scale).astype(np.int64) % nb
                wt = w_bpm_all if weights is None else weights
                folded = np.bincount(ph_idx, weights=wt, minlength=nb).astype(np.float64)
                if mean_norm:
                    counts = np.maximum(1.0, np.bincount(ph_idx, minlength=nb).astype(np.float64))
                    folded = folded / counts
                padded = np.concatenate([folded[-2:], folded, folded[:2]])
                smoothed = np.convolve(padded, smooth_k, mode='valid')
                return smoothed, folded, b_sec, nb

            def _make_coarse_trace(t_vec, w_vec):
                c_dec = 12
                n_c = len(w_vec) // c_dec
                if n_c < 64:
                    return t_vec, w_vec
                w_c = np.max(w_vec[:n_c * c_dec].reshape((n_c, c_dec)), axis=1)
                t_c = t_vec[:n_c * c_dec:c_dec] + (5.5 / actual_fs)
                return t_c, w_c

            t_coarse, w_coarse = _make_coarse_trace(t_all, w_bpm_all)
            _COARSE_BINS = 84

            def _make_bpm_trace(t_vec, w_vec):
                b_dec = 2 if actual_fs >= 1500.0 else 1
                if b_dec <= 1:
                    return t_vec, w_vec
                n_b = len(w_vec) // b_dec
                if n_b < 256:
                    return t_vec, w_vec
                w_b = np.max(w_vec[:n_b * b_dec].reshape((n_b, b_dec)), axis=1)
                t_b = t_vec[:n_b * b_dec:b_dec] + (0.5 / actual_fs)
                return t_b, w_b

            t_bpm, w_bpm = _make_bpm_trace(t_all, w_bpm_all)

            def _make_sweep_trace(t_vec, w_vec):
                s_dec = 2 if actual_fs >= 1500.0 else 1
                n_s = len(w_vec) // s_dec
                if n_s < 128:
                    return t_vec, w_vec
                w_s = np.max(w_vec[:n_s * s_dec].reshape((n_s, s_dec)), axis=1)
                t_s = t_vec[:n_s * s_dec:s_dec] + (0.5 / actual_fs)
                return t_s, w_s

            t_sweep, w_sweep = _make_sweep_trace(t_all, w_bpm_all)

            def _fold_score_fast(cand_bpm: float) -> float:
                if cand_bpm < 60.0 or cand_bpm > 205.0:
                    return -1.0
                scale = (float(cand_bpm) / 60.0) * float(_COARSE_BINS)
                ph_idx = (t_coarse * scale).astype(np.int32) % _COARSE_BINS
                folded = np.bincount(ph_idx, weights=w_coarse, minlength=_COARSE_BINS).astype(np.float64)
                padded = np.concatenate([folded[-2:], folded, folded[:2]])
                prof = np.convolve(padded, smooth_k, mode='valid')
                med = float(np.median(prof))
                if med <= 1e-12:
                    return float(np.max(prof))
                return float(np.max(prof) - med) / med

            def _fold_score_sweep(cand_bpm: float) -> float:
                if cand_bpm < 60.0 or cand_bpm > 205.0:
                    return -1.0
                b_sec = 60.0 / float(cand_bpm)
                nb = max(96, int(round(b_sec * 250.0)))
                scale = (float(cand_bpm) / 60.0) * float(nb)
                ph_idx = (t_sweep * scale).astype(np.int32) % nb
                folded = np.bincount(ph_idx, weights=w_sweep, minlength=nb).astype(np.float64)
                padded = np.concatenate([folded[-2:], folded, folded[:2]])
                prof = np.convolve(padded, smooth_k, mode='valid')
                med = float(np.median(prof))
                if med <= 1e-12:
                    return float(np.max(prof))
                return float(np.max(prof) - med) / med

            def _fold_score(cand_bpm: float) -> float:
                if cand_bpm < 60.0 or cand_bpm > 205.0:
                    return -1.0
                prof, _, _, _ = _fold_profile(cand_bpm, weights=w_bpm, mean_norm=True, t_vec=t_bpm)
                med = float(np.median(prof))
                if med <= 1e-12:
                    return float(np.max(prof))
                return float(np.max(prof) - med) / med

            # Pre-deduplicar semillas por clúster antes de expandir múltiplos armónicos 4/3, 3/2, 0.5x, 2x
            ordered_seeds = [s_bpm for _, s_bpm in sorted(seed_bpms, key=lambda x: x[0], reverse=True)]
            if bpm_hint and float(bpm_hint) > 40.0:
                ordered_seeds.append(float(bpm_hint))
            if not ordered_seeds:
                ordered_seeds = [coarse_bpm]

            raw_clusters = []
            for s_val in ordered_seeds:
                if not any(abs(s_val - u) < 0.25 for u in raw_clusters):
                    raw_clusters.append(s_val)
                    if len(raw_clusters) >= 4:
                        break

            unique_centers = []
            for c_raw in raw_clusters:
                cands_c = [c_raw]
                if c_raw < 96.0 and c_raw * 2.0 <= 185.0:
                    cands_c.append(c_raw * 2.0)
                if c_raw >= 106.0:
                    cands_c.append(c_raw * 0.75)
                if c_raw >= 115.0:
                    cands_c.append(c_raw * (2.0 / 3.0))
                if c_raw >= 145.0:
                    cands_c.append(c_raw * 0.5)
                for cv in cands_c:
                    if 68.0 <= cv <= 190.0 and not any(abs(cv - u) < 0.35 for u in unique_centers):
                        unique_centers.append(cv)

            best_bpm = coarse_bpm
            best_fast = _fold_score_fast(coarse_bpm)
            top_peaks = [(best_fast, coarse_bpm)]
            for center in unique_centers:
                c_best_b = center
                c_best_s = -1.0
                for cb in np.arange(center - 0.72, center + 0.74, 0.12):
                    sc = _fold_score_fast(float(cb))
                    if sc > c_best_s:
                        c_best_s = sc
                        c_best_b = float(cb)
                z_center = c_best_b
                for cb in np.arange(z_center - 0.12, z_center + 0.13, 0.03):
                    sc = _fold_score_fast(float(cb))
                    if sc > c_best_s:
                        c_best_s = sc
                        c_best_b = float(cb)
                top_peaks.append((c_best_s, c_best_b))
                if c_best_s > best_fast:
                    best_fast = c_best_s
                    best_bpm = c_best_b

            # Evaluar a resolución completa los 2 centros más fuertes de la búsqueda gruesa
            top_peaks.sort(key=lambda x: x[0], reverse=True)
            cand_fine_centers = []
            for _, pk_b in top_peaks:
                if not any(abs(pk_b - u) < 0.25 for u in cand_fine_centers):
                    cand_fine_centers.append(pk_b)
                if len(cand_fine_centers) >= 2:
                    break

            best_sw_score = -1.0
            for c_f in cand_fine_centers:
                for cb in np.arange(c_f - 0.08, c_f + 0.082, 0.01):
                    sc = _fold_score_sweep(float(cb))
                    if sc > best_sw_score:
                        best_sw_score = sc
                        best_bpm = float(cb)

            best_score = -1.0
            zoom_c = best_bpm
            for cb in np.arange(zoom_c - 0.04, zoom_c + 0.042, 0.005):
                sc = _fold_score(float(cb))
                if sc > best_score:
                    best_score = sc
                    best_bpm = float(cb)

            # Desambiguar octava residual exigiendo confirmación real en subgraves (<120 Hz) para evitar 2x en reggaetón
            if best_bpm < 96.0 and best_bpm * 2.0 <= 185.0:
                fold_oct, _, _, _ = _fold_profile(best_bpm, bins_count=64, weights=w_punch_all)
                pk_oct = int(np.argmax(fold_oct))
                half_oct = (pk_oct + 32) % 64
                pv_oct = max(float(fold_oct[(pk_oct + d) % 64]) for d in range(-3, 4))
                hv_oct = max(float(fold_oct[(half_oct + d) % 64]) for d in range(-3, 4))

                fold_sub_oct, _, _, _ = _fold_profile(best_bpm, bins_count=64, weights=w_sub_on_all)
                sub_has_signal = float(np.max(fold_sub_oct)) > 1e-4
                sub_oct_ok = True
                if sub_has_signal:
                    spv = max(float(fold_sub_oct[(pk_oct + d) % 64]) for d in range(-3, 4))
                    shv = max(float(fold_sub_oct[(half_oct + d) % 64]) for d in range(-3, 4))
                    sub_oct_ok = (spv <= 0.0) or (shv >= 0.72 * spv)

                comb_ok = True
                if best_comb_data is not None:
                    c_lo, c_hi, c_arr, c_fs = best_comb_data
                    l1 = int(round(60.0 * c_fs / best_bpm))
                    l2 = int(round(60.0 * c_fs / (best_bpm * 2.0)))
                    if c_lo <= l1 <= c_hi and c_lo <= l2 <= c_hi:
                        comb_ok = float(c_arr[l2 - c_lo]) >= 0.48 * max(1e-6, float(c_arr[l1 - c_lo]))
                if comb_ok and sub_oct_ok and pv_oct > 0.0 and hv_oct >= 0.45 * pv_oct:
                    c2 = best_bpm * 2.0
                    best_b2 = c2
                    best_s2_f = _fold_score_fast(c2)
                    for cb in np.arange(c2 - 0.72, c2 + 0.74, 0.12):
                        sc = _fold_score_fast(float(cb))
                        if sc > best_s2_f:
                            best_s2_f = sc
                            best_b2 = float(cb)
                    z2 = best_b2
                    for cb in np.arange(z2 - 0.12, z2 + 0.13, 0.03):
                        sc = _fold_score_fast(float(cb))
                        if sc > best_s2_f:
                            best_s2_f = sc
                            best_b2 = float(cb)
                    best_s2 = _fold_score(best_b2)
                    z2_fine = best_b2
                    for cb in np.arange(z2_fine - 0.06, z2_fine + 0.062, 0.008):
                        sc = _fold_score(float(cb))
                        if sc > best_s2:
                            best_s2 = sc
                            best_b2 = float(cb)
                    best_bpm = best_b2
                    best_score = best_s2

            # Auto-verificación y selección estricta de ventanas con bombo real (descarta intros beatless / breakdowns)
            beat_sec_chk = 60.0 / float(best_bpm)
            drum_windows = []
            w_dec_chk = 3 if actual_fs >= 1500.0 else 1
            for w_off, pw, bw, sw, osw, wp95 in active_windows:
                tw = w_off + np.arange(len(pw), dtype=np.float64) / actual_fs
                if w_dec_chk > 1 and len(pw) >= w_dec_chk * 64:
                    n_dw = len(pw) // w_dec_chk
                    tw_d = tw[: n_dw * w_dec_chk : w_dec_chk]
                    pw_d = np.max(pw[: n_dw * w_dec_chk].reshape((n_dw, w_dec_chk)), axis=1)
                else:
                    tw_d, pw_d = tw, pw
                nb_w = max(96, int(round(beat_sec_chk * 333.0)))
                phi_w = (tw_d * ((float(best_bpm) / 60.0) * float(nb_w))).astype(np.int64) % nb_w
                cnt_w = np.maximum(1.0, np.bincount(phi_w, minlength=nb_w).astype(np.float64))
                w_fold = np.bincount(phi_w, weights=pw_d, minlength=nb_w) / cnt_w
                w_med = float(np.median(w_fold)) + 1e-9
                w_contrast = float(np.max(w_fold)) / w_med
                drum_windows.append((w_contrast, (w_off, pw, bw, sw, osw, wp95)))

            strong_drums = [wd for c_val, wd in drum_windows if c_val >= 1.45]
            if not strong_drums:
                # Si todas son suaves, usar al menos la(s) de mayor contraste
                drum_windows.sort(key=lambda item: item[0], reverse=True)
                strong_drums = [drum_windows[0][1]]

            if len(strong_drums) != len(active_windows):
                t_all, w_punch_all, w_bb_all, w_sub_lvl_all, w_sub_on_all = _cat_windows(strong_drums)
                w_bpm_all = w_punch_all * 0.65 + w_bb_all * 0.35
                t_coarse, w_coarse = _make_coarse_trace(t_all, w_bpm_all)
                t_bpm, w_bpm = _make_bpm_trace(t_all, w_bpm_all)
                t_sweep, w_sweep = _make_sweep_trace(t_all, w_bpm_all)
                # Re-afinar BPM ±0.35 BPM en modo rápido y luego fine exacto sobre ventanas limpias
                best_f_clean = _fold_score_fast(best_bpm)
                for cb in np.arange(best_bpm - 0.36, best_bpm + 0.38, 0.06):
                    sc = _fold_score_fast(float(cb))
                    if sc > best_f_clean:
                        best_f_clean = sc
                        best_bpm = float(cb)
                z_cln = best_bpm
                for cb in np.arange(z_cln - 0.06, z_cln + 0.065, 0.015):
                    sc = _fold_score_sweep(float(cb))
                    if sc > best_f_clean:
                        best_f_clean = sc
                        best_bpm = float(cb)
                best_s_clean = _fold_score(best_bpm)
                z_cln_f = best_bpm
                for cb in np.arange(z_cln_f - 0.03, z_cln_f + 0.032, 0.005):
                    sc = _fold_score(float(cb))
                    if sc > best_s_clean:
                        best_s_clean = sc
                        best_bpm = float(cb)
                best_score = best_s_clean

            # Guard métrico 4/3, 3/2 y 2x: si los subgraves se reparten en 1/3+2/3 o alternan par/impar, corregir y re-afinar
            resolved_sub_bpm, metric_fix, _ = AudioProcessorService._desambiguar_subarmonico_bpm(
                t_all, w_punch_all, w_sub_on_all, best_bpm, allow_refine=True
            )
            if metric_fix:
                best_bpm = resolved_sub_bpm
                best_f_m = _fold_score_fast(best_bpm)
                for cb in np.arange(best_bpm - 0.60, best_bpm + 0.62, 0.06):
                    sc = _fold_score_fast(float(cb))
                    if sc > best_f_m:
                        best_f_m = sc
                        best_bpm = float(cb)
                z_m = best_bpm
                best_sw_m = _fold_score_sweep(z_m)
                for cb in np.arange(z_m - 0.08, z_m + 0.085, 0.015):
                    sc = _fold_score_sweep(float(cb))
                    if sc > best_sw_m:
                        best_sw_m = sc
                        best_bpm = float(cb)
                best_s_m = _fold_score(best_bpm)
                z_mf = best_bpm
                for cb in np.arange(z_mf - 0.04, z_mf + 0.042, 0.005):
                    sc = _fold_score(float(cb))
                    if sc > best_s_m:
                        best_s_m = sc
                        best_bpm = float(cb)
                best_score = best_s_m

            # Elegir el BPM cuantizado a 2 decimales más coherente y snapping entero estricto (±0.025 BPM)
            r0 = round(best_bpm, 2)
            r_cands = [r0, round(r0 - 0.01, 2), round(r0 + 0.01, 2)]
            final_bpm = max(r_cands, key=lambda c: _fold_score(c) if 60.0 <= c <= 205.0 else -1.0)
            best_r_score = _fold_score(final_bpm)
            nearest_int = float(round(best_bpm))
            if abs(best_bpm - nearest_int) <= 0.025 and _fold_score(nearest_int) >= 0.985 * best_r_score:
                final_bpm = nearest_int
            else:
                half_step = float(int(best_bpm)) + 0.5
                if abs(best_bpm - half_step) <= 0.020 and _fold_score(half_step) >= 0.985 * best_r_score:
                    final_bpm = half_step

            if bpm_hint and float(bpm_hint) > 40.0 and abs(float(bpm_hint) - final_bpm) <= 0.025:
                hint_clean = round(float(bpm_hint), 2)
                if _fold_score(hint_clean) >= 0.985 * best_r_score:
                    final_bpm = hint_clean

            if isinstance(audio_ctx, dict) and isinstance(audio_ctx.get("_bpm_envelopes"), dict):
                if (not metric_fix and abs(final_bpm - best_bpm) <= 0.03) or final_bpm < 106.0:
                    audio_ctx["_bpm_envelopes"].setdefault("subharmonic_cache", {})[round(final_bpm, 2)] = ""

            # FASE 2: Anclaje de Beatgrid 1.0.0 en DOS ETAPAS al frente de ataque real del bombo
            beat_sec = 60.0 / float(final_bpm)
            fine_bins = max(256, int(round(beat_sec * 1000.0)))  # ~1 ms por bin exacto
            _, p_raw, _, _ = _fold_profile(final_bpm, bins_count=fine_bins, weights=w_punch_all, mean_norm=True)
            _, b_raw, _, _ = _fold_profile(final_bpm, bins_count=fine_bins, weights=w_bb_all, mean_norm=True)
            _, s_lvl, _, _ = _fold_profile(final_bpm, bins_count=fine_bins, weights=w_sub_lvl_all, mean_norm=True)

            phi_beat_sec, _, _ = AudioProcessorService._anclar_frente_ataque_bombo(b_raw, p_raw, s_lvl, beat_sec)

            trim_start_sec = float(trim_start_ms) / 1000.0
            k_first = math.ceil(((trim_start_sec - 0.012) - phi_beat_sec) / beat_sec)
            t_first = phi_beat_sec + float(k_first) * beat_sec
            if -0.012 <= (t_first - trim_start_sec) < 0.0:
                t_first = max(0.0, trim_start_sec)
            while t_first < -1e-6:
                t_first += beat_sec
            if t_first < trim_start_sec - 0.012:
                t_first += beat_sec

            downbeat_ms = round(t_first * 1000.0, 1)
            if downbeat_ms < trim_start_ms:
                if (trim_start_ms - downbeat_ms) <= 12.0:
                    trim_start_ms = downbeat_ms
                else:
                    downbeat_ms = round((t_first + beat_sec) * 1000.0, 1)

            return (final_bpm, trim_start_ms, downbeat_ms, trim_end_ms)
        except Exception:
            return (fallback_bpm, 0.0, 0.0, 0.0)

    @staticmethod
    def _anclar_frente_ataque_bombo(b_raw, p_raw, s_lvl, beat_sec: float) -> tuple:
        """Ubica el frente de ataque real del bombo combinando compuerta sub (0..+90 ms),
        verificación de contratiempo (+0.5 beat) y retroceso continuo en banda ancha + pegada
        hasta el primer valle real de silencio previo al impacto ([-72 ms .. +12 ms]).
        Retorna (phi_beat_sec, half_beat_ratio, k_peak_ratio)."""
        import numpy as np

        fine_bins = len(b_raw)
        if fine_bins <= 0 or beat_sec <= 0.0:
            return (0.0, 1.0, 1.0)

        w90_bins = max(3, int(round(0.090 * fine_bins / beat_sec)))
        s_ext = np.concatenate([s_lvl, s_lvl[:w90_bins]])
        sub_fwd = np.convolve(s_ext, np.ones(w90_bins, dtype=np.float64) / float(w90_bins), mode='valid')[:fine_bins]
        sub_gate = np.sqrt(np.maximum(0.05, sub_fwd / max(1e-9, float(np.max(sub_fwd)))))
        p_smooth = np.convolve(np.concatenate([p_raw[-3:], p_raw, p_raw[:3]]), np.ones(7, dtype=np.float64) / 7.0, mode='valid')
        k_score_vec = p_smooth * sub_gate
        kick_phase_bin = int(np.argmax(k_score_vec))

        half_bin = (kick_phase_bin + fine_bins // 2) % fine_bins
        rad_h = max(2, int(round(0.025 * fine_bins / beat_sec)))
        on_v = max(float(k_score_vec[(kick_phase_bin + d) % fine_bins]) for d in range(-rad_h, rad_h + 1))
        half_v = max(float(k_score_vec[(half_bin + d) % fine_bins]) for d in range(-rad_h, rad_h + 1))
        half_beat_ratio = half_v / max(1e-9, on_v)
        if half_v >= 1.15 * max(1e-9, on_v):
            kick_phase_bin = half_bin
            half_beat_ratio = on_v / max(1e-9, half_v)

        # Etapa C: Retroceso conectado al complejo del bombo (detecta clics frontales como 0 ms con cuerpo a +60 ms
        # sin saltar sobre valles reales de silencio hacia percuciones previas aisladas).
        att_raw = b_raw * 0.60 + p_raw * 0.40
        k3 = np.array([0.25, 0.50, 0.25], dtype=np.float64)
        att_s = np.convolve(np.concatenate([att_raw[-1:], att_raw, att_raw[:1]]), k3, mode='valid')
        att_conn = np.convolve(np.concatenate([att_s[-2:], att_s, att_s[:2]]), np.ones(5, dtype=np.float64) / 5.0, mode='valid')

        lo_off = -max(1, int(round(0.072 * fine_bins / beat_sec)))
        hi_off = max(1, int(round(0.012 * fine_bins / beat_sec)))
        win_idx = (kick_phase_bin + np.arange(lo_off, hi_off + 1)) % fine_bins
        win_vals = att_s[win_idx]
        win_conn = att_conn[win_idx]

        base_val = float(np.percentile(att_s, 25))
        c_pos = -lo_off
        near_lo = max(0, c_pos - max(2, int(round(0.025 * fine_bins / beat_sec))))
        kick_local_pk = float(np.max(win_vals[near_lo:]))
        valley_thr = base_val + 0.14 * max(0.0, kick_local_pk - base_val)
        gap_max = max(3, int(round(0.006 * fine_bins / beat_sec)))

        complex_start = 0
        low_run = 0
        for pos in range(c_pos, -1, -1):
            if float(win_conn[pos]) <= valley_thr and float(win_vals[pos]) <= valley_thr:
                low_run += 1
                if low_run >= gap_max:
                    complex_start = pos + low_run
                    break
            else:
                low_run = 0

        sub_vals = win_vals[complex_start:]
        anchor_bin = kick_phase_bin
        local_pk_val = float(np.max(sub_vals)) if len(sub_vals) > 0 else 0.0
        if local_pk_val > base_val * 1.15 and local_pk_val > 0.0:
            thr = base_val + 0.30 * (local_pk_val - base_val)
            above = np.where(sub_vals >= thr)[0]
            if len(above) > 0:
                anchor_bin = int(win_idx[complex_start + int(above[0])])

        phi_beat_sec = (float(anchor_bin) / float(fine_bins)) * beat_sec
        return (phi_beat_sec, float(half_beat_ratio), float(on_v / max(1e-9, float(np.median(k_score_vec)))))

    @staticmethod
    def validar_beatgrid_acustico(ruta: str, bpm: float, first_downbeat_ms: float, audio_ctx: dict = None) -> dict:
        """Audita objetivamente si un (bpm, first_downbeat_ms) dado sigue clavado al ataque real
        del bombo a lo largo de múltiples ventanas de la pista o si sufre deriva / desfase / contratiempo."""
        res_base = {
            "grid_status": "corrupt",
            "is_ok": False,
            "phase_err_ms": 0.0,
            "drift_ms": 0.0,
            "contrast": 0.0,
            "offbeat_ratio": 0.0,
            "windows_checked": 0,
            "expected_downbeat_ms": float(first_downbeat_ms or 0.0),
        }
        if not audio_ctx and (not ruta or not os.path.exists(ruta) or os.path.getsize(ruta) < 1024):
            res_base["error"] = "Archivo no encontrado"
            return res_base

        try:
            bpm_f = float(bpm or 0.0)
        except Exception:
            bpm_f = 0.0
        if bpm_f <= 20.0:
            res_base["grid_status"] = "missing"
            res_base["error"] = "Sin BPM válido"
            return res_base

        try:
            import soundfile as sf
            import numpy as np

            pre_env = audio_ctx.get("_bpm_envelopes") if isinstance(audio_ctx, dict) else None
            if isinstance(audio_ctx, dict) and audio_ctx.get("sr") and audio_ctx.get("total_frames"):
                sr = int(audio_ctx["sr"])
                total_frames = int(audio_ctx["total_frames"])
                dur_total = float(audio_ctx.get("dur_total") or (float(total_frames) / float(sr) if sr > 0 else 0.0))
                if not audio_ctx.get("integ_ok", True):
                    res_base["grid_status"] = "corrupt"
                    res_base["error"] = audio_ctx.get("integ_msg") or "Stream truncado"
                    return res_base
            else:
                try:
                    info = sf.info(ruta)
                    sr = int(info.samplerate)
                    total_frames = int(info.frames)
                    dur_total = float(total_frames) / float(sr) if sr > 0 else 0.0
                except Exception as exc_sf:
                    # Intentar decodificación resiliente si libFLAC/libsndfile falla en seek/cabecera
                    mono_head, sr = AudioProcessorService._cargar_audio_head_resiliente(ruta, max_sec=58.0)
                    if mono_head is None or len(mono_head) < max(64, int(sr * 0.5)):
                        res_base["grid_status"] = "corrupt"
                        res_base["error"] = str(exc_sf)
                        return res_base
                    total_frames = len(mono_head)
                    dur_total = float(total_frames) / float(sr)

            if sr <= 0 or total_frames <= 0:
                res_base["grid_status"] = "corrupt"
                res_base["error"] = "Stream de audio vacío"
                return res_base

            win_specs = []
            if dur_total > 110.0:
                for w_off, w_sec in ((0.0, 32.0), (round(dur_total * 0.30, 3), 16.0), (round(dur_total * 0.66, 3), 16.0)):
                    st_w = min(total_frames - 1, int(round(w_off * sr)))
                    fr_w = min(total_frames - st_w, int(round(min(w_sec, max(8.0, dur_total - w_off - 1.0)) * sr)))
                    if fr_w > sr * 6:
                        win_specs.append((w_off, st_w, fr_w))
            elif dur_total > 45.0:
                mid_ratio = 0.55 if dur_total > 50.0 else 0.52
                for w_off, w_sec in ((0.0, min(36.0, dur_total)), (round(dur_total * mid_ratio, 3), 16.0)):
                    st_w = min(total_frames - 1, int(round(w_off * sr)))
                    fr_w = min(total_frames - st_w, int(round(min(w_sec, max(8.0, dur_total - w_off - 1.0)) * sr)))
                    if fr_w > sr * 6:
                        win_specs.append((w_off, st_w, fr_w))
            else:
                win_specs.append((0.0, 0, min(total_frames, int(round(dur_total * sr)))))

            beat_sec = 60.0 / bpm_f
            beat_ms = beat_sec * 1000.0
            fine_bins = max(256, int(round(beat_sec * 1000.0)))
            nb_c = max(96, int(round(beat_sec * 333.0)))
            db_f = float(first_downbeat_ms or 0.0)
            grid_phase_ms = db_f % beat_ms

            pre_fs = float(pre_env.get("fs") or 0.0) if pre_env else 0.0
            pre_wins = list(pre_env.get("windows") or ()) if pre_env else []

            window_results = []
            for w_off, st_w, fr_w in win_specs:
                pw = bw = sw = None
                fs = pre_fs
                if pre_wins and pre_fs > 0.0:
                    w_sec_target = float(fr_w) / float(sr)
                    for pw_off, p_arr, b_arr, s_arr, _, _ in pre_wins:
                        if abs(float(pw_off) - float(w_off)) <= 0.05:
                            n_need = min(len(p_arr), max(1, int(round(w_sec_target * pre_fs))))
                            if n_need >= int(pre_fs * 2.0):
                                pw = p_arr[:n_need]
                                bw = b_arr[:n_need]
                                sw = s_arr[:n_need]
                            break

                if pw is None and isinstance(audio_ctx, dict) and audio_ctx.get("head_mono") is not None:
                    hm = audio_ctx["head_mono"]
                    if w_off == 0.0 and len(hm) >= st_w + min(len(hm), fr_w):
                        mw = hm[st_w : st_w + fr_w]
                        pw, bw, sw, fs = AudioProcessorService._extraer_envolventes_bpm_grid(mw, sr)
                    else:
                        for ctx_off, ctx_mw in (audio_ctx.get("windows") or ()):
                            if abs(float(ctx_off) - float(w_off)) <= 0.05 and len(ctx_mw) >= fr_w // 2:
                                pw, bw, sw, fs = AudioProcessorService._extraer_envolventes_bpm_grid(ctx_mw[:min(len(ctx_mw), fr_w)], sr)
                                break

                if pw is None:
                    dw, _ = sf.read(ruta, start=st_w, frames=fr_w, dtype='float32')
                    mw = np.mean(dw, axis=1) if dw.ndim > 1 else dw
                    pw, bw, sw, fs = AudioProcessorService._extraer_envolventes_bpm_grid(mw, sr)

                if pw is None or len(pw) < int(fs * 2.0):
                    continue
                tw = w_off + np.arange(len(pw), dtype=np.float64) / fs
                phi_c = np.floor(((tw % beat_sec) / beat_sec) * nb_c).astype(np.int64) % nb_c
                cnt_c = np.maximum(1.0, np.bincount(phi_c, minlength=nb_c).astype(np.float64))
                prof_c = np.bincount(phi_c, weights=pw, minlength=nb_c) / cnt_c
                w_contrast = float(np.max(prof_c)) / max(1e-9, float(np.median(prof_c)))
                if w_contrast < 1.38:
                    continue

                phi_f = np.floor(((tw % beat_sec) / beat_sec) * fine_bins).astype(np.int64) % fine_bins
                cnt_f = np.maximum(1.0, np.bincount(phi_f, minlength=fine_bins).astype(np.float64))
                p_w = np.bincount(phi_f, weights=pw, minlength=fine_bins) / cnt_f
                b_w = np.bincount(phi_f, weights=bw, minlength=fine_bins) / cnt_f
                s_w = np.bincount(phi_f, weights=sw, minlength=fine_bins) / cnt_f

                anchor_s, hb_ratio, k_ratio = AudioProcessorService._anclar_frente_ataque_bombo(b_w, p_w, s_w, beat_sec)
                anchor_ms = (anchor_s * 1000.0) % beat_ms
                signed_err = ((grid_phase_ms - anchor_ms + 0.5 * beat_ms) % beat_ms) - 0.5 * beat_ms
                osw = np.maximum(0.0, np.diff(sw, prepend=sw[0]))
                window_results.append({
                    "contrast": w_contrast,
                    "wp95": float(np.percentile(pw, 95)),
                    "smax": float(np.max(sw)) if len(sw) > 0 else 0.0,
                    "k_ratio": float(k_ratio),
                    "anchor_ms": anchor_ms,
                    "abs_err_ms": abs(signed_err),
                    "signed_err_ms": signed_err,
                    "half_beat_ratio": hb_ratio,
                    "w_off": w_off,
                    "tw": tw,
                    "pw": pw,
                    "bw": bw,
                    "sw": sw,
                    "osw": osw,
                })

            if not window_results:
                res_base["grid_status"] = "low_confidence"
                res_base["is_ok"] = False
                return res_base

            # Filtrar ventanas de intro sin bombo o breakdowns suaves usando energía de pegada, sub y nitidez de bombo
            max_wp95 = max(w["wp95"] for w in window_results)
            max_smax = max(w["smax"] for w in window_results)
            max_kr = max(w["k_ratio"] for w in window_results)
            kr_floor = max(1.6, 0.45 * max_kr) if max_kr >= 3.0 else 0.0
            active_results = [
                w for w in window_results
                if w["wp95"] >= 0.30 * max_wp95
                and w["smax"] >= 0.30 * max_smax
                and w["k_ratio"] >= kr_floor
            ] or [max(window_results, key=lambda w: w["k_ratio"] * w["wp95"])]

            t_all = np.concatenate([w["tw"] for w in active_results])
            p_all = np.concatenate([w["pw"] for w in active_results])
            b_all = np.concatenate([w["bw"] for w in active_results])
            s_all = np.concatenate([w["sw"] for w in active_results])
            os_all = np.concatenate([w["osw"] for w in active_results])

            sub_cache = pre_env.get("subharmonic_cache") if isinstance(pre_env, dict) else None
            cached_issue = sub_cache.get(round(bpm_f, 2)) if isinstance(sub_cache, dict) else None
            if cached_issue is not None:
                metric_issue = cached_issue
            else:
                _, metric_issue, _ = AudioProcessorService._desambiguar_subarmonico_bpm(
                    t_all, p_all, os_all, bpm_f, allow_refine=False
                )
            phi_f = np.floor(((t_all % beat_sec) / beat_sec) * fine_bins).astype(np.int64) % fine_bins
            cnt_f = np.maximum(1.0, np.bincount(phi_f, minlength=fine_bins).astype(np.float64))
            p_g = np.bincount(phi_f, weights=p_all, minlength=fine_bins) / cnt_f
            b_g = np.bincount(phi_f, weights=b_all, minlength=fine_bins) / cnt_f
            s_g = np.bincount(phi_f, weights=s_all, minlength=fine_bins) / cnt_f

            phi_cg = np.floor(((t_all % beat_sec) / beat_sec) * nb_c).astype(np.int64) % nb_c
            cnt_cg = np.maximum(1.0, np.bincount(phi_cg, minlength=nb_c).astype(np.float64))
            prof_g = np.bincount(phi_cg, weights=p_all * 0.65 + b_all * 0.35, minlength=nb_c) / cnt_cg
            global_contrast = float(np.max(prof_g)) / max(1e-9, float(np.median(prof_g)))

            anchor_g_s, _, _ = AudioProcessorService._anclar_frente_ataque_bombo(b_g, p_g, s_g, beat_sec)
            anchor_g_ms = (anchor_g_s * 1000.0) % beat_ms
            global_err_ms = ((grid_phase_ms - anchor_g_ms + 0.5 * beat_ms) % beat_ms) - 0.5 * beat_ms

            # Comprobar si grid_phase_ms cayó en contratiempo respecto a la energía sub+punch real
            w90_bins = max(3, int(round(0.090 * fine_bins / beat_sec)))
            s_ext = np.concatenate([s_g, s_g[:w90_bins]])
            sub_fwd = np.convolve(s_ext, np.ones(w90_bins, dtype=np.float64) / float(w90_bins), mode='valid')[:fine_bins]
            sub_gate = np.sqrt(np.maximum(0.05, sub_fwd / max(1e-9, float(np.max(sub_fwd)))))
            p_smooth = np.convolve(np.concatenate([p_g[-3:], p_g, p_g[:3]]), np.ones(7, dtype=np.float64) / 7.0, mode='valid')
            k_vec = p_smooth * sub_gate
            rad_g = max(2, int(round(0.025 * fine_bins / beat_sec)))
            grid_bin = int(round((grid_phase_ms / beat_ms) * fine_bins)) % fine_bins
            half_grid_bin = (grid_bin + fine_bins // 2) % fine_bins
            k_at_grid = max(float(k_vec[(grid_bin + d) % fine_bins]) for d in range(-rad_g, rad_g + 1))
            k_at_half = max(float(k_vec[(half_grid_bin + d) % fine_bins]) for d in range(-rad_g, rad_g + 1))
            offbeat_ratio = float(k_at_half / max(1e-9, k_at_grid))

            # Medir deriva acústica entre ventanas reales con bombo activo respecto al ancla más nítida
            ref_win = max(active_results, key=lambda w: w["k_ratio"] * w["contrast"])
            ref_a = ref_win["anchor_ms"]
            rel_shifts = [(((w["anchor_ms"] - ref_a + 0.5 * beat_ms) % beat_ms) - 0.5 * beat_ms) for w in active_results]
            drift_ms = round(max(rel_shifts) - min(rel_shifts), 1) if len(rel_shifts) >= 2 else 0.0

            phase_err_ms = round(abs(global_err_ms), 1)
            k_first = math.ceil((max(0.0, db_f - 12.0) / 1000.0 - anchor_g_s) / beat_sec)
            expected_db_ms = round(max(0.0, (anchor_g_s + float(k_first) * beat_sec) * 1000.0), 1)

            if global_contrast < 1.38:
                status = "low_confidence"
            elif metric_issue or (offbeat_ratio >= 1.25 and abs(abs(global_err_ms) - (0.5 * beat_ms)) <= 40.0):
                status = "offbeat"
            elif drift_ms >= 22.0:
                status = "drift"
            elif phase_err_ms >= 20.0:
                status = "offgrid"
            else:
                status = "ok"

            return {
                "grid_status": status,
                "is_ok": status == "ok",
                "phase_err_ms": phase_err_ms,
                "drift_ms": drift_ms,
                "contrast": round(global_contrast, 2),
                "offbeat_ratio": round(offbeat_ratio, 2),
                "windows_checked": len(active_results),
                "expected_downbeat_ms": expected_db_ms,
            }
        except Exception as exc:
            res_base["grid_status"] = "corrupt"
            res_base["error"] = str(exc)
            return res_base

    @staticmethod
    def calcular_bpm_acustico_exacto(ruta: str, bpm_hint: float = 0.0) -> float:
        """Calcula el tempo acústico real (BPM) mediante autocorrelación FFT normalizada (70-185 BPM)
        y barrido dual Phase-Fold sobre inicio y tramo tardío con actual_fs = sr / hop exacto.
        Retorna float con 2 decimales exactos sin deriva temporal."""
        bpm_exact, _, _, _ = AudioProcessorService._resolver_bpm_y_downbeat_acustico(
            ruta, bpm_hint=bpm_hint, incluir_cola=False
        )
        return bpm_exact

    @staticmethod
    def detectar_trim_y_downbeat(ruta: str, bpm: float = 0.0, incluir_cola: bool = False) -> tuple:
        """Calcula de forma rigurosa:
        1. Recorte bidireccional de silencio (Zero-Crossing Auto-Trim a -48 dBFS en Cabecera y Cola).
        2. Fijación del Beatgrid 1.0.0 anclado al borde frontal del ataque real del bombo
           mediante Phase-Fold sobre toda la pista (downbeat >= trim_start).
        Retorna:
          Si incluir_cola=False: (trim_start_ms, first_downbeat_ms)
          Si incluir_cola=True:  (trim_start_ms, first_downbeat_ms, trim_end_ms)"""
        _, trim_start_ms, downbeat_ms, trim_end_ms = AudioProcessorService._resolver_bpm_y_downbeat_acustico(
            ruta, bpm_hint=bpm, incluir_cola=incluir_cola
        )
        if incluir_cola:
            return trim_start_ms, downbeat_ms, trim_end_ms
        return trim_start_ms, downbeat_ms

    @staticmethod
    def analizar_track_avanzado(ruta: str, verificar_beatgrid: bool = False, fast_mode: bool = True, allow_online: bool = True, audio_ctx: dict = None) -> dict:
        filename = os.path.basename(ruta)
        ext = os.path.splitext(filename)[1].lower()
        artist_fb, title_fb = AudioProcessorService._parsear_nombre(filename)

        title = ""
        artist = ""
        bpm = 0.0
        key = ""
        duration_sec = 0
        trim_start_ms = 0.0
        first_downbeat_ms = 0.0
        danceability_val = 0
        mood_val = ""
        genre_val = "Desconocido"
        subgenre_val = ""

        real_fmt = AudioProcessorService.detectar_formato_audio(ruta)

        # Intento de lectura inteligente basado en el contenedor real del archivo
        try:
            if real_fmt == "flac":
                try:
                    f = FLAC(ruta)
                    title = f.get("TITLE", [""])[0]
                    artist = f.get("ARTIST", [""])[0]
                    key = AudioProcessorService.normalizar_key(f.get("INITIALKEY", f.get("KEY", [""]))[0])
                    bpm_val = f.get("BPM", [""])[0]
                    if bpm_val:
                        bpm = float(str(bpm_val).replace(",", "."))
                    duration_sec = round(float(f.info.length), 3) if f.info and getattr(f.info, "length", 0) else 0
                    trim_raw = f.get("TRIM_START_MS", [""])[0]
                    down_raw = f.get("FIRST_DOWNBEAT_MS", [""])[0]
                    dance_raw = f.get("DANCEABILITY", [""])[0]
                    mood_raw = f.get("MOOD", [""])[0]
                    raw_genre = f.get("GENRE", [""])[0]
                    raw_subgenre = f.get("SUBGENRE", [""])[0]
                    if raw_genre:
                        genre_val = str(raw_genre)
                    if raw_subgenre:
                        subgenre_val = str(raw_subgenre)
                    if trim_raw:
                        try:
                            trim_start_ms = float(trim_raw)
                        except Exception:
                            pass
                    if down_raw:
                        try:
                            first_downbeat_ms = float(down_raw)
                        except Exception:
                            pass
                    if dance_raw:
                        try:
                            danceability_val = int(dance_raw)
                        except Exception:
                            pass
                    if mood_raw:
                        mood_val = str(mood_raw)
                except Exception:
                    real_fmt = "mp3"  # Fallback a inspección ID3/MP3 si falla FLAC

            if real_fmt == "mp3":
                try:
                    mp = MP3(ruta)
                    if mp and mp.info:
                        duration_sec = round(float(getattr(mp.info, "length", 0)), 3)
                except Exception:
                    pass
                try:
                    id3_tags = ID3(ruta)
                    t_frame = id3_tags.get("TXXX:TRIM_START_MS")
                    d_frame = id3_tags.get("TXXX:FIRST_DOWNBEAT_MS")
                    dance_frame = id3_tags.get("TXXX:DANCEABILITY")
                    mood_frame = id3_tags.get("TXXX:MOOD")
                    tcon_frame = id3_tags.get("TCON")
                    subg_frame = id3_tags.get("TXXX:SUBGENRE")
                    tit2 = id3_tags.get("TIT2")
                    tpe1 = id3_tags.get("TPE1")
                    tbpm = id3_tags.get("TBPM")
                    tkey = id3_tags.get("TKEY") or id3_tags.get("TXXX:INITIALKEY") or id3_tags.get("TXXX:KEY")
                    if tit2 and tit2.text:
                        title = str(tit2.text[0])
                    if tpe1 and tpe1.text:
                        artist = str(tpe1.text[0])
                    if tbpm and tbpm.text:
                        try:
                            bpm = float(str(tbpm.text[0]).replace(",", "."))
                        except Exception:
                            pass
                    if tkey and tkey.text:
                        key = AudioProcessorService.normalizar_key(str(tkey.text[0]))
                    if tcon_frame and tcon_frame.text:
                        genre_val = str(tcon_frame.text[0])
                    if subg_frame and subg_frame.text:
                        subgenre_val = str(subg_frame.text[0])
                    if t_frame and t_frame.text:
                        trim_start_ms = float(t_frame.text[0])
                    if d_frame and d_frame.text:
                        first_downbeat_ms = float(d_frame.text[0])
                    if dance_frame and dance_frame.text:
                        try:
                            danceability_val = int(dance_frame.text[0])
                        except Exception:
                            pass
                    if mood_frame and mood_frame.text:
                        mood_val = str(mood_frame.text[0])
                except Exception:
                    pass

            elif real_fmt in ("m4a", "aac", "mp4"):
                try:
                    mp4 = MP4(ruta)
                    if mp4.info:
                        duration_sec = int(getattr(mp4.info, "length", 0))
                    title = str(mp4.get("\xa9nam", [""])[0])
                    artist = str(mp4.get("\xa9ART", [""])[0])
                    bpm_raw = mp4.get("tmpo", [""])[0]
                    if bpm_raw:
                        try:
                            bpm = float(bpm_raw)
                        except Exception:
                            pass
                    key_raw = mp4.get("----:com.apple.iTunes:initialkey", [b""])[0]
                    if key_raw:
                        key = AudioProcessorService.normalizar_key(key_raw.decode("utf-8", "ignore") if isinstance(key_raw, bytes) else str(key_raw))
                    genre_raw = mp4.get("\xa9gen", [""])[0]
                    if genre_raw:
                        genre_val = str(genre_raw)
                    sub_raw = mp4.get("----:com.apple.iTunes:SUBGENRE", [b""])[0]
                    if sub_raw:
                        subgenre_val = sub_raw.decode("utf-8", "ignore") if isinstance(sub_raw, bytes) else str(sub_raw)
                except Exception:
                    pass

            elif real_fmt in ("aiff", "aif"):
                try:
                    aif = AIFF(ruta)
                    if aif.info:
                        duration_sec = int(getattr(aif.info, "length", 0))
                    if aif.tags:
                        tit2 = aif.tags.get("TIT2")
                        tpe1 = aif.tags.get("TPE1")
                        tbpm = aif.tags.get("TBPM")
                        tkey = aif.tags.get("TKEY")
                        if tit2 and tit2.text:
                            title = str(tit2.text[0])
                        if tpe1 and tpe1.text:
                            artist = str(tpe1.text[0])
                        if tbpm and tbpm.text:
                            try:
                                bpm = float(str(tbpm.text[0]).replace(",", "."))
                            except Exception:
                                pass
                        if tkey and tkey.text:
                            key = AudioProcessorService.normalizar_key(str(tkey.text[0]))
                except Exception:
                    pass

            # Fallback genérico si no se extrajo información
            if not title or duration_sec <= 0:
                m = MutagenFile(ruta, easy=True)
                if m:
                    if duration_sec <= 0 and m.info:
                        duration_sec = int(getattr(m.info, "length", 0))
                    if not title:
                        title = str(m.get("title", [""])[0])
                    if not artist:
                        artist = str(m.get("artist", [""])[0])
                    if bpm <= 0:
                        raw_bpm = str(m.get("bpm", [""])[0]).replace(",", ".")
                        if raw_bpm:
                            try:
                                bpm = float(raw_bpm)
                            except ValueError:
                                pass
                    if not key:
                        raw_key = str(m.get("initialkey", m.get("key", [""]))[0])
                        if raw_key:
                            key = AudioProcessorService.normalizar_key(raw_key)
                    if not genre_val or genre_val == "Desconocido":
                        m_genre = str(m.get("genre", [""])[0])
                        if m_genre:
                            genre_val = m_genre
        except Exception:
            pass

        if not title:
            title = title_fb
        if not artist:
            artist = artist_fb

        missing_meta = (bpm <= 0.0 or not key)

        # ORDEN ESTRICTO: 1º/2º RESOLVER BPM ACÚSTICO Y BEATGRID EN PASADA ÚNICA SIN DERIVA
        trim_end_ms = 0.0
        if bpm <= 20.0 or (trim_start_ms <= 0.0 and first_downbeat_ms <= 0.0) or not fast_mode:
            try:
                bpm_acustico, t_start_res, d_down_res, t_end_res = AudioProcessorService._resolver_bpm_y_downbeat_acustico(
                    ruta, bpm_hint=bpm, incluir_cola=True, audio_ctx=audio_ctx
                )
                if bpm <= 20.0 or (bpm_acustico > 20.0 and (not fast_mode or abs(bpm - bpm_acustico) >= 0.05)):
                    bpm = bpm_acustico
                if (trim_start_ms <= 0.0 and first_downbeat_ms <= 0.0) or not fast_mode:
                    trim_start_ms = t_start_res
                    first_downbeat_ms = d_down_res
                    trim_end_ms = t_end_res
            except Exception:
                pass

        if bpm <= 0.0:
            bpm = 128.00

        # Tonalidad acústica real (reemplaza cualquier tag erróneo o faltante; jamás inventar por tamaño de archivo)
        if not fast_mode or not key or key == "--":
            try:
                key_res = AudioProcessorService.detectar_tonalidad_acustica(ruta, existing_key=key, audio_ctx=audio_ctx)
                dsp_key = str(key_res.get("key") or "").strip()
                best_r = float(key_res.get("confidence") or 0.0)
                tag_r = float(key_res.get("tag_confidence") if key_res.get("tag_confidence") is not None else -1.0)
                if dsp_key:
                    if not key or key == "--":
                        if best_r >= 0.22:
                            key = dsp_key
                    elif not fast_mode:
                        if (best_r >= 0.52 and (best_r - tag_r) >= 0.20) or (tag_r < 0.22 and best_r >= 0.45):
                            key = dsp_key
            except Exception:
                pass
        if key == "--":
            key = ""

        # El Downbeat siempre debe ser >= trim_start_ms
        if first_downbeat_ms < trim_start_ms:
            first_downbeat_ms = trim_start_ms

        mins = int(duration_sec) // 60
        secs = int(duration_sec) % 60
        dur_str = f"{mins}:{secs:02d}" if duration_sec > 0 else "5:30"
        
        # Cálculo DSP acústico real de Energía (RMS + Crest Factor) y Bailabilidad
        dsp_energy, dsp_dance = AudioProcessorService.calcular_dsp_energia_y_bailabilidad(ruta, bpm=bpm, audio_ctx=audio_ctx)
        energy = dsp_energy
        if danceability_val <= 0:
            danceability_val = dsp_dance

        dur_ms = int(round(float(duration_sec) * 1000)) if duration_sec > 0 else 300000
        # En modo rápido (auditoría de catálogo) calculamos el fraseo 4/4 matemáticamente en <0.05ms
        cues = AudioProcessorService.calcular_8_hot_cues_fraseo(
            duration_ms=dur_ms,
            bpm=bpm,
            downbeat_ms=int(first_downbeat_ms),
            ruta=(ruta if not fast_mode else None),
            trim_start_ms=int(trim_start_ms),
            trim_end_ms=int(trim_end_ms)
        )

        subtag_val = ""
        valence_val = 50
        arousal_val = energy
        try:
            from services.mood_intelligence_service import MoodIntelligenceService
            mood_res = MoodIntelligenceService.clasificar_mood(
                bpm=bpm,
                key=key,
                energy=energy,
                danceability=danceability_val,
                filepath=ruta,
                audio_ctx=audio_ctx
            )
            if not mood_val:
                mood_val = mood_res.get("mood", "Peak Time")
            subtag_val = mood_res.get("subtag", f"{mood_val} / Driving")
            valence_val = mood_res.get("valence", 50)
            arousal_val = mood_res.get("arousal", energy)
            tactical_comment = MoodIntelligenceService.generar_comentario_tactico(
                bpm=bpm,
                key=key,
                mood=mood_val,
                subtag=subtag_val,
                energy=energy,
                cues=cues,
                first_downbeat_ms=first_downbeat_ms,
                lang="es"
            )
        except Exception as e:
            if not mood_val:
                mood_val = "Peak Time"
            subtag_val = f"{mood_val} / Driving"
            tactical_comment = f"[{bpm:.1f} BPM | {key}] Intro limpia 32b • Drop contundente • Outro 64b"

        # Resolución y normalización canónica de Género y Subgénero (corrige tags erróneos por Tier 0/1)
        allow_online_lookup = bool(allow_online and (not genre_val or genre_val == "Desconocido"))
        try:
            canon_g, canon_sub = AudioProcessorService.normalizar_genero_y_subgenero_canonico(
                raw_genre=genre_val if not allow_online_lookup else "",
                raw_subgenre=subgenre_val if subgenre_val and subgenre_val != "Desconocido" else "",
                bpm=bpm,
                filepath=ruta,
                title=title,
                artist=artist,
                allow_online=allow_online_lookup,
            )
            if canon_g and canon_g != "Desconocido":
                genre_val = canon_g
                subgenre_val = canon_sub
        except Exception:
            if not genre_val or genre_val == "Desconocido":
                from domain.music_taxonomy import MusicTaxonomy
                genre_val, subgenre_val = MusicTaxonomy.normalizar_genero_y_subgenero(
                    raw_genre=None,
                    raw_subgenre=subgenre_val if subgenre_val and subgenre_val != "Desconocido" else None,
                    artist=artist,
                    title=title,
                    bpm=bpm
                )

        return {
            "title": title,
            "artist": artist,
            "bpm": bpm,
            "key": key,
            "energy": energy,
            "danceability": danceability_val,
            "dance": danceability_val,
            "mood": mood_val,
            "mood_subtag": subtag_val,
            "valence": valence_val,
            "arousal": arousal_val,
            "comment": tactical_comment,
            "genre": genre_val,
            "subgenre": subgenre_val,
            "duration": dur_str,
            "duration_sec": round(duration_sec, 2),
            "duration_ms": int(duration_sec * 1000),
            "missing_meta": missing_meta,
            "format": ext.replace(".", "").upper(),
            "sample_rate_khz": 44.1,
            "bitrate_kbps": 320 if ext == ".mp3" else 1411,
            "bit_depth": 16,
            "trim_start_ms": trim_start_ms,
            "trim_end_ms": trim_end_ms,
            "first_downbeat_ms": first_downbeat_ms,
            "cues": cues
        }

    @staticmethod
    def calcular_8_hot_cues_fraseo(duration_ms: int = 300000, bpm: float = 128.0, downbeat_ms: int = 0, ruta: str = None, trim_start_ms: int = 0, trim_end_ms: int = 0) -> list:
        """Calcula los Hot Cues estándar (Pads Numark NV2 / Pioneer DJ) sincronizados
        al Beatgrid Rekordbox/Serato usando anclajes fijos de club."""
        return AudioProcessorService.generar_hot_cues_estandar_performance(
            duration_ms=duration_ms,
            bpm=bpm,
            downbeat_ms=downbeat_ms,
            ruta=ruta,
            trim_start_ms=trim_start_ms,
            trim_end_ms=trim_end_ms
        )

    @staticmethod
    def calcular_8_hot_cues_acusticos(ruta: str, duration_ms: int = 300000, bpm: float = 128.0, downbeat_ms: int = 0, trim_start_ms: int = 0, trim_end_ms: int = 0) -> list:
        """Algoritmo acústico híbrido (Sub-Bass Transients Enfoque 4 + Fraseo Cuantizado Enfoque 1):
        1. Filtra la señal subgrave (< 150 Hz) y calcula envolventes RMS compás a compás.
        2. Detecta caídas sostenidas de graves (Breakdowns) e incrementos explosivos (Drops: Delta Low > 20%).
        3. Cuantiza cada marcador al límite estricto de frase musical (16 o 32 compases) anclado al Beatgrid 1.0.0."""
        import soundfile as sf
        import numpy as np
        import scipy.signal as signal

        bpm_clean = float(bpm) if bpm and float(bpm) > 20.0 else 128.0
        dur_clean = int(duration_ms) if duration_ms and int(duration_ms) > 1000 else 300000
        downbeat_clean = max(0, int(downbeat_ms))

        if ruta and os.path.exists(ruta):
            try:
                sfi = sf.info(ruta)
                if sfi.duration > 1.0:
                    real_ms = int(sfi.duration * 1000)
                    if dur_clean < real_ms - 2000 or dur_clean == 300000:
                        dur_clean = real_ms
            except Exception:
                pass

        # Lectura rápida decodificada a mono float32
        data, sr_in = sf.read(ruta, dtype='float32')
        mono = np.mean(data, axis=1) if data.ndim > 1 else data

        # Submuestreo a ~12 kHz para ejecución DSP en < 150ms
        decimate = max(1, sr_in // 12000)
        sr_sub = sr_in // decimate
        mono_sub = mono[::decimate]

        # Filtro Butterworth paso bajo a 150 Hz para aislar la pegada del bombo y subgrave
        sos = signal.butter(2, 150.0 / (sr_sub / 2.0), btype='low', output='sos')
        low_mono = signal.sosfilt(sos, mono_sub)

        beat_ms = 60000.0 / bpm_clean
        bar_ms = beat_ms * 4.0
        bar_samples = int(sr_sub * (bar_ms / 1000.0))
        if bar_samples <= 0:
            bar_samples = int(sr_sub * 2.0)

        # Usar la duración neta entre downbeat y trim_end
        end_ms = trim_end_ms if (trim_end_ms and trim_end_ms > downbeat_clean) else dur_clean
        total_bars = max(8, int((end_ms - downbeat_clean) / bar_ms))
        num_bars_audio = min(total_bars, len(mono_sub) // bar_samples)

        rms_total = np.zeros(num_bars_audio)
        rms_sub = np.zeros(num_bars_audio)
        for b in range(num_bars_audio):
            s = b * bar_samples
            e = s + bar_samples
            rms_total[b] = np.sqrt(np.mean(mono_sub[s:e]**2))
            rms_sub[b] = np.sqrt(np.mean(low_mono[s:e]**2))

        # Gradiente diferencial de subgraves respecto a los 4 compases precedentes
        delta_low = np.zeros(num_bars_audio)
        for i in range(2, num_bars_audio):
            prev_low = np.mean(rms_sub[max(0, i-4):i])
            delta_low[i] = rms_sub[i] - prev_low

        # 1. Cue 1: Downbeat 1.0.0 (Primer beat real)
        o1 = 0

        # 2. Cue 2: Hi-Hats In / Groove In (Compás 17 o 33)
        # Buscar el primer salto significativo en energía de frecuencias medias/altas en los primeros compases
        o2 = 16 if total_bars >= 32 else 8
        if total_bars >= 48 and num_bars_audio >= 33:
            # Si el compás 16 es todavía muy calmo y en el 32 entra percusión completa
            if rms_total[32] > rms_total[16] * 1.25:
                o2 = 32

        # 3. Cue 3: Bassline In / Transición Intro (Compás 33 o 49)
        o3 = max(o2 + 8, 32 if total_bars >= 64 else 16)
        if total_bars >= 80 and o2 == 32:
            o3 = 48

        # 4 & 5. Drop 1 (Clímax) y Main Break:
        # Buscar en la ventana 25% a 65% de la pista el punto de mayor subidón de subgraves (delta_low)
        drop1_min_bar = max(o3 + 8, int(total_bars * 0.25))
        drop1_max_bar = min(num_bars_audio - 16, int(total_bars * 0.65))

        best_drop1_bar = int(total_bars * 0.40)
        best_drop1_score = -999.0
        for b in range(drop1_min_bar, max(drop1_min_bar + 1, drop1_max_bar)):
            # Puntuación combinada: salto de subgraves + nivel absoluto
            score = delta_low[b] * 0.7 + rms_sub[b] * 0.3
            if score > best_drop1_score:
                best_drop1_score = score
                best_drop1_bar = b

        # Cuantizar Drop 1 a límite de frase musical (múltiplos de 8 compases)
        quant_drop1_bar = int(round(best_drop1_bar / 8.0)) * 8
        if quant_drop1_bar <= o3:
            quant_drop1_bar = o3 + 8
        o5 = min(total_bars - 16, quant_drop1_bar) # Cue 5: Drop 1

        # Cue 4: Main Break (Inicio del parón o subidón que precede al Drop 1, típicamente 8 o 16 compases antes)
        # Buscar retroactivamente dónde cayó el subgrave
        break_candidate = max(o3, o5 - 16)
        for b in range(max(o3, o5 - 24), min(o5, num_bars_audio)):
            if rms_sub[b] < np.mean(rms_sub) * 0.6:
                break_candidate = int(round(b / 8.0)) * 8
                break
        o4 = max(o3 + 4, min(o5 - 4, break_candidate))

        # 6 & 7. Drop 2 (Re-Kick) y Mid Break:
        # Buscar en la ventana 60% a 85% de la pista
        drop2_min_bar = max(o5 + 16, int(total_bars * 0.60))
        drop2_max_bar = min(num_bars_audio - 8, int(total_bars * 0.88))

        best_drop2_bar = int(total_bars * 0.75)
        best_drop2_score = -999.0
        if drop2_min_bar < num_bars_audio and drop2_max_bar > drop2_min_bar:
            for b in range(drop2_min_bar, min(drop2_max_bar, num_bars_audio)):
                score = delta_low[b] * 0.7 + rms_sub[b] * 0.3
                if score > best_drop2_score:
                    best_drop2_score = score
                    best_drop2_bar = b

        quant_drop2_bar = int(round(best_drop2_bar / 8.0)) * 8
        if quant_drop2_bar <= o5 + 8:
            quant_drop2_bar = o5 + 16
        o7 = min(total_bars - 8, quant_drop2_bar) # Cue 7: Drop 2

        # Cue 6: Mid Break (Parón entre Drop 1 y Drop 2)
        mid_break_cand = max(o5 + 8, o7 - 16)
        if o5 + 8 < num_bars_audio:
            for b in range(o5 + 8, min(o7, num_bars_audio)):
                if rms_sub[b] < np.mean(rms_sub) * 0.65:
                    mid_break_cand = int(round(b / 8.0)) * 8
                    break
        o6 = max(o5 + 4, min(o7 - 4, mid_break_cand))

        # 8. Cue 8: Outro Mix Point (32 o 16 compases antes del fin utilizable trim_end)
        outro_cand = int((total_bars - 16) / 8) * 8
        if outro_cand - o7 >= 16 and outro_cand <= total_bars - 8:
            o8 = outro_cand
        else:
            o8 = total_bars + 999  # Se descartará por sobrepasar total_bars

        raw_offsets = [o1, o2, o3, o4, o5, o6, o7, o8]
        cue_configs = [
            {"id": 1, "name": "Kick / Intro", "color": "#ef4444", "rgb": (239, 68, 68), "text": "text-red-400", "border": "border-red-500/50", "bg": "bg-red-500/10"},
            {"id": 2, "name": "Hi-Hats In", "color": "#f97316", "rgb": (249, 115, 22), "text": "text-orange-400", "border": "border-orange-500/50", "bg": "bg-orange-500/10"},
            {"id": 3, "name": "Bassline", "color": "#eab308", "rgb": (234, 179, 8), "text": "text-yellow-400", "border": "border-yellow-500/50", "bg": "bg-yellow-500/10"},
            {"id": 4, "name": "Main Break", "color": "#22c55e", "rgb": (34, 197, 94), "text": "text-green-400", "border": "border-green-500/50", "bg": "bg-green-500/10"},
            {"id": 5, "name": "Drop 1 (Climax)", "color": "#06b6d4", "rgb": (6, 182, 212), "text": "text-cyan-400", "border": "border-cyan-500/50", "bg": "bg-cyan-500/10"},
            {"id": 6, "name": "Mid Break", "color": "#3b82f6", "rgb": (59, 130, 246), "text": "text-blue-400", "border": "border-blue-500/50", "bg": "bg-blue-500/10"},
            {"id": 7, "name": "Drop 2 (Re-Kick)", "color": "#a855f7", "rgb": (168, 85, 247), "text": "text-purple-400", "border": "border-purple-500/50", "bg": "bg-purple-500/10"},
            {"id": 8, "name": "Outro Mix Point", "color": "#ec4899", "rgb": (236, 72, 153), "text": "text-pink-400", "border": "border-pink-500/50", "bg": "bg-pink-500/10"}
        ]

        valid_offsets = []
        for i, off in enumerate(raw_offsets):
            if off > total_bars - 8:
                continue
            if i == 0:
                valid_offsets.append((off, cue_configs[i]))
            else:
                prev_off = valid_offsets[-1][0]
                min_dist = 16 if (i >= 5) else 8
                if (off - prev_off) >= min_dist:
                    valid_offsets.append((off, cue_configs[i]))

        result = []
        for idx, (b_offset, cfg) in enumerate(valid_offsets[:8]):
            compas = b_offset + 1
            pos_ms = int(downbeat_clean + (b_offset * bar_ms))
            if pos_ms > dur_clean - int(6 * bar_ms):
                continue

            sec = pos_ms / 1000.0
            m = int(sec // 60)
            s = sec % 60
            time_str = f"{m:02d}:{s:04.1f}"
            pct = round(pos_ms / dur_clean, 4) if dur_clean > 0 else 0.0

            result.append({
                "id": idx + 1,
                "bar": compas,
                "bar_str": f"Bar {compas}",
                "name": f"{cfg['name']} (Bar {compas})",
                "short_name": cfg["name"],
                "pos_ms": pos_ms,
                "time": time_str,
                "pct": pct,
                "color": cfg["color"],
                "rgb": cfg["rgb"],
                "text": cfg["text"],
                "border": cfg["border"],
                "bg": cfg["bg"]
            })

        return result

    @staticmethod
    def generar_hot_cues_plantilla_club(duration_ms: int = 300000, bpm: float = 128.0, downbeat_ms: int = 0) -> list:
        """Motor de Auto-Mapping con Plantilla Club Extended (16/32 compases).
        Delega en la distribución homogénea de Anclajes Fijos."""
        return AudioProcessorService.generar_hot_cues_estandar_performance(
            duration_ms=duration_ms,
            bpm=bpm,
            downbeat_ms=downbeat_ms
        )

    @staticmethod
    def generar_hot_cues_estandar_performance(duration_ms: int = 300000, bpm: float = 128.0, downbeat_ms: int = 0, ruta: str = None, trim_start_ms: int = 0, trim_end_ms: int = 0) -> list:
        """Motor de Hot Cues Estándar de Performance con ANCLAJES FIJOS (Fraseo Métrico de Club).
        Asigna Hot Cues anclados rígidamente a los límites métricos de frase (múltiplos de 8, 16, 32 y 64 compases)
        cuantizados al Beatgrid Rekordbox/Serato:
        - Si la pista tiene duración suficiente (>= 160 compases), completa hasta los 8 Hot Cues con distribución homogénea.
        - Si la pista es más corta o no justifica 8 pads, genera únicamente los cues útiles (de 4 a 7 pads) respetando
          una separación mínima de >= 16 compases entre cues de salida y una zona de guarda de >= 8 compases antes del fin.
        - Elimina cualquier apiñamiento artificial o escalera de salida en el fadeout.
        """
        try:
            bpm_clean = float(bpm) if bpm and float(bpm) > 20.0 else 128.0
        except Exception:
            bpm_clean = 128.0

        try:
            dur_clean = int(duration_ms) if duration_ms and int(duration_ms) > 1000 else 300000
        except Exception:
            dur_clean = 300000

        try:
            downbeat_clean = max(0, int(downbeat_ms))
        except Exception:
            downbeat_clean = 0

        # Blindaje de duración real contra archivos de disco (solo si dur_clean es desconocida o valor por defecto)
        if (dur_clean == 300000 or dur_clean <= 1000) and ruta and os.path.exists(ruta):
            try:
                import soundfile as sf_chk
                sfi = sf_chk.info(ruta)
                if sfi.duration > 1.0:
                    dur_clean = int(sfi.duration * 1000)
            except Exception:
                pass

        beat_ms = 60000.0 / bpm_clean
        bar_ms = beat_ms * 4.0
        end_ms = trim_end_ms if (trim_end_ms and trim_end_ms > downbeat_clean) else dur_clean
        usable_dur = max(1000, end_ms - downbeat_clean)
        total_bars = max(8, int(usable_dur / bar_ms))

        # Configuración de anclajes fijos según frases estándar de club (EDM / House / Techno / Urban)
        cues_plan = []

        # 1. Pad 1 (Rojo): Primer Golpe (Intro Downbeat en 1.1)
        cues_plan.append((0, "Primer Golpe (Intro)", "#ef4444", (239, 68, 68), "Lanzamiento principal en compás 1.1"))

        # 2. Pad 2 (Naranja): Hi-Hats In / Percusión (Compás 17 o 9)
        p2_bar = 16 if total_bars >= 48 else 8
        cues_plan.append((p2_bar, "Hi-Hats / Percusión", "#f97316", (249, 115, 22), f"Entrada rítmica en compás {p2_bar + 1}"))

        # 3. Pad 3 (Amarillo): Bassline / Groove In (Compás 33 o 25 o 17)
        if total_bars >= 96:
            p3_bar = 32
        elif total_bars >= 64:
            p3_bar = 24
        else:
            p3_bar = 16
        if p3_bar - cues_plan[-1][0] >= 8 and p3_bar <= total_bars - 8:
            cues_plan.append((p3_bar, "Bassline / Groove", "#eab308", (234, 179, 8), f"Entrada del bajo principal en compás {p3_bar + 1}"))

        # 4. Pad 4 (Verde): Break 1 (Parón Melódico) (Compás 65 o 49 o 33)
        if total_bars >= 144:
            p4_bar = 64
        elif total_bars >= 96:
            p4_bar = 48
        elif total_bars >= 64:
            p4_bar = 32
        else:
            p4_bar = 24
        if p4_bar - cues_plan[-1][0] >= 8 and p4_bar <= total_bars - 8:
            cues_plan.append((p4_bar, "Break 1 (Parón)", "#22c55e", (34, 197, 94), f"Parón melódico en compás {p4_bar + 1} para bajar energía"))

        # 5. Pad 5 (Cian): Drop 1 (Clímax Principal / Slam Mix)
        if total_bars >= 160:
            p5_bar = 96
        elif total_bars >= 144:
            p5_bar = 80
        elif total_bars >= 96:
            p5_bar = 64
        elif total_bars >= 64:
            p5_bar = 48
        else:
            p5_bar = 32
        if p5_bar - cues_plan[-1][0] >= 8 and p5_bar <= total_bars - 8:
            cues_plan.append((p5_bar, "Drop 1 (Clímax)", "#06b6d4", (6, 182, 212), f"Explosión principal / Slam Mix en compás {p5_bar + 1}"))

        # 6. Pad 6 (Azul): Break 2 / Re-Build (Segundo parón)
        # Solo si hay suficiente margen antes del final (>= 32 compases tras Drop 1)
        if total_bars >= 176:
            p6_bar = 128
        elif total_bars >= 144:
            p6_bar = 112
        elif total_bars >= 128:
            p6_bar = 96
        else:
            p6_bar = None
        if p6_bar is not None and (p6_bar - cues_plan[-1][0] >= 16) and (total_bars - p6_bar >= 24):
            cues_plan.append((p6_bar, "Break 2 (Re-Build)", "#3b82f6", (59, 130, 246), f"Segundo parón intermedio en compás {p6_bar + 1}"))

        # 7. Pad 7 (Morado): Drop 2 (Segundo Clímax) o Inicio de Outro
        last_b = cues_plan[-1][0]
        if total_bars - last_b >= 32:
            p7_bar = last_b + 16
            if p7_bar <= total_bars - 16:
                cues_plan.append((p7_bar, "Drop 2 (Segundo Clímax)", "#a855f7", (168, 85, 247), f"Segundo clímax en compás {p7_bar + 1}"))

        # 8. Outro Mix Point (Salida) / Outro Loop de Seguridad
        last_b = cues_plan[-1][0]
        outro_b = int((total_bars - 16) / 8) * 8
        if outro_b - last_b >= 16 and outro_b <= total_bars - 8:
            cues_plan.append((outro_b, "Inicio Outro (Mix Out)", "#ec4899", (236, 72, 153), f"Base rítmica para mezclar hacia el siguiente track (Compás {outro_b + 1})"))
        elif total_bars - last_b >= 16:
            p_out = last_b + 16
            if p_out <= total_bars - 8:
                cues_plan.append((p_out, "Inicio Outro (Mix Out)", "#ec4899", (236, 72, 153), f"Base rítmica de salida (Compás {p_out + 1})"))

        # Pad 8 adicional si aún quedan < 8 pads y hay espacio de al menos 16 compases útiles de base
        if len(cues_plan) < 8:
            last_b = cues_plan[-1][0]
            if total_bars - last_b >= 16:
                p_loop = last_b + 16
                if p_loop <= total_bars - 6:
                    cues_plan.append((p_loop, "Loop Seguridad (Outro)", "#d946ef", (217, 70, 239), f"Bucle de rescate en compás {p_loop + 1}"))

        result = []
        for idx, (b_off, name, color, rgb, desc) in enumerate(cues_plan[:8]):
            compas = b_off + 1
            pos_ms = int(downbeat_clean + (b_off * bar_ms))
            if pos_ms > dur_clean - int(6 * bar_ms):
                continue

            sec = pos_ms / 1000.0
            m = int(sec // 60)
            s = sec % 60
            time_str = f"{m:02d}:{s:04.1f}"
            pct = round(pos_ms / dur_clean, 4) if dur_clean > 0 else 0.0

            result.append({
                "id": idx + 1,
                "bar": compas,
                "bar_str": f"Bar {compas}",
                "name": f"{name} (Bar {compas})",
                "short_name": name,
                "pos_ms": pos_ms,
                "time": time_str,
                "pct": pct,
                "color": color,
                "rgb": rgb,
                "desc": desc
            })

        return result

    @staticmethod
    def calcular_comparativa_hot_cues(ruta: str = None, duration_ms: int = 300000, bpm: float = 128.0, downbeat_ms: int = 0, trim_start_ms: int = 0, trim_end_ms: int = 0) -> dict:
        """Calcula simultáneamente las dos variantes de Hot Cues (Estándar Performance vs Acústico Progresivo)
        con su descripción comparativa compás a compás para previsualización dual en el Waveform."""
        cues_estandar = AudioProcessorService.generar_hot_cues_estandar_performance(
            duration_ms=duration_ms,
            bpm=bpm,
            downbeat_ms=downbeat_ms,
            ruta=ruta,
            trim_start_ms=trim_start_ms,
            trim_end_ms=trim_end_ms
        )
        cues_acustico = AudioProcessorService.calcular_8_hot_cues_acusticos(
            ruta=ruta,
            duration_ms=duration_ms,
            bpm=bpm,
            downbeat_ms=downbeat_ms,
            trim_start_ms=trim_start_ms,
            trim_end_ms=trim_end_ms
        ) if (ruta and os.path.exists(ruta)) else AudioProcessorService.generar_hot_cues_estandar_performance(
            duration_ms=duration_ms,
            bpm=bpm,
            downbeat_ms=downbeat_ms
        )

        return {
            "status": "ok",
            "cues_estandar": cues_estandar,
            "cues_acustico": cues_acustico,
            "explicacion": {
                "estandar": {
                    "titulo": "Estándar (Anclajes Fijos / Fraseo de Club)",
                    "descripcion": "Diseñado para mezcla en cabina y saltos dinámicos (Slam Mix). Asigna Hot Cues en anclajes métricos de frase (16 y 32 compases) cuantizados al Beatgrid (Intro, Hi-Hats, Bassline, Breaks, Drops y Outro) con distribución homogénea de hasta 8 pads y sin apiñamientos.",
                    "enfoque": "Cabina DJ, saltos rápidos (slam mixing), transiciones predecibles."
                },
                "acustico": {
                    "titulo": "Acústico (Sub-Bass + Transients)",
                    "descripcion": "Diseñado para sets progresivos y deconstrucción tímbrica. Detecta la evolución de la señal acústica (bombos, platos, bajadas y subidas de subgraves). Si la pista no presenta suficientes eventos, se reservan pads vacíos para evitar falsos marcadores en el fadeout.",
                    "enfoque": "Mezclas largas progresivas, capas de instrumentación, sets de club envolventes."
                }
            }
        }

    @staticmethod
    def generar_serato_markers2(duration_ms: int = 300000, bpm: float = 128.0, cues: list = None, downbeat_ms: int = 0) -> bytes:
        """Construye el bloque binario base64 compatible con Serato Markers2 (Pads 1-8 Numark/Pioneer).
        Estructura oficial:
        - Cabecera binaria (2 bytes): \\x01\\x01
        - Bloque COLOR (RGB cian oficial #06b6d4)
        - Bloque BPMLOCK (1 byte = 1 bloqueado para blindar BeatGrid frente a sobreescritura de Serato)
        - Bloques CUE (13 bytes base + nombre con terminación null):
            Offset 00: \\x00 (padding)
            Offset 01: cid (uint8, 0..7)
            Offset 02..05: pos_ms (uint32 BE)
            Offset 06: \\x00
            Offset 07..09: RGB (3 bytes)
            Offset 10..11: \\x00\\x00 (padding)
            Offset 12+: nombre UTF-8 terminado en \\x00
        - Cierre (1 byte): \\x00
        """
        out = bytearray(b"\x01\x01")
        # Color del track en Serato (Cian #06b6d4)
        out.extend(b"COLOR\x00" + struct.pack(">I", 4) + b"\x00\x06\xb6\xd4")
        # BPMLOCK: 1 (bloqueado para blindar BeatGrid frente al motor auto-analizador de Serato)
        out.extend(b"BPMLOCK\x00" + struct.pack(">I", 1) + b"\x01")

        if not cues or len(cues) == 0:
            active_cues = AudioProcessorService.calcular_8_hot_cues_fraseo(
                duration_ms=duration_ms,
                bpm=bpm,
                downbeat_ms=downbeat_ms
            )
        else:
            active_cues = cues

        for i, c in enumerate(active_cues[:8]):
            cid = i # Serato pad ID: 0..7
            if "pos_ms" in c:
                pos_ms = int(c["pos_ms"])
            elif "time" in c and ":" in str(c["time"]):
                try:
                    parts = str(c["time"]).split(":")
                    m = int(parts[0])
                    s = float(parts[1])
                    pos_ms = int((m * 60 + s) * 1000)
                except Exception:
                    pos_ms = int(duration_ms * c.get("pct", i * 0.12))
            else:
                pct = float(c.get("pct", (i * 0.12) + (0.01 if i == 0 else 0.0)))
                pos_ms = int(duration_ms * pct)
                if i == 0 and downbeat_ms > 0:
                    pos_ms = int(downbeat_ms)

            cname = str(c.get("name", f"Cue {i + 1}")).encode("utf-8") + b"\x00"
            rgb = c.get("rgb")
            if not rgb and isinstance(c.get("color"), str) and c.get("color").startswith("#"):
                try:
                    h = c.get("color").lstrip("#")
                    if len(h) == 6:
                        rgb = tuple(int(h[x:x+2], 16) for x in (0, 2, 4))
                except Exception:
                    pass
            if not rgb:
                rgb = (6, 182, 212)
            elif isinstance(rgb, str) and rgb.startswith("#"):
                try:
                    h = rgb.lstrip("#")
                    if len(h) == 6:
                        rgb = tuple(int(h[x:x+2], 16) for x in (0, 2, 4))
                    else:
                        rgb = (6, 182, 212)
                except Exception:
                    rgb = (6, 182, 212)

            # Estructura binaria canónica CUE Serato Markers2 (Offset 00: 0x00, Offset 01: cid, Offset 02..05: pos_ms BE)
            cdata = bytearray()
            cdata.append(0x00) # Offset 00
            cdata.append(cid & 0xFF) # Offset 01: Cue Index
            cdata.extend(struct.pack(">I", max(0, pos_ms))) # Offset 02..05: Posición ms (uint32 BE)
            cdata.append(0x00) # Offset 06
            cdata.extend(bytes([rgb[0], rgb[1], rgb[2]])) # Offset 07..09: RGB
            cdata.extend(b"\x00\x00") # Offset 10..11: Padding
            cdata.extend(cname) # Offset 12: Nombre UTF-8 null-terminated

            out.extend(b"CUE\x00" + struct.pack(">I", len(cdata)) + cdata)

        # Cierre canónico Serato Markers2: un byte null (0x00)
        out.append(0x00)
        return base64.b64encode(bytes(out))

    @staticmethod
    def generar_serato_markers_v1(cues: list = None, duration_ms: int = 300000) -> bytes:
        """Construye el bloque binario oficial compatible con Serato Markers_ (Legacy v1, 14 entradas).
        Permite compatibilidad total con versiones antiguas de Serato DJ / Scratch Live."""
        out = bytearray()
        out.extend(b"\x02\x05") # Magic header
        out.extend(struct.pack(">I", 14)) # 14 entries (5 cues + 9 loops)

        def to_serato32(val: int) -> bytes:
            a = (val >> 16) & 0xFF
            b = (val >> 8) & 0xFF
            c = val & 0xFF
            z = c & 0x7F
            y = ((c >> 7) | (b << 1)) & 0x7F
            x = ((b >> 6) | (a << 2)) & 0x7F
            w = (a >> 5) & 0x7F
            return bytes([w, x, y, z])

        active_cues = cues or []
        for i in range(5):
            if i < len(active_cues) and active_cues[i]:
                c = active_cues[i]
                pos_ms = int(c.get("pos_ms", 0))
                rgb = c.get("rgb") or (6, 182, 212)
                if isinstance(rgb, str) and rgb.startswith("#"):
                    try:
                        h = rgb.lstrip("#")
                        rgb = tuple(int(h[x:x+2], 16) for x in (0, 2, 4))
                    except Exception:
                        rgb = (6, 182, 212)
                rgb_int = (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]
                entry = bytearray()
                entry.append(0x00) # Start set: True (0x00)
                entry.extend(to_serato32(pos_ms)) # Start pos ms (4 bytes serato32)
                entry.append(0x7F) # End set: False
                entry.extend(b"\x7F\x7F\x7F\x7F") # End pos: None
                entry.extend(b"\x00\x7F\x7F\x7F\x7F\x7F") # 6 bytes
                entry.extend(to_serato32(rgb_int)) # Color serato32
                entry.append(0x01) # Type: Cue (0x01)
                entry.append(0x00) # Locked: False
                out.extend(entry)
            else:
                entry = bytearray(b"\x7F" * 22)
                entry[10] = 0x00
                entry[16:20] = b"\x00\x00\x00\x00"
                entry[20] = 0x01
                entry[21] = 0x00
                out.extend(entry)

        # 9 Loops vacíos
        for _ in range(9):
            entry = bytearray(b"\x7F" * 22)
            entry[10] = 0x00
            entry[16:20] = b"\x00\x00\x00\x00"
            entry[20] = 0x03 # Type Loop
            entry[21] = 0x00
            out.extend(entry)

        out.extend(b"\x07\x7F\x7F\x7F") # Footer
        return bytes(out)

    @staticmethod
    def empaquetar_geob_serato_markers2(serato_b64: bytes) -> bytes:
        """Envuelve la carga base64 en la cabecera canónica de Serato Markers2 (\\x01\\x01 + base64 con saltos cada 72 bytes)
        y rellena con null bytes hasta alcanzar el mínimo canónico de 470 bytes requerido por Serato DJ Pro."""
        b64_str = serato_b64.decode("ascii") if isinstance(serato_b64, bytes) else str(serato_b64)
        # Inserción de salto de línea \n cada 72 caracteres según especificación oficial de Serato
        b64_lines = "\n".join(b64_str[i:i+72] for i in range(0, len(b64_str), 72))
        geob_data = b"\x01\x01" + b64_lines.encode("ascii")
        if len(geob_data) < 470:
            geob_data = geob_data.ljust(470, b"\x00")
        return geob_data

    @staticmethod
    def serializar_serato_beatgrid(bpm: float = 128.0, downbeat_ms: float = 0.0) -> bytes:
        """Serializa el bloque binario oficial Serato BeatGrid (GEOB:Serato BeatGrid).
        Estructura estándar Serato DJ Pro:
        - Header (6 bytes): \x01\x00 + uint32 BE (conteo de marcadores = 1)
        - Marcador terminal (8 bytes): float32 BE (posición segundos) + float32 BE (BPM)
        - Footer (1 byte): \x00
        """
        try:
            bpm_val = float(bpm) if bpm and float(bpm) > 20.0 else 128.0
        except Exception:
            bpm_val = 128.0
        try:
            pos_sec = max(0.0, float(downbeat_ms) / 1000.0)
        except Exception:
            pos_sec = 0.0

        header = b"\x01\x00" + struct.pack(">I", 1)
        marker = struct.pack(">ff", pos_sec, bpm_val)
        footer = b"\x00"
        return header + marker + footer

    @staticmethod
    def serializar_serato_tempo_map(bpm: float = 128.0, downbeat_ms: float = 0.0) -> bytes:
        """Serializa el bloque binario oficial Serato Tempo Map (GEOB:Serato Tempo Map).
        Estructura estándar Serato DJ Pro 2.5+ / 3.x / 5.x (49 bytes):
        - Versión (2 bytes): \x02\x00 (uint16 BE = 512)
        - Conteo segmentos (2 bytes): \x00\x01 (uint16 BE = 1)
        - Downbeat posición en segundos (8 bytes): double BE
        - Segment ID (4 bytes): uint32 BE = 1
        - Reservado (8 bytes): uint64 BE = 0
        - BPM exacto de reproducción (8 bytes): double BE
        - Métrica compás (8 bytes): double BE = 0.25 (4/4)
        - Tail (9 bytes): \x01\x00\x00\x00\x00\x00\x00\x00\x00
        """
        try:
            bpm_val = float(bpm) if bpm and float(bpm) > 20.0 else 128.0
        except Exception:
            bpm_val = 128.0
        try:
            pos_sec = max(0.0, float(downbeat_ms) / 1000.0)
        except Exception:
            pos_sec = 0.0

        payload = struct.pack(
            ">HHdIQdd",
            512,
            1,
            pos_sec,
            1,
            0,
            bpm_val,
            0.25
        ) + b"\x01\x00\x00\x00\x00\x00\x00\x00\x00"
        return payload

    @staticmethod
    def procesar_caratula_cuadrada(cover_source, max_dim: int = 600) -> bytes:
        """Descarga o abre una carátula, la recorta a proporción 1:1 cuadrada centrada
        y la reescala a max_dim x max_dim en formato JPEG optimizado para hardware DJ."""
        if not cover_source:
            return b""
        try:
            from PIL import Image
            import io
            import base64
            import urllib.request

            img = None
            if isinstance(cover_source, bytes):
                img = Image.open(io.BytesIO(cover_source))
            elif isinstance(cover_source, str):
                cover_str = cover_source.strip()
                if cover_str.startswith("data:image"):
                    b64_data = cover_str.split(",", 1)[-1]
                    raw_bytes = base64.b64decode(b64_data)
                    img = Image.open(io.BytesIO(raw_bytes))
                elif cover_str.startswith("http://") or cover_str.startswith("https://"):
                    import ssl
                    ctx = ssl.create_default_context()
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                    req = urllib.request.Request(
                        cover_str,
                        headers={"User-Agent": "Mozilla/5.0 (BeatWave Pro)"}
                    )
                    with urllib.request.urlopen(req, context=ctx, timeout=5) as resp:
                        raw_bytes = resp.read()
                        img = Image.open(io.BytesIO(raw_bytes))
                elif os.path.exists(cover_str):
                    img = Image.open(cover_str)

            if img is None:
                return b""

            if img.mode != "RGB":
                img = img.convert("RGB")

            w, h = img.size
            if w != h:
                min_dim = min(w, h)
                left = (w - min_dim) // 2
                top = (h - min_dim) // 2
                img = img.crop((left, top, left + min_dim, top + min_dim))

            resample_filter = getattr(Image, "Resampling", Image).LANCZOS
            img = img.resize((max_dim, max_dim), resample=resample_filter)

            out_buf = io.BytesIO()
            img.save(out_buf, format="JPEG", quality=92, optimize=True, progressive=False)
            return out_buf.getvalue()
        except Exception as e:
            print(f"[ARTWORK WARN] No se pudo procesar carátula con PIL: {e}")
            if isinstance(cover_source, bytes) and len(cover_source) > 50:
                return cover_source
            elif isinstance(cover_source, str) and os.path.exists(cover_source):
                try:
                    with open(cover_source, "rb") as f:
                        return f.read()
                except Exception:
                    pass
            return b""

    @staticmethod
    def tiene_caratula(ruta: str) -> bool:
        """Determina de forma ultrarrápida si el archivo contiene carátula incrustada o en su carpeta."""
        if not ruta or not os.path.exists(ruta):
            return False
        real_fmt = AudioProcessorService.detectar_formato_audio(ruta)
        try:
            if real_fmt == "flac":
                try:
                    f = FLAC(ruta)
                    if f.pictures and len(f.pictures) > 0:
                        return True
                except Exception:
                    pass
            elif real_fmt in ("mp3", "aiff", "aif", "wav"):
                try:
                    id3 = ID3(ruta)
                    if id3.getall("APIC"):
                        return True
                except Exception:
                    pass
            elif real_fmt in ("m4a", "aac", "mp4"):
                try:
                    m = MP4(ruta)
                    if m.tags and "covr" in m.tags and m.tags["covr"]:
                        return True
                except Exception:
                    pass
            else:
                m = MutagenFile(ruta)
                if m:
                    if hasattr(m, "pictures") and m.pictures:
                        return True
                    if hasattr(m, "tags") and m.tags:
                        for tag in m.tags.values():
                            if getattr(tag, "FrameID", None) == "APIC":
                                return True
        except Exception:
            pass

        # Chequeo en carpeta
        directorio = os.path.dirname(ruta)
        if directorio and os.path.exists(directorio):
            for cand in ("cover.jpg", "folder.jpg", "front.jpg", "cover.png", "folder.png", "album.jpg"):
                if os.path.exists(os.path.join(directorio, cand)):
                    return True
        return False

    @staticmethod
    def resolver_caratula_local_o_remota(ruta: str, artist: str = "", title: str = "") -> str:
        """Busca carátula de alta resolución en la carpeta local o vía API de iTunes si la pista no tiene carátula."""
        if not ruta:
            return ""
        directorio = os.path.dirname(ruta)
        if directorio and os.path.exists(directorio):
            candidatos = [
                "cover.jpg", "cover.png", "cover.jpeg",
                "folder.jpg", "folder.png", "album.jpg",
                "front.jpg", "front.png"
            ]
            for cand in candidatos:
                c_path = os.path.join(directorio, cand)
                if os.path.exists(c_path):
                    return c_path

        if artist and title and artist != "Desconocido":
            try:
                import urllib.parse
                import urllib.request
                import json
                import ssl
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                q = urllib.parse.quote(f"{artist} {title}")
                url = f"https://itunes.apple.com/search?term={q}&entity=song&limit=1"
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (BeatWave Pro)"})
                with urllib.request.urlopen(req, context=ctx, timeout=4) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    results = data.get("results", [])
                    if results and results[0].get("artworkUrl100"):
                        return results[0]["artworkUrl100"].replace("100x100bb", "600x600bb")
            except Exception as e:
                print(f"[ARTWORK SEARCH WARN] {e}")

        return ""

    @staticmethod
    def escribir_metadatos_pro(ruta: str, meta_track: dict, cover_url: str = None, modo_serato: bool = False, modo_rapido: bool = False) -> bool:
        """Inyecta metadatos profesionales para DJs (BPM exacto, Camelot TKEY, Comentario Táctico COMM,
        Serato Markers2 Cues, Serato BeatGrid, Carátula 1:1, ISRC, Género) en archivos FLAC, MP3, AIFF, M4A y WAV.
        Preserva de forma estricta los tags originales del archivo para evitar pérdida de información."""
        if not os.path.exists(ruta) or os.path.getsize(ruta) < 1024:
            return False

        ext = os.path.splitext(ruta)[1].lower()
        real_fmt = AudioProcessorService.detectar_formato_audio(ruta)
        es_rapido = modo_rapido or bool(meta_track.get("modo_rapido")) or bool(meta_track.get("skip_acoustic_bpm"))

        # 0. Lectura previa no destructiva de tags existentes en el contenedor de audio
        existing_tags = {}
        has_existing_cover = False
        try:
            if real_fmt == "flac":
                _f_check = FLAC(ruta)
                has_existing_cover = bool(_f_check.pictures and len(_f_check.pictures) > 0)
                for _k, _v in _f_check.items():
                    if _v and len(_v) > 0:
                        existing_tags[_k.upper()] = str(_v[0])
            elif real_fmt in ("mp3", "aiff", "aif"):
                from mutagen.id3 import ID3
                try:
                    _id3_check = ID3(ruta)
                    has_existing_cover = any(k.startswith("APIC") for k in _id3_check.keys())
                    for frame_key, frame_obj in _id3_check.items():
                        fk_up = frame_key.upper()
                        if hasattr(frame_obj, "text") and frame_obj.text:
                            existing_tags[fk_up] = str(frame_obj.text[0])
                            if "TXXX:" in fk_up:
                                existing_tags[fk_up.split("TXXX:", 1)[1]] = str(frame_obj.text[0])
                        elif hasattr(frame_obj, "desc") and hasattr(frame_obj, "text"):
                            existing_tags[str(frame_obj.desc).upper()] = str(frame_obj.text[0]) if frame_obj.text else ""
                except Exception:
                    pass
        except Exception:
            pass

        title = str(meta_track.get("title") or meta_track.get("t") or existing_tags.get("TITLE") or os.path.splitext(os.path.basename(ruta))[0])
        artist = str(meta_track.get("artist") or meta_track.get("a") or existing_tags.get("ARTIST") or "Desconocido")
        
        album_in = str(meta_track.get("album") or "")
        album_existing = existing_tags.get("ALBUM") or ""

        bpm_val = meta_track.get("bpm") or meta_track.get("b") or existing_tags.get("BPM") or existing_tags.get("TBPM") or "128.00"
        try:
            bpm_float = float(str(bpm_val).replace(",", "."))
        except Exception:
            bpm_float = 128.0

        # Verificación acústica estricta de BPM: Solo cuando no es guardado rápido y se solicita verificación explícita
        if not es_rapido and meta_track.get("verificar_acustica"):
            bpm_acustico_real = AudioProcessorService.calcular_bpm_acustico_exacto(ruta, bpm_hint=bpm_float)
            if abs(bpm_acustico_real - bpm_float) > 0.8:
                print(f"[TEMPO CORRECCIÓN] '{os.path.basename(ruta)}': BPM tag ({bpm_float:.2f}) discrepante con tempo acústico real ({bpm_acustico_real:.2f}). Corrigiendo a {bpm_acustico_real:.2f}.")
                bpm_float = bpm_acustico_real
                meta_track["recalcular_grid"] = True

        bpm_str = f"{bpm_float:.2f}"

        explicit_key_in = meta_track.get("key") or meta_track.get("k")
        raw_key = explicit_key_in or existing_tags.get("KEY") or existing_tags.get("INITIALKEY") or existing_tags.get("TKEY") or ""
        key_camelot = AudioProcessorService.normalizar_key(raw_key) if raw_key else ""
        if key_camelot in ("--", "NONE", "NULL"):
            key_camelot = ""
        initial_key_val = str(
            meta_track.get("initialkey")
            or (key_camelot if explicit_key_in else existing_tags.get("INITIALKEY"))
            or key_camelot
        ).strip()
        comment = str(meta_track.get("comment") or existing_tags.get("COMMENT") or existing_tags.get("COMM") or "")
        explicit_genre_in = meta_track.get("genre")
        raw_genre = str(explicit_genre_in or existing_tags.get("GENRE") or existing_tags.get("TCON") or meta_track.get("mood") or "Desconocido").strip()
        if explicit_genre_in is not None:
            subgenre_val = str(meta_track.get("subgenre") or "").strip()
            if subgenre_val.lower() in ("desconocido", "none", "null"):
                subgenre_val = ""
        else:
            subgenre_val = str(meta_track.get("subgenre") or existing_tags.get("SUBGENRE") or "").strip()
        if not raw_genre or raw_genre == "Desconocido":
            if not es_rapido and not meta_track.get("skip_online_lookup"):
                try:
                    from services.discogs_service import DiscogsService
                    resolved_g, resolved_sub = DiscogsService.resolver_genero_disco(
                        artist=artist,
                        title=title,
                        raw_genre=raw_genre,
                        raw_subgenre=subgenre_val,
                        bpm=bpm_float
                    )
                    genre_val = resolved_g
                    subgenre_val = resolved_sub
                except Exception:
                    genre_val = "Desconocido"
                    subgenre_val = "Desconocido"
            else:
                genre_val = "Desconocido"
                subgenre_val = "Desconocido"
            genre_full = f"{genre_val} / {subgenre_val}" if subgenre_val and subgenre_val != "Desconocido" and subgenre_val != genre_val else genre_val
        elif subgenre_val and subgenre_val != "Desconocido" and subgenre_val.lower() not in raw_genre.lower() and "/" not in raw_genre:
            genre_val = raw_genre
            genre_full = f"{raw_genre} / {subgenre_val}"
        else:
            genre_val = raw_genre
            genre_full = raw_genre
        isrc = str(meta_track.get("isrc") or existing_tags.get("ISRC") or existing_tags.get("TSRC") or "")

        # Cálculo de duración en milisegundos para sincronización de Cues
        dur_str = str(meta_track.get("duration") or "05:00")
        dur_ms = 300000
        if ":" in dur_str:
            try:
                parts = dur_str.split(":")
                dur_ms = int((int(parts[0]) * 60 + float(parts[1])) * 1000)
            except Exception:
                pass

        def _first_present_float(*vals):
            for v in vals:
                if v is not None and str(v).strip() != "":
                    try:
                        return float(v)
                    except (TypeError, ValueError):
                        pass
            return None

        downbeat_raw = _first_present_float(
            meta_track.get("first_downbeat_ms"),
            meta_track.get("downbeat_ms"),
            existing_tags.get("FIRST_DOWNBEAT_MS"),
        )
        trim_raw = _first_present_float(
            meta_track.get("trim_start_ms"),
            existing_tags.get("TRIM_START_MS"),
        )
        trim_end_raw = _first_present_float(
            meta_track.get("trim_end_ms"),
            existing_tags.get("TRIM_END_MS"),
        )
        downbeat_ms = downbeat_raw if downbeat_raw is not None else 0.0
        trim_ms = trim_raw if trim_raw is not None else 0.0
        trim_end_ms = trim_end_raw if trim_end_raw is not None else 0.0

        # Recalcular grid/downbeat si falta downbeat real o si se solicita recalibración
        bpm_previo = _first_present_float(meta_track.get("bpm_previo"), meta_track.get("old_bpm")) or 0.0
        bpm_cambio = (bpm_previo > 20.0 and abs(bpm_previo - bpm_float) > 0.05)
        recalcular = (meta_track.get("recalcular_grid") or meta_track.get("verificar_beatgrid") or bpm_cambio) and not es_rapido
        if not es_rapido and (downbeat_raw is None or downbeat_ms < 0.0 or recalcular):
            try:
                t_start, d_down, t_end = AudioProcessorService.detectar_trim_y_downbeat(ruta, bpm=bpm_float, incluir_cola=True)
                trim_ms = t_start
                downbeat_ms = d_down
                trim_end_ms = t_end
                meta_track["trim_start_ms"] = trim_ms
                meta_track["first_downbeat_ms"] = downbeat_ms
                meta_track["trim_end_ms"] = trim_end_ms
            except Exception:
                pass

        dance_raw = meta_track.get("danceability") or meta_track.get("dance") or meta_track.get("d") or existing_tags.get("DANCEABILITY") or 85
        try:
            dance_val = int(re.sub(r"[^\d]", "", str(dance_raw)) or "85")
        except Exception:
            dance_val = 85

        energy_raw = meta_track.get("energy") or meta_track.get("energia") or meta_track.get("e") or existing_tags.get("ENERGY") or 80
        try:
            energy_val = int(re.sub(r"[^\d]", "", str(energy_raw)) or "80")
        except Exception:
            energy_val = 80

        mood_val = str(meta_track.get("mood") or existing_tags.get("MOOD") or existing_tags.get("GROUPING") or "Peak Time").strip()
        raw_cues = meta_track.get("cues") or []
        cues_list = [c for c in raw_cues if c and not c.get("is_empty") and (c.get("pos_ms") is not None or c.get("time") or c.get("pct") is not None)] if raw_cues else []
        if (not cues_list or meta_track.get("recalcular_grid") or meta_track.get("recalcular_cues")) and not meta_track.get("skip_cues"):
            modo_cues = str(meta_track.get("modo_cues") or meta_track.get("cues_mode") or "estandar").lower()
            if modo_cues in ("acustico", "acoustic", "sub_bass"):
                cues_list = AudioProcessorService.calcular_8_hot_cues_fraseo(
                    duration_ms=dur_ms,
                    bpm=bpm_float,
                    downbeat_ms=int(downbeat_ms),
                    ruta=ruta,
                    trim_start_ms=int(trim_ms),
                    trim_end_ms=int(trim_end_ms)
                )
            else:
                cues_list = AudioProcessorService.generar_hot_cues_estandar_performance(
                    duration_ms=dur_ms,
                    bpm=bpm_float,
                    downbeat_ms=int(downbeat_ms),
                    ruta=ruta,
                    trim_start_ms=int(trim_ms),
                    trim_end_ms=int(trim_end_ms)
                )
        es_serato = modo_serato or bool(meta_track.get("modo_serato")) or bool(meta_track.get("export_serato"))

        # 1. Agrupamiento (Grouping): Solo el Mood
        grouping_val = str(meta_track.get("grouping") or existing_tags.get("GROUPING") or mood_val).strip()

        # 2. Etiqueta (Label): La Energía
        label_val = str(meta_track.get("label") or existing_tags.get("LABEL") or f"⚡{energy_val}%").strip()

        # 3. Remixer: La Danceability
        if es_serato or not (meta_track.get("remixer") or existing_tags.get("REMIXER")):
            remixer_val = str(meta_track.get("remixer") or existing_tags.get("REMIXER") or f"🕺{dance_val}%").strip()
        else:
            remixer_val = str(meta_track.get("remixer") or existing_tags.get("REMIXER") or meta_track.get("version") or "").strip()

        # 4. Álbum: Conservar el álbum existente si ya fue generado o existe; si no, calcular armónico táctico
        from services.mood_intelligence_service import MoodIntelligenceService
        sub_display = str(
            subgenre_val or
            meta_track.get("mood_subtag") or
            meta_track.get("subtag") or
            (f"{mood_val} / {genre_val}" if genre_val and genre_val != mood_val else f"{mood_val} / Driving")
        ).strip()

        tactical_album = MoodIntelligenceService.generar_album_tactico_serato(
            bpm=bpm_float,
            key=key_camelot,
            mood=mood_val,
            subtag=sub_display,
            subgenre=sub_display,
            energy=energy_val,
            lang="es"
        )

        if album_in and album_in not in ("CleanDJmix PRO", ""):
            album_val = album_in
        elif album_existing and album_existing not in ("CleanDJmix PRO", ""):
            album_val = album_existing
        else:
            album_val = tactical_album

        # 5. Comentario: Conservar comentario existente si ya existe
        raw_cmt = str(comment).strip()
        if raw_cmt and (raw_cmt.startswith("Estructura:") or not any(x in raw_cmt for x in ("BPM", "Mix Armónico", "Harmonic Mix")) and not raw_cmt.startswith("[")):
            tactical_comment = raw_cmt
        elif not raw_cmt or raw_cmt.startswith("["):
            tactical_comment = MoodIntelligenceService.generar_comentario_tactico(
                bpm=bpm_float,
                key=key_camelot,
                mood=mood_val,
                subtag=sub_display,
                energy=energy_val,
                cues=cues_list,
                first_downbeat_ms=downbeat_ms,
                lang="es"
            )
        else:
            tactical_comment = raw_cmt

        # 6. Compositor / Rol acústico: Preservar el rol acústico existente ('Bass Driver', etc.)
        composer_val = str(meta_track.get("composer") or existing_tags.get("COMPOSER") or existing_tags.get("TCOM") or meta_track.get("acoustic_role") or "Bass Driver").strip()
        year_raw = str(meta_track.get("year") or meta_track.get("y") or meta_track.get("date") or existing_tags.get("DATE") or existing_tags.get("YEAR") or "").strip()
        year_match = re.search(r'\b(19\d\d|20\d\d)\b', year_raw)
        year_str = year_match.group(1) if year_match else ""

        # Serato Markers2 (GEOB binario oficial + base64)
        serato_b64 = AudioProcessorService.generar_serato_markers2(
            duration_ms=dur_ms,
            bpm=bpm_float,
            cues=cues_list,
            downbeat_ms=downbeat_ms
        )
        serato_markers2_geob = AudioProcessorService.empaquetar_geob_serato_markers2(serato_b64)

        # Serato Markers_ (Legacy v1 binario para compatibilidad universal)
        serato_markers_v1_bin = AudioProcessorService.generar_serato_markers_v1(
            cues=cues_list,
            duration_ms=dur_ms
        )

        # Serato BeatGrid binario oficial
        serato_beatgrid_bin = AudioProcessorService.serializar_serato_beatgrid(
            bpm=bpm_float,
            downbeat_ms=downbeat_ms
        )

        # Serato Autotags binario oficial
        autotags_data = b"\x01\x01" + f"{bpm_str}\x00-3.000\x000.000\x00".encode("ascii")

        # Serato Tempo Map binario oficial (Serato DJ Pro 2.5+ / 3.x / 5.x)
        serato_tempo_map_bin = AudioProcessorService.serializar_serato_tempo_map(
            bpm=bpm_float,
            downbeat_ms=downbeat_ms
        )
        serato_analysis_flags_bin = b"\x00\x00\x00\x00\x00\x00\x00\xe1"

        # Payloads empaquetados para contenedores FLAC y MP4 según especificación oficial Serato
        flac_markers2_payload = b"application/octet-stream\x00\x00Serato Markers2\x00" + serato_markers2_geob
        flac_markers2_b64 = base64.b64encode(flac_markers2_payload).decode("ascii").rstrip("=")
        flac_markers2_str = "\n".join(flac_markers2_b64[i:i+72] for i in range(0, len(flac_markers2_b64), 72)) + "\n"

        flac_markers1_payload = b"application/octet-stream\x00\x00Serato Markers_\x00" + serato_markers_v1_bin
        flac_markers1_b64 = base64.b64encode(flac_markers1_payload).decode("ascii").rstrip("=")
        flac_markers1_str = "\n".join(flac_markers1_b64[i:i+72] for i in range(0, len(flac_markers1_b64), 72)) + "\n"

        flac_beatgrid_payload = b"application/octet-stream\x00\x00Serato BeatGrid\x00" + serato_beatgrid_bin
        flac_beatgrid_b64 = base64.b64encode(flac_beatgrid_payload).decode("ascii").rstrip("=")
        flac_beatgrid_str = "\n".join(flac_beatgrid_b64[i:i+72] for i in range(0, len(flac_beatgrid_b64), 72)) + "\n"

        flac_tempo_map_payload = b"application/octet-stream\x00\x00Serato Tempo Map\x00" + serato_tempo_map_bin
        flac_tempo_map_b64 = base64.b64encode(flac_tempo_map_payload).decode("ascii").rstrip("=")
        flac_tempo_map_str = "\n".join(flac_tempo_map_b64[i:i+72] for i in range(0, len(flac_tempo_map_b64), 72)) + "\n"

        flac_analysis_payload = b"application/octet-stream\x00\x00Serato Analysis\x00" + serato_analysis_flags_bin
        flac_analysis_b64 = base64.b64encode(flac_analysis_payload).decode("ascii").rstrip("=")
        flac_analysis_str = "\n".join(flac_analysis_b64[i:i+72] for i in range(0, len(flac_analysis_b64), 72)) + "\n"

        flac_autotags_payload = b"application/octet-stream\x00\x00Serato Autotags\x00" + autotags_data
        flac_autotags_b64 = base64.b64encode(flac_autotags_payload).decode("ascii").rstrip("=")
        flac_autotags_str = "\n".join(flac_autotags_b64[i:i+72] for i in range(0, len(flac_autotags_b64), 72)) + "\n"

        cover_source = cover_url or meta_track.get("cover") or meta_track.get("cover_url") or meta_track.get("image_url")
        if meta_track.get("skip_cover"):
            cover_source = None
        elif not cover_source and not has_existing_cover and not es_rapido and not meta_track.get("skip_remote_covers"):
            cover_source = AudioProcessorService.resolver_caratula_local_o_remota(ruta, artist, title)
        cover_bytes = AudioProcessorService.procesar_caratula_cuadrada(cover_source) if (cover_source and not meta_track.get("skip_cover")) else b""

        real_fmt = AudioProcessorService.detectar_formato_audio(ruta)
        file_ext = ext.replace(".", "").lower()
        if file_ext and real_fmt and file_ext != real_fmt and not (file_ext in ("aif", "aiff") and real_fmt in ("aif", "aiff")):
            print(f"[AUDITORÍA AUDIO] Discrepancia de contenedor en '{os.path.basename(ruta)}': extensión .{file_ext} pero formato real '{real_fmt.upper()}'. Inyectando tags nativos {real_fmt.upper()}.")

        try:
            if real_fmt == "flac":
                try:
                    audio = FLAC(ruta)
                except (FLACNoHeaderError, Exception) as flac_err:
                    # Fallback si el parser FLAC falla por cabecera id3 o ftyp discrepante
                    with open(ruta, "rb") as f_head:
                        h = f_head.read(32)
                    if h.startswith(b"ID3") or (len(h) >= 2 and h[0] == 0xFF):
                        real_fmt = "mp3"
                    elif b"ftyp" in h or b"moov" in h:
                        real_fmt = "m4a"
                    else:
                        print(f"[META ERROR] Cabecera FLAC no válida en: {ruta} ({flac_err})")
                        return False

            if real_fmt == "flac":
                audio = FLAC(ruta)
                audio["TITLE"] = [title]
                audio["ARTIST"] = [artist]
                audio["ALBUM"] = [album_val]
                audio["BPM"] = [bpm_str]
                if key_camelot:
                    audio["INITIALKEY"] = [initial_key_val if initial_key_val else key_camelot]
                    audio["KEY"] = [key_camelot]
                audio["GROUPING"] = [grouping_val]
                audio["LABEL"] = [label_val]
                audio["ORGANIZATION"] = [label_val]
                audio["PUBLISHER"] = [label_val]
                audio["COMMENT"] = [tactical_comment]
                audio["DESCRIPTION"] = [tactical_comment]
                audio["GENRE"] = [genre_full]
                if subgenre_val:
                    audio["SUBGENRE"] = [subgenre_val]
                elif explicit_genre_in is not None and "SUBGENRE" in audio:
                    del audio["SUBGENRE"]
                if remixer_val:
                    audio["REMIXER"] = [remixer_val]
                if composer_val:
                    audio["COMPOSER"] = [composer_val]
                if year_str:
                    audio["DATE"] = [year_str]
                    audio["YEAR"] = [year_str]
                if isrc:
                    audio["ISRC"] = [isrc]
                audio["DANCEABILITY"] = [str(dance_val)]
                audio["ENERGY"] = [str(energy_val)]
                audio["MOOD"] = [mood_val]
                audio["SERATO_PLAYLIST"] = [mood_val]
                if trim_ms >= 0.0:
                    audio["TRIM_START_MS"] = [f"{trim_ms:.1f}"]
                if trim_end_ms > 0:
                    audio["TRIM_END_MS"] = [f"{trim_end_ms:.1f}"]
                if downbeat_ms >= 0.0:
                    audio["FIRST_DOWNBEAT_MS"] = [f"{downbeat_ms:.1f}"]

                # Metadatos nativos Serato DJ en VORBIS_COMMENT canónico (especificación oficial Serato DJ Pro)
                if not meta_track.get("skip_cues"):
                    audio["SERATO_MARKERS_V2"] = [flac_markers2_str]
                    audio["SERATO_BEATGRID"] = [flac_beatgrid_str]
                    audio["SERATO_ANALYSIS"] = [flac_analysis_str]
                    audio["SERATO_AUTOGAIN"] = [flac_autotags_str]

                # Eliminar tags obsoletos o no conformes que confunden a Serato en contenedores FLAC
                for obsolete_key in ["SERATO_MARKERS", "SERATO_ANALYSIS_FLAGS", "SERATO_TEMPO_MAP"]:
                    if obsolete_key in audio:
                        del audio[obsolete_key]

                if cover_bytes:
                    try:
                        pic = Picture()
                        pic.type = 3
                        pic.mime = "image/jpeg"
                        pic.desc = "Front Cover"
                        pic.width = 600
                        pic.height = 600
                        pic.depth = 24
                        pic.data = cover_bytes
                        audio.clear_pictures()
                        audio.add_picture(pic)
                    except Exception as p_err:
                        print(f"[ARTWORK WARN] Fallo incrustando carátula FLAC: {p_err}")

                audio.save()
                return True

            elif real_fmt == "mp3":
                try:
                    id3 = ID3(ruta)
                except ID3NoHeaderError:
                    id3 = ID3()

                # ID3v2.3 (estándar nativo Serato DJ Pro / CDJ Pioneer)
                # encoding=1 (UTF-16 con BOM) requerido para compatibilidad absoluta en Serato
                id3.add(TIT2(encoding=1, text=[title]))
                id3.add(TPE1(encoding=1, text=[artist]))
                id3.add(TALB(encoding=1, text=[album_val]))
                id3.add(TBPM(encoding=1, text=[bpm_str]))
                if key_camelot:
                    id3.add(TKEY(encoding=1, text=[key_camelot]))
                    id3.add(TXXX(encoding=1, desc="INITIALKEY", text=[initial_key_val if initial_key_val else key_camelot]))
                    id3.add(TXXX(encoding=1, desc="KEY", text=[key_camelot]))

                # Inyección de Grouping (TIT1): Columna visible en Serato DJ Pro solo para Mood
                id3.add(TIT1(encoding=1, text=[grouping_val]))

                # Inyección de Etiqueta (TPUB): Columna visible en Serato DJ Pro para Energía
                id3.add(TPUB(encoding=1, text=[label_val]))
                id3.add(TXXX(encoding=1, desc="LABEL", text=[label_val]))
                id3.add(TXXX(encoding=1, desc="ORGANIZATION", text=[label_val]))

                # Inyección de Remixer (TPE4): Columna visible en Serato DJ Pro para Danceability
                id3.add(TPE4(encoding=1, text=[remixer_val]))

                # Inyección de Comentario Táctico sin BPM ni Tonalidad (Estructura y Ubicación DJ)
                id3.add(COMM(encoding=1, lang="eng", desc="", text=[tactical_comment]))
                id3.add(TCON(encoding=1, text=[genre_full]))
                if subgenre_val:
                    id3.add(TXXX(encoding=1, desc="SUBGENRE", text=[subgenre_val]))
                elif explicit_genre_in is not None:
                    id3.delall("TXXX:SUBGENRE")
                if composer_val:
                    id3.add(TCOM(encoding=1, text=[composer_val]))
                if year_str:
                    id3.add(TYER(encoding=1, text=[year_str]))
                if isrc:
                    id3.add(TSRC(encoding=1, text=[isrc]))

                id3.add(TXXX(encoding=1, desc="DANCEABILITY", text=[str(dance_val)]))
                id3.add(TXXX(encoding=1, desc="ENERGY", text=[str(energy_val)]))
                id3.add(TXXX(encoding=1, desc="MOOD", text=[mood_val]))
                id3.add(TXXX(encoding=1, desc="SERATO_PLAYLIST", text=[mood_val]))

                if trim_ms >= 0.0:
                    id3.add(TXXX(encoding=1, desc="TRIM_START_MS", text=[f"{trim_ms:.1f}"]))
                if trim_end_ms > 0:
                    id3.add(TXXX(encoding=1, desc="TRIM_END_MS", text=[f"{trim_end_ms:.1f}"]))
                if downbeat_ms >= 0.0:
                    id3.add(TXXX(encoding=1, desc="FIRST_DOWNBEAT_MS", text=[f"{downbeat_ms:.1f}"]))

                # Inyección GEOB Serato Markers2 (Moderna con cabecera binaria oficial \x01\x01 y padding)
                if not meta_track.get("skip_cues"):
                    id3.add(GEOB(
                        encoding=0,
                        mime="application/octet-stream",
                        desc="Serato Markers2",
                        data=serato_markers2_geob
                    ))
                    # Inyección GEOB Serato Markers_ (Legacy v1 para compatibilidad histórica)
                    id3.add(GEOB(
                        encoding=0,
                        mime="application/octet-stream",
                        desc="Serato Markers_",
                        data=serato_markers_v1_bin
                    ))
                    # Inyección GEOB Serato BeatGrid
                    id3.add(GEOB(
                        encoding=0,
                        mime="application/octet-stream",
                        desc="Serato BeatGrid",
                        data=serato_beatgrid_bin
                    ))
                    # Inyección GEOB Serato Tempo Map
                    id3.add(GEOB(
                        encoding=0,
                        mime="application/octet-stream",
                        desc="Serato Tempo Map",
                        data=serato_tempo_map_bin
                    ))
                # Inyección GEOB Serato Analysis Flags
                id3.add(GEOB(
                    encoding=0,
                    mime="application/octet-stream",
                    desc="Serato Analysis Flags",
                    data=serato_analysis_flags_bin
                ))
                # Inyección GEOB Serato Autotags
                id3.add(GEOB(
                    encoding=0,
                    mime="application/octet-stream",
                    desc="Serato Autotags",
                    data=autotags_data
                ))

                if cover_bytes:
                    try:
                        id3.delall("APIC")
                        id3.add(APIC(
                            encoding=0,
                            mime="image/jpeg",
                            type=3,
                            desc="Cover",
                            data=cover_bytes
                        ))
                    except Exception as a_err:
                        print(f"[ARTWORK WARN] Fallo incrustando carátula MP3: {a_err}")

                # Guardar siempre como ID3v2.3 para compatibilidad nativa Serato DJ Pro
                id3.save(ruta, v2_version=3)
                return True

            elif real_fmt in ("aiff", "aif", ".aiff", ".aif"):
                audio = AIFF(ruta)
                if audio.tags is None:
                    audio.add_tags()
                tags = audio.tags
                tags.add(TIT2(encoding=1, text=[title]))
                tags.add(TPE1(encoding=1, text=[artist]))
                tags.add(TALB(encoding=1, text=[album_val]))
                tags.add(TBPM(encoding=1, text=[bpm_str]))
                if key_camelot:
                    tags.add(TKEY(encoding=1, text=[key_camelot]))
                    tags.add(TXXX(encoding=1, desc="INITIALKEY", text=[initial_key_val if initial_key_val else key_camelot]))
                    tags.add(TXXX(encoding=1, desc="KEY", text=[key_camelot]))
                tags.add(TIT1(encoding=1, text=[grouping_val]))
                tags.add(TPUB(encoding=1, text=[label_val]))
                tags.add(TXXX(encoding=1, desc="LABEL", text=[label_val]))
                tags.add(TXXX(encoding=1, desc="ORGANIZATION", text=[label_val]))
                tags.add(TPE4(encoding=1, text=[remixer_val]))
                tags.add(COMM(encoding=1, lang="eng", desc="", text=[tactical_comment]))
                tags.add(TCON(encoding=1, text=[genre_full]))
                if subgenre_val:
                    tags.add(TXXX(encoding=1, desc="SUBGENRE", text=[subgenre_val]))
                if composer_val:
                    tags.add(TCOM(encoding=1, text=[composer_val]))
                if year_str:
                    tags.add(TYER(encoding=1, text=[year_str]))
                tags.add(TXXX(encoding=1, desc="DANCEABILITY", text=[str(dance_val)]))
                tags.add(TXXX(encoding=1, desc="ENERGY", text=[str(energy_val)]))
                tags.add(TXXX(encoding=1, desc="MOOD", text=[mood_val]))
                tags.add(TXXX(encoding=1, desc="SERATO_PLAYLIST", text=[mood_val]))
                if trim_ms >= 0.0:
                    tags.add(TXXX(encoding=1, desc="TRIM_START_MS", text=[f"{trim_ms:.1f}"]))
                if downbeat_ms >= 0.0:
                    tags.add(TXXX(encoding=1, desc="FIRST_DOWNBEAT_MS", text=[f"{downbeat_ms:.1f}"]))
                tags.add(GEOB(encoding=0, mime="application/octet-stream", desc="Serato Markers2", data=serato_markers2_geob))
                tags.add(GEOB(encoding=0, mime="application/octet-stream", desc="Serato Markers_", data=serato_markers_v1_bin))
                tags.add(GEOB(encoding=0, mime="application/octet-stream", desc="Serato BeatGrid", data=serato_beatgrid_bin))
                tags.add(GEOB(encoding=0, mime="application/octet-stream", desc="Serato Tempo Map", data=serato_tempo_map_bin))
                tags.add(GEOB(encoding=0, mime="application/octet-stream", desc="Serato Analysis Flags", data=serato_analysis_flags_bin))
                tags.add(GEOB(encoding=0, mime="application/octet-stream", desc="Serato Autotags", data=autotags_data))

                if cover_bytes:
                    try:
                        tags.delall("APIC")
                        tags.add(APIC(
                            encoding=0,
                            mime="image/jpeg",
                            type=3,
                            desc="Cover",
                            data=cover_bytes
                        ))
                    except Exception as a_err:
                        print(f"[ARTWORK WARN] Fallo incrustando carátula AIFF: {a_err}")

                audio.save()
                return True

            elif real_fmt in ("m4a", "aac", "mp4", ".m4a", ".aac"):
                audio = MP4(ruta)
                audio["\xa9nam"] = [title]
                audio["\xa9ART"] = [artist]
                audio["\xa9alb"] = [album_val]
                try:
                    audio["tmpo"] = [int(bpm_float)]
                except Exception:
                    pass
                audio["\xa9cmt"] = [tactical_comment]
                audio["\xa9gen"] = [genre_full]
                audio["\xa9grp"] = [grouping_val]
                audio["----:com.apple.iTunes:LABEL"] = [label_val.encode("utf-8")]
                audio["----:com.apple.iTunes:ORGANIZATION"] = [label_val.encode("utf-8")]
                audio["----:com.apple.iTunes:REMIXER"] = [remixer_val.encode("utf-8")]
                if subgenre_val:
                    audio["----:com.apple.iTunes:SUBGENRE"] = [subgenre_val.encode("utf-8")]
                if key_camelot:
                    audio["----:com.apple.iTunes:initialkey"] = [key_camelot.encode("utf-8")]
                    audio["----:com.apple.iTunes:KEY"] = [key_camelot.encode("utf-8")]
                if composer_val:
                    audio["\xa9wrt"] = [composer_val]
                if year_str:
                    audio["\xa9day"] = [year_str]
                audio["----:com.apple.iTunes:DANCEABILITY"] = [str(dance_val).encode("utf-8")]
                audio["----:com.apple.iTunes:ENERGY"] = [str(energy_val).encode("utf-8")]
                audio["----:com.apple.iTunes:MOOD"] = [mood_val.encode("utf-8")]
                if trim_ms >= 0.0:
                    audio["----:com.apple.iTunes:TRIM_START_MS"] = [f"{trim_ms:.1f}".encode("utf-8")]
                if trim_end_ms > 0:
                    audio["----:com.apple.iTunes:TRIM_END_MS"] = [f"{trim_end_ms:.1f}".encode("utf-8")]
                if downbeat_ms >= 0.0:
                    audio["----:com.apple.iTunes:FIRST_DOWNBEAT_MS"] = [f"{downbeat_ms:.1f}".encode("utf-8")]

                # Inyección oficial de átomos Serato DJ en MP4/M4A
                audio["----:com.serato.dj:markersv2"] = [flac_markers2_str.encode("ascii")]
                audio["----:com.serato.dj:markers"] = [flac_markers1_str.encode("ascii")]
                audio["----:com.serato.dj:beatgrid"] = [flac_beatgrid_b64.encode("ascii")]
                audio["----:com.serato.dj:autgain"] = [flac_autotags_b64.encode("ascii")]

                if cover_bytes:
                    try:
                        audio["covr"] = [MP4Cover(cover_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
                    except Exception as c_err:
                        print(f"[ARTWORK WARN] Fallo incrustando carátula MP4: {c_err}")

                audio.save()
                return True

            else:
                m = MutagenFile(ruta, easy=True)
                if m is not None:
                    m["title"] = str(title)
                    m["artist"] = str(artist)
                    m["album"] = str(album)
                    m["bpm"] = str(bpm_str)
                    m.save()
                    return True
        except Exception as e:
            print(f"[META WARN] Fallo escribiendo tags en {os.path.basename(ruta)}: {e}")
            return False
        return False

    @staticmethod
    def escribir_genero_en_archivo(ruta: str, genre: str, subgenre: str = "") -> bool:
        """Escribe de forma no destructiva solo los tags de Género y Subgénero sin alterar BeatGrids ni Hot Cues."""
        if not ruta or not os.path.exists(ruta):
            return False
        g_clean = str(genre or "").strip()
        s_clean = str(subgenre or "").strip()
        if not g_clean:
            return False
        genre_full = f"{g_clean} / {s_clean}" if s_clean and s_clean != "Desconocido" and s_clean.lower() != g_clean.lower() else g_clean
        real_fmt = AudioProcessorService.detectar_formato_audio(ruta)
        ext = os.path.splitext(ruta)[1].lower()
        fmt = (real_fmt or ext.replace(".", "")).lower()

        try:
            if fmt == "flac":
                audio = FLAC(ruta)
                audio["GENRE"] = [genre_full]
                if s_clean and s_clean != "Desconocido":
                    audio["SUBGENRE"] = [s_clean]
                audio.save()
                return True
            if fmt == "mp3":
                try:
                    id3 = ID3(ruta)
                except Exception:
                    id3 = ID3()
                id3.delall("TCON")
                id3.add(TCON(encoding=1, text=[genre_full]))
                if s_clean and s_clean != "Desconocido":
                    for fr in [f for f in id3.getall("TXXX") if getattr(f, "desc", "") == "SUBGENRE"]:
                        pass
                    id3.setall("TXXX:SUBGENRE", [TXXX(encoding=1, desc="SUBGENRE", text=[s_clean])])
                id3.save(ruta)
                return True
            if fmt in ("aiff", "aif"):
                audio = AIFF(ruta)
                if audio.tags is None:
                    audio.add_tags()
                audio.tags.delall("TCON")
                audio.tags.add(TCON(encoding=1, text=[genre_full]))
                if s_clean and s_clean != "Desconocido":
                    audio.tags.setall("TXXX:SUBGENRE", [TXXX(encoding=1, desc="SUBGENRE", text=[s_clean])])
                audio.save()
                return True
            if fmt in ("m4a", "aac", "mp4"):
                audio = MP4(ruta)
                audio["\xa9gen"] = [genre_full]
                if s_clean and s_clean != "Desconocido":
                    audio["----:com.apple.iTunes:SUBGENRE"] = [s_clean.encode("utf-8")]
                audio.save()
                return True
            m = MutagenFile(ruta, easy=True)
            if m is not None:
                m["genre"] = genre_full
                m.save()
                return True
        except Exception as e:
            print(f"[GENRE WRITE WARN] No se pudo escribir género en {os.path.basename(ruta)}: {e}")
        return False
