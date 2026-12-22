"""
services/genre_classifier_service.py
==============================================================================
BEATWAVE PRO — MOTOR MIR (MUSIC INFORMATION RETRIEVAL) ZERO-DEPENDENCY
Clasificación Acústica Continua de Género, Subgénero y Mood para Cabina DJ.
Requiere únicamente: numpy, soundfile (con fallback nativo ffmpeg).
Compatible con Python 3.7 - 3.14+.
==============================================================================
"""

from __future__ import annotations
import os
import re
import subprocess
from typing import Tuple, Dict, Any
import numpy as np
import soundfile as sf


class GenreClassifierDSP:
    """
    Motor MIR Zero-Dependency de alta precisión.
    Extrae descriptores espectrales/temporales en el Drop mediante STFT vectorizada
    y evalúa distancias multidimensionales contra arquetipos acústicos de club.
    """

    UNKNOWN_DISTANCE = 2.65

    # Matriz de Arquetipos Acústicos (Centroides y tolerancias de normalización)
    ARCHETYPES: Dict[Tuple[str, str, str], Dict[str, Any]] = {
        # TECHNO FAMILY
        ("TECHNO", "Schranz / Hard Groove", "Relentless Percussive"): {
            "bpm": 150.0, "crest_db": 7.5, "rumble": 0.36, "punch": 0.28, "industrial": 0.055, "flatness": 0.44, "centroid": 2700.0,
            "weight": {"bpm": 2.5, "crest_db": 1.5, "industrial": 2.0, "flatness": 1.5, "rumble": 1.0}
        },
        ("TECHNO", "Hard Techno", "Peak Time Aggressive"): {
            "bpm": 145.0, "crest_db": 7.8, "rumble": 0.42, "punch": 0.26, "industrial": 0.048, "flatness": 0.38, "centroid": 2300.0,
            "weight": {"bpm": 2.2, "rumble": 2.5, "crest_db": 1.5, "industrial": 1.5, "punch": 1.0}
        },
        ("TECHNO", "Industrial Techno", "Dark Warehouse"): {
            "bpm": 140.0, "crest_db": 8.0, "rumble": 0.38, "punch": 0.24, "industrial": 0.060, "flatness": 0.42, "centroid": 1750.0,
            "weight": {"bpm": 1.8, "industrial": 2.5, "flatness": 2.0, "centroid": 1.8, "crest_db": 1.2}
        },
        ("TECHNO", "Raw / Hypnotic Techno", "Hypnotic Raw"): {
            "bpm": 134.0, "crest_db": 8.6, "rumble": 0.36, "punch": 0.25, "industrial": 0.022, "flatness": 0.32, "centroid": 1800.0,
            "weight": {"bpm": 1.8, "rumble": 2.2, "centroid": 2.0, "industrial": 1.2, "flatness": 1.0}
        },
        ("TECHNO", "Peak Time / Driving", "Peak Time Hypnotic"): {
            "bpm": 132.0, "crest_db": 8.8, "rumble": 0.30, "punch": 0.28, "industrial": 0.025, "flatness": 0.30, "centroid": 2250.0,
            "weight": {"bpm": 1.6, "punch": 2.0, "crest_db": 1.5, "centroid": 1.2, "rumble": 1.2}
        },
        ("TECHNO", "Melodic Techno", "Euphoric Melodic"): {
            "bpm": 125.0, "crest_db": 9.4, "rumble": 0.28, "punch": 0.24, "industrial": 0.015, "flatness": 0.20, "centroid": 2400.0,
            "weight": {"bpm": 2.0, "flatness": 2.5, "crest_db": 1.2, "punch": 1.0, "rumble": 1.0}
        },

        ("TECHNO", "Tech House", "Groovy Club"): {
            "bpm": 126.5, "crest_db": 9.2, "rumble": 0.22, "punch": 0.30, "industrial": 0.018, "flatness": 0.28, "centroid": 2350.0,
            "weight": {"bpm": 2.2, "punch": 2.2, "rumble": 1.8, "crest_db": 1.2, "flatness": 1.0}
        },
        ("TECHNO", "Deep / Minimal Techno", "Deep & Minimal"): {
            "bpm": 124.0, "crest_db": 10.2, "rumble": 0.26, "punch": 0.22, "industrial": 0.010, "flatness": 0.22, "centroid": 1650.0,
            "weight": {"bpm": 1.8, "centroid": 2.0, "crest_db": 1.8, "rumble": 1.2}
        },

        # HOUSE & CLUB FAMILY
        ("HOUSE", "Afro House", "Tribal Spiritual"): {
            "bpm": 122.0, "crest_db": 9.8, "rumble": 0.20, "punch": 0.26, "industrial": 0.012, "flatness": 0.25, "centroid": 2100.0,
            "weight": {"bpm": 2.2, "punch": 1.8, "crest_db": 1.5, "rumble": 1.5}
        },
        ("HOUSE", "Deep House", "Warm Soulful"): {
            "bpm": 121.0, "crest_db": 10.4, "rumble": 0.19, "punch": 0.24, "industrial": 0.009, "flatness": 0.20, "centroid": 1750.0,
            "weight": {"bpm": 2.0, "centroid": 1.8, "crest_db": 1.6, "rumble": 1.4}
        },

        # FAST ELECTRONIC & BASS
        ("TRANCE", "Uplifting / Psy-Trance", "Driving Hypnotic"): {
            "bpm": 138.0, "crest_db": 8.2, "rumble": 0.32, "punch": 0.27, "industrial": 0.028, "flatness": 0.22, "centroid": 2800.0,
            "weight": {"bpm": 2.2, "centroid": 1.8, "flatness": 2.0, "punch": 1.5}
        },
        ("DRUM & BASS", "DnB / Jungle", "High Speed Roller"): {
            "bpm": 174.0, "crest_db": 8.0, "rumble": 0.35, "punch": 0.32, "industrial": 0.035, "flatness": 0.34, "centroid": 2600.0,
            "weight": {"bpm": 3.5, "punch": 2.0, "rumble": 1.5, "crest_db": 1.0}
        }
    }

    @classmethod
    def _read_audio_segment(cls, filepath: str, start_frame: int, frames_to_read: int) -> Tuple[np.ndarray, int]:
        """Lectura con soundfile de alta velocidad y fallback robusto vía ffmpeg para MP3/M4A complejos."""
        try:
            data, sr = sf.read(filepath, start=start_frame, frames=frames_to_read, dtype="float32", always_2d=True)
            return data.mean(axis=1), sr
        except Exception:
            try:
                info_sf = sf.info(filepath)
                sr = info_sf.samplerate
            except Exception:
                sr = 44100

            start_sec = max(0.0, start_frame / float(sr))
            dur_sec = max(1.0, frames_to_read / float(sr))

            cmd = [
                "ffmpeg", "-nostats", "-loglevel", "error",
                "-ss", f"{start_sec:.3f}",
                "-i", filepath,
                "-t", f"{dur_sec:.3f}",
                "-ac", "1",
                "-ar", str(sr),
                "-f", "f32le", "-"
            ]
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8)
            if p.returncode == 0 and len(p.stdout) >= 4096:
                arr = np.frombuffer(p.stdout, dtype=np.float32)
                return arr, sr

            return np.zeros(frames_to_read, dtype=np.float32), sr

    @classmethod
    def _locate_drop_window(cls, filepath: str, window_sec: int = 12, audio_ctx: Dict[str, Any] = None) -> Tuple[np.ndarray, int]:
        """Localiza la ventana de máxima presión RMS (Drop principal) muestreando 8 puntos clave sin saturar RAM."""
        if isinstance(audio_ctx, dict) and audio_ctx.get("sr"):
            sr = int(audio_ctx["sr"])
            pool = []
            hm = audio_ctx.get("head_mono")
            if hm is not None and len(hm) > sr * 2:
                skip_i = min(len(hm) // 2, int(sr * 12)) if len(hm) > int(sr * 24) else 0
                pool.append(hm[skip_i:])
            for item in (audio_ctx.get("windows") or ()):
                win_mono = item[-1] if isinstance(item, (tuple, list)) and len(item) >= 2 else None
                if win_mono is not None and len(win_mono) > sr * 2:
                    pool.append(win_mono)
            if pool:
                win_frames = max(sr * 4, int(sr * window_sec))
                probe_frames = max(1024, min(sr * 3, win_frames))
                best_rms = -1.0
                best_slice = pool[0][:min(len(pool[0]), win_frames)]
                for buf in pool:
                    step = max(probe_frames, len(buf) // 3)
                    for pos in range(0, max(1, len(buf) - probe_frames + 1), step):
                        seg = buf[pos : pos + probe_frames]
                        rms = float(np.sqrt(np.mean(seg ** 2) + 1e-9))
                        if rms > best_rms:
                            best_rms = rms
                            end_pos = min(len(buf), pos + win_frames)
                            st_pos = max(0, end_pos - win_frames)
                            best_slice = buf[st_pos:end_pos]
                return best_slice, sr

        try:
            info = sf.info(filepath)
            sr = info.samplerate
            total_frames = info.frames
        except Exception:
            sr = 44100
            total_frames = sr * 300

        search_start = int(total_frames * 0.20)
        search_end = int(total_frames * 0.80)
        step = max(sr * 4, (search_end - search_start) // 8)
        probe_frames = sr * 3

        best_rms = -1.0
        best_frame = search_start

        for pos in range(search_start, search_end - probe_frames, step):
            mono, _ = cls._read_audio_segment(filepath, pos, probe_frames)
            rms = float(np.sqrt(np.mean(mono ** 2) + 1e-9))
            if rms > best_rms:
                best_rms = rms
                best_frame = pos

        frames_to_read = min(sr * window_sec, max(sr * 4, total_frames - best_frame))
        drop_mono, _ = cls._read_audio_segment(filepath, best_frame, frames_to_read)
        return drop_mono, sr

    @staticmethod
    def extract_acoustic_signature(y: np.ndarray, sr: int, known_bpm: float = 0.0) -> Dict[str, Any]:
        """Extrae el vector de descriptores tiempo-frecuencia en NumPy puro."""
        peak = float(np.max(np.abs(y))) if len(y) > 0 else 1.0
        if peak > 1e-6:
            y = y / peak

        rms_global = float(np.sqrt(np.mean(y ** 2)) + 1e-9)
        crest_factor_db = float(20.0 * np.log10(1.0 / rms_global))
        zcr = float(np.mean(np.abs(np.diff(np.signbit(y)))))

        n_fft = 2048
        hop = 512
        if len(y) < n_fft:
            y = np.pad(y, (0, n_fft - len(y)))

        num_frames = 1 + (len(y) - n_fft) // hop
        window = np.hanning(n_fft).astype(np.float32)

        shape = (num_frames, n_fft)
        strides = (y.strides[0] * hop, y.strides[0])
        frames = np.lib.stride_tricks.as_strided(y, shape=shape, strides=strides) * window

        spec = np.abs(np.fft.rfft(frames, n=n_fft, axis=1))
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
        power_spec = spec ** 2

        total_energy = float(np.sum(power_spec) + 1e-12)

        def band_ratio(f_low, f_high):
            mask = (freqs >= f_low) & (freqs < f_high)
            return float(np.sum(power_spec[:, mask]) / total_energy)

        sub_rumble_ratio = band_ratio(20, 65)
        kick_punch_ratio = band_ratio(65, 145)
        mid_body_ratio = band_ratio(250, 2200)
        harsh_industrial_ratio = band_ratio(2200, 6500)
        high_air_ratio = band_ratio(6500, 16000)

        mean_spec = np.mean(spec, axis=0) + 1e-12
        spectral_centroid_hz = float(np.sum(freqs * mean_spec) / np.sum(mean_spec))

        mid_mask = (freqs >= 250) & (freqs <= 3000)
        mid_spec = mean_spec[mid_mask]
        geom_mean = float(np.exp(np.mean(np.log(mid_spec + 1e-12))))
        arith_mean = float(np.mean(mid_spec))
        spectral_flatness_mid = float(geom_mean / (arith_mean + 1e-12))

        diff_spec = np.diff(spec, axis=0)
        spectral_flux = float(np.mean(np.maximum(0.0, diff_spec)))

        bpm = float(known_bpm) if known_bpm and known_bpm > 50 else 0.0
        if bpm == 0.0:
            kick_mask = (freqs >= 45) & (freqs <= 130)
            kick_env = np.sum(spec[:, kick_mask], axis=1)
            onset_env = np.maximum(0.0, np.diff(kick_env))
            onset_env -= np.mean(onset_env)
            autocorr = np.correlate(onset_env, onset_env, mode="full")[len(onset_env) - 1:]
            fps = sr / float(hop)
            min_lag = int(fps * 60.0 / 185.0)
            max_lag = min(len(autocorr) - 1, int(fps * 60.0 / 105.0))
            if max_lag > min_lag:
                best_lag = min_lag + int(np.argmax(autocorr[min_lag:max_lag]))
                bpm = round(60.0 * fps / best_lag, 2)
            else:
                bpm = 130.0

        return {
            "bpm": round(bpm, 2),
            "crest_factor_db": round(crest_factor_db, 2),
            "zcr": round(zcr, 4),
            "sub_rumble_ratio": round(sub_rumble_ratio, 4),
            "kick_punch_ratio": round(kick_punch_ratio, 4),
            "mid_body_ratio": round(mid_body_ratio, 4),
            "harsh_industrial_ratio": round(harsh_industrial_ratio, 4),
            "high_air_ratio": round(high_air_ratio, 4),
            "centroid_hz": round(spectral_centroid_hz, 1),
            "flatness_mid": round(spectral_flatness_mid, 4),
            "spectral_flux": round(spectral_flux, 4)
        }

    @classmethod
    def classify_track(cls, filepath: str, known_bpm: float = 0.0, audio_ctx: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Calcula la distancia de afinidad multidimensional contra los arquetipos de club.
        Devuelve el mejor encaje con probabilidad continua y ruta de crate.
        """
        if not audio_ctx and (not filepath or not os.path.exists(filepath)):
            return cls._desconocido({})

        try:
            y, sr = cls._locate_drop_window(filepath, audio_ctx=audio_ctx)
            sig = cls.extract_acoustic_signature(y, sr, known_bpm=known_bpm)
        except Exception as e:
            print(f"[GenreClassifierDSP] Error extrayendo firma de {filepath}: {e}")
            return cls._desconocido({})

        scales = {
            "bpm": 15.0,
            "crest_db": 1.5,
            "rumble": 0.08,
            "punch": 0.08,
            "industrial": 0.015,
            "flatness": 0.08,
            "centroid": 450.0
        }

        best_score = float("inf")
        best_archetype = None

        for archetype, target in cls.ARCHETYPES.items():
            w = target.get("weight", {})
            dist_sq = 0.0

            dist_sq += w.get("bpm", 1.0) * (((sig["bpm"] - target["bpm"]) / scales["bpm"]) ** 2)
            dist_sq += w.get("crest_db", 1.0) * (((sig["crest_factor_db"] - target["crest_db"]) / scales["crest_db"]) ** 2)
            dist_sq += w.get("rumble", 1.0) * (((sig["sub_rumble_ratio"] - target["rumble"]) / scales["rumble"]) ** 2)
            dist_sq += w.get("punch", 1.0) * (((sig["kick_punch_ratio"] - target["punch"]) / scales["punch"]) ** 2)
            dist_sq += w.get("industrial", 1.0) * (((sig["harsh_industrial_ratio"] - target["industrial"]) / scales["industrial"]) ** 2)
            dist_sq += w.get("flatness", 1.0) * (((sig["flatness_mid"] - target["flatness"]) / scales["flatness"]) ** 2)
            dist_sq += w.get("centroid", 1.0) * (((sig["centroid_hz"] - target["centroid"]) / scales["centroid"]) ** 2)

            total_dist = np.sqrt(dist_sq)
            if total_dist < best_score:
                best_score = total_dist
                best_archetype = archetype

        if best_archetype is None or best_score > cls.UNKNOWN_DISTANCE:
            return cls._desconocido(sig)

        genre, subgenre, mood = best_archetype
        if sig["bpm"] < 116.0 and genre in ("TECHNO", "HOUSE", "TRANCE"):
            return cls._desconocido(sig)

        confidence = round(min(99.0, 100.0 / (1.0 + best_score * 0.18)), 1)

        return {
            "genre": genre,
            "subgenre": subgenre,
            "mood": mood,
            "confidence": confidence,
            "crate_path": f"/Music/Serato/{genre.title()}/{subgenre}/",
            "signature": sig
        }

    # Pares adicionales de MusicTaxonomy soportados en edición manual, sugerencias y exportación
    EXTRA_TAXONOMY_PAIRS: Tuple[Tuple[str, str], ...] = (
        ("TECHNO", "Minimal Techno"),
        ("TECHNO", "Acid Techno"),
        ("TECHNO", "Detroit / Peak-Time"),
        ("TECHNO", "Groove Tech House"),
        ("TECHNO", "Minimal Tech House"),
        ("TECHNO", "Latin Tech House"),
        ("TECHNO", "Tech House (126-129 BPM)"),
        ("HOUSE", "Progressive House"),
        ("HOUSE", "Electro House"),
        ("HOUSE", "Classic House / Garage"),
        ("HOUSE", "Melodic / Progressive House"),
        ("HOUSE", "Bass House"),
        ("TRANCE", "Psy-Trance"),
        ("TRANCE", "Uplifting Trance"),
        ("TRANCE", "Progressive Trance"),
        ("TRANCE", "Vocal Trance"),
        ("TRANCE", "Hard Trance"),
        ("DRUM & BASS", "Liquid Drum & Bass"),
        ("DRUM & BASS", "Neurofunk"),
        ("DRUM & BASS", "Jump Up"),
        ("DRUM & BASS", "Jungle"),
        ("DRUM & BASS", "Breakcore"),
        ("HARD DANCE", "Hardstyle"),
        ("HARD DANCE", "Rawstyle"),
        ("HARD DANCE", "Hardcore / Gabber"),
        ("HARD DANCE", "Frenchcore"),
        ("HARD DANCE", "Makina"),
        ("BASS MUSIC", "Dubstep / Brostep"),
        ("BASS MUSIC", "Melodic Dubstep"),
        ("BASS MUSIC", "Riddim"),
        ("BASS MUSIC", "Trap (EDM)"),
        ("BASS MUSIC", "Future Bass"),
        ("BREAKBEAT", "Big Beat"),
        ("BREAKBEAT", "Nu Skool Breaks"),
        ("BREAKBEAT", "Electro Breaks"),
        ("BREAKBEAT", "Breakbeat Hardcore"),
        ("BREAKBEAT", "Florida Breaks"),
        ("DOWNTEMPO & SYNTH", "Synthwave"),
        ("DOWNTEMPO & SYNTH", "Trip Hop"),
        ("DOWNTEMPO & SYNTH", "IDM"),
        ("DOWNTEMPO & SYNTH", "Chillout / Ambient"),
        ("DOWNTEMPO & SYNTH", "Vaporwave"),
        ("DISCO & DANCE", "Nu-Disco"),
        ("DISCO & DANCE", "Italo Disco"),
        ("DISCO & DANCE", "Eurodance"),
        ("DISCO & DANCE", "French House"),
        ("DISCO & DANCE", "Hi-NRG"),
        ("Pop", "Pop"),
        ("Rock", "Rock"),
        ("Flamenco", "Flamenco"),
        ("Reggaeton / Urbano", "Reggaeton / Urbano"),
        ("Hip Hop / Rap", "Hip Hop / Rap"),
        ("R&B / Soul / Funk", "R&B / Soul / Funk"),
        ("Latin & Tropical", "Latin & Tropical"),
        ("Jazz & Blues", "Jazz & Blues"),
        ("Metal", "Metal"),
        ("Clásica & BSO", "Clásica & BSO"),
        ("Reggae & Dub", "Reggae & Dub"),
    )

    @staticmethod
    def _clave_taxonomia(texto: str) -> str:
        return re.sub(r"\s*/\s*", " / ", re.sub(r"\s+", " ", str(texto or "")).strip()).lower()

    @classmethod
    def _todos_los_pares(cls):
        vistos = set()
        pares = []
        for g, s, _ in cls.ARCHETYPES:
            clave = (cls._clave_taxonomia(g), cls._clave_taxonomia(s))
            if clave not in vistos:
                vistos.add(clave)
                pares.append((g, s))
        for g, s in cls.EXTRA_TAXONOMY_PAIRS:
            clave = (cls._clave_taxonomia(g), cls._clave_taxonomia(s))
            if clave not in vistos:
                vistos.add(clave)
                pares.append((g, s))
        return pares

    @classmethod
    def canonicalizar_para_export(cls, genre: Any, subgenre: Any) -> Tuple[str, str]:
        g_norm = cls._clave_taxonomia(genre)
        s_norm = cls._clave_taxonomia(subgenre)
        clave = (g_norm, s_norm)
        # Tech House pertenece estrictamente a TECHNO, nunca a HOUSE
        if s_norm in ("tech house", "tech-house", "techhouse") and g_norm == "house":
            return "Desconocido", "Desconocido"
        for g, s in cls._todos_los_pares():
            if (cls._clave_taxonomia(g), cls._clave_taxonomia(s)) == clave:
                return g, s
        # Géneros macro no electrónicos guardados con subgenre="" / "Desconocido"
        if s_norm in ("", "desconocido", "general"):
            for g, s in cls._todos_los_pares():
                if cls._clave_taxonomia(g) == g_norm and cls._clave_taxonomia(s) == g_norm:
                    return g, s
        return "Desconocido", "Desconocido"

    @classmethod
    def obtener_arbol_taxonomia(cls) -> Dict[str, list]:
        """Devuelve el árbol canónico Género -> [Subgéneros] con Tech House integrado bajo Techno."""
        from domain.music_taxonomy import MusicTaxonomy
        tree: Dict[str, list] = {}
        for fam, subs in MusicTaxonomy.ELECTRONIC_TAXONOMY.items():
            tree[fam] = list(subs)
        # Incorporar subgéneros acústicos DSP adicionales bajo su familia respetando el mapeo
        display_fam = {
            "TECHNO": "Techno",
            "HOUSE": "House",
            "TRANCE": "Trance",
            "DRUM & BASS": "Drum & Bass",
        }
        for g, s, _ in cls.ARCHETYPES:
            fam_label = display_fam.get(g, g.title())
            tree.setdefault(fam_label, [])
            if s not in tree[fam_label]:
                tree[fam_label].append(s)
        for non_elec in MusicTaxonomy.NON_ELECTRONIC_GENRES:
            tree[non_elec] = [non_elec]
        return tree

    @classmethod
    def sugerir_taxonomia(cls, texto: str, limite: int = 10) -> list:
        consulta = cls._clave_taxonomia(texto)
        if not consulta:
            return []
        candidatos = []
        for g, s in cls._todos_los_pares():
            etiqueta = cls._clave_taxonomia(f"{g} / {s}")
            if consulta not in etiqueta:
                continue
            prioridad = 0 if etiqueta.startswith(consulta) or cls._clave_taxonomia(s).startswith(consulta) else 1
            candidatos.append((prioridad, g, s))
        candidatos.sort(key=lambda c: (c[0], c[1], c[2]))
        return [{"genre": g, "subgenre": s} for _, g, s in candidatos[:limite]]

    @staticmethod
    def _desconocido(sig: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "genre": "Desconocido",
            "subgenre": "Desconocido",
            "mood": "",
            "confidence": 0.0,
            "crate_path": "/Music/Serato/Desconocido/",
            "signature": sig
        }


genre_classifier_service = GenreClassifierDSP()
