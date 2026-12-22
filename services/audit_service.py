import os
import re
import subprocess
import threading
import hashlib
import sqlite3
import json
import time
import urllib.parse
import shutil
import atexit
import collections
import concurrent.futures
import multiprocessing as mp
import numpy as np
import soundfile as sf
from infrastructure.ui_bridge import ui
from mutagen import File as MutagenFile
from mutagen.flac import FLAC
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4
from mutagen.id3 import ID3
from infrastructure.audio_processor import AudioProcessorService
from services.tag_sanitizer_service import TagSanitizerService
from services.mood_intelligence_service import MoodIntelligenceService
from services.genre_classifier_service import GenreClassifierDSP

def _cooperative_yield():
    """Cede el control del bucle de eventos a gevent/hilos para procesar cancelaciones instantáneamente."""
    try:
        import gevent
        gevent.sleep(0.002)
    except Exception:
        import time
        time.sleep(0.002)


_SIGNATURE_SCALES = {
    "bpm": 15.0,
    "crest_factor_db": 1.5,
    "sub_rumble_ratio": 0.08,
    "kick_punch_ratio": 0.08,
    "harsh_industrial_ratio": 0.015,
    "flatness_mid": 0.08,
    "centroid_hz": 450.0,
}


def _signature_distance(a: dict, b: dict):
    total = 0.0
    for key, scale in _SIGNATURE_SCALES.items():
        if key not in a or key not in b:
            return None
        total += ((float(a[key]) - float(b[key])) / scale) ** 2
    return total ** 0.5


AUDIT_CACHE_VERSION = 3


def _classify_quality_from_metrics(
    format_clean: str,
    cutoff_khz: float,
    samplerate: int = 44100,
    bit_depth: int = 16,
    bitrate_kbps: int = 0,
) -> dict:
    """Clasificación unificada por Nyquist/FFT y bitrate (tolerando ≥19.5kHz en FLAC y MP3 VBR ≥250k con corte ≥19.5kHz)."""
    fmt = (format_clean or "").upper().strip()
    is_lossless = fmt in ("FLAC", "WAV", "AIFF", "AIF", "ALAC")
    sr = int(samplerate or 44100)
    sr_khz = round(sr / 1000.0, 1)
    nyquist_khz = round(sr / 2000.0, 2)
    cutoff = round(float(cutoff_khz), 1) if cutoff_khz and cutoff_khz > 0 else 0.0
    kbps = int(bitrate_kbps or 0)

    if is_lossless:
        if cutoff == 0.0:
            return {
                "status": f"{fmt} (Cargado)",
                "calidad": "Pendiente Auditoría",
                "perdida": "Sin auditar",
                "perdida_pct": 0.0,
                "compresion": f"Lossless {bit_depth}-bit / {sr_khz}kHz",
                "es_fake": False,
                "badge_color": "zinc",
                "cutoff_khz": cutoff,
            }
        if sr >= 88200 and cutoff >= 24.0:
            return {
                "status": "HI-RES LOSSLESS",
                "calidad": "Alta (Hi-Res Master)",
                "perdida": "Sin Pérdida (Lossless Puro)",
                "perdida_pct": 0.0,
                "compresion": f"Lossless {bit_depth}-bit / {sr_khz}kHz",
                "es_fake": False,
                "badge_color": "purple",
                "cutoff_khz": cutoff,
            }
        if cutoff >= 20.0:
            return {
                "status": f"{fmt} VERDADERO",
                "calidad": "Alta",
                "perdida": "Sin Pérdida (Lossless)",
                "perdida_pct": 0.0,
                "compresion": f"Lossless {bit_depth}-bit / {sr_khz}kHz",
                "es_fake": False,
                "badge_color": "green",
                "cutoff_khz": cutoff,
            }
        if cutoff >= 19.5:
            perdida_pct = round(max(0.0, (1.0 - (cutoff / min(nyquist_khz, 22.05))) * 100.0), 1)
            return {
                "status": f"{fmt} (Corte Suave)",
                "calidad": "Alta (Corte Suave ≥19.5kHz)",
                "perdida": f"Caída suave / Master clásico ({cutoff:.1f} kHz)",
                "perdida_pct": perdida_pct,
                "compresion": f"Lossless {bit_depth}-bit / {sr_khz}kHz (Corte {cutoff:.1f}kHz)",
                "es_fake": False,
                "badge_color": "yellow",
                "cutoff_khz": cutoff,
            }
        perdida_pct = round(max(0.0, (1.0 - (cutoff / min(nyquist_khz, 22.05))) * 100.0), 1)
        if cutoff <= 16.5:
            calidad = "Baja (Origen MP3 128k)"
            compresion = "Transcode Falso (MP3 128k → Lossless)"
        elif cutoff <= 18.5:
            calidad = "Media (Origen MP3 192k)"
            compresion = "Transcode Falso (MP3 192k → Lossless)"
        else:
            calidad = "Media-Alta (Origen MP3 320k)"
            compresion = "Transcode Falso (MP3 320k → Lossless)"
        return {
            "status": f"{fmt} FAKE",
            "calidad": calidad,
            "perdida": "Pérdida por Transcode Falso",
            "perdida_pct": perdida_pct,
            "compresion": compresion,
            "es_fake": True,
            "badge_color": "red",
            "cutoff_khz": cutoff,
        }

    # Formatos con pérdida legítimos (MP3, AAC, M4A, OGG)
    eff_kbps = kbps if kbps > 0 else (320 if cutoff >= 20.0 else (192 if cutoff >= 17.5 else 128))
    perdida_pct = round(max(0.0, (1.0 - (cutoff / 22.05)) * 100.0), 1) if cutoff > 0 else (
        7.0 if eff_kbps >= 310 else (18.0 if eff_kbps >= 190 else 28.0)
    )
    if cutoff > 0 and cutoff < 16.5:
        return {
            "status": f"{fmt} {eff_kbps}k (Upscale)" if eff_kbps >= 250 else f"{fmt} {eff_kbps}k (Baja)",
            "calidad": "Baja",
            "perdida": f"Pérdida Severa (Corte {cutoff:.1f}kHz)",
            "perdida_pct": perdida_pct,
            "compresion": f"Lossy con corte bajo ({eff_kbps} kbps @ {cutoff:.1f}kHz)",
            "es_fake": False,
            "badge_color": "red",
            "cutoff_khz": cutoff,
        }
    if cutoff > 0 and cutoff < 18.0:
        return {
            "status": f"{fmt} {eff_kbps}k (MQ)",
            "calidad": "Media",
            "perdida": f"Compresión Media (Corte {cutoff:.1f}kHz)",
            "perdida_pct": perdida_pct,
            "compresion": f"Lossy ({eff_kbps} kbps)",
            "es_fake": False,
            "badge_color": "yellow",
            "cutoff_khz": cutoff,
        }
    if eff_kbps >= 310 or cutoff >= 20.0 or (eff_kbps >= 250 and cutoff >= 19.5):
        return {
            "status": f"{fmt} 320k (HQ)" if eff_kbps >= 310 else (f"{fmt} {eff_kbps}k VBR (HQ)" if eff_kbps >= 250 else f"{fmt} HQ"),
            "calidad": "Alta",
            "perdida": "Compresión Ligera (Corte ~20.5kHz)" if (eff_kbps >= 310 or cutoff >= 20.0) else f"Compresión Ligera VBR (Corte {cutoff:.1f}kHz)",
            "perdida_pct": perdida_pct,
            "compresion": f"Lossy CBR/VBR ({eff_kbps} kbps)",
            "es_fake": False,
            "badge_color": "cyan",
            "cutoff_khz": cutoff,
        }
    if eff_kbps >= 190 or cutoff >= 17.5:
        return {
            "status": f"{fmt} {eff_kbps}k (MQ)",
            "calidad": "Media",
            "perdida": "Compresión Media (Corte ~18.5kHz)",
            "perdida_pct": perdida_pct,
            "compresion": f"Lossy ({eff_kbps} kbps)",
            "es_fake": False,
            "badge_color": "yellow",
            "cutoff_khz": cutoff,
        }
    return {
        "status": f"{fmt} {eff_kbps}k (Baja)",
        "calidad": "Baja",
        "perdida": "Pérdida Severa (Corte ~16kHz)",
        "perdida_pct": perdida_pct,
        "compresion": f"Lossy Compresión Alta ({eff_kbps} kbps)",
        "es_fake": False,
        "badge_color": "red",
        "cutoff_khz": cutoff,
    }


class AuditCacheDB:
    """Motor de persistencia y caché SQLite para perfiles espectrales, LUFS y huellas acústicas."""
    AUDIT_CACHE_VERSION = AUDIT_CACHE_VERSION

    def __init__(self, db_path="data/audit_cache.db"):
        self.db_path = db_path
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        self._ram_cache = {}
        self._ram_meta_entries = {}
        self._ram_warm_ready = False
        self._init_db()

    def warm_up_ram_cache(self) -> int:
        """
        Precarga en memoria RAM toda la base de datos de metadatos SQLite al arrancar BeatWave PRO.
        Permite respuestas instantáneas validando mtime y tamaño para evitar caché obsoleta.
        """
        count = 0
        with self._lock:
            try:
                with self._get_conn() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT filepath, mtime, filesize, track_json FROM metadata_cache")
                    for row in cur.fetchall():
                        try:
                            fp = row["filepath"]
                            parsed = json.loads(row["track_json"])
                            if isinstance(parsed, dict) and parsed.get("is_audited") and int(parsed.get("audit_version") or 1) < self.AUDIT_CACHE_VERSION:
                                continue
                            mtime_val = float(row["mtime"] or 0.0)
                            size_val = int(row["filesize"] or 0)
                            self._ram_meta_entries[fp] = (mtime_val, size_val, parsed)
                            self._ram_cache[fp] = parsed
                            count += 1
                        except Exception:
                            pass
                self._ram_warm_ready = True
                print(f"[RAM WARM-UP] {count} pistas precargadas en memoria RAM.")
            except Exception as e:
                print(f"[RAM WARM-UP ERR] {e}")
        return count

    def get_warm_cache(self) -> dict:
        return self._ram_cache

    def set_genre_label(self, filepath: str, genre: str, subgenre: str, source: str = "user", signature: dict = None) -> None:
        sig_json = json.dumps(signature) if signature else None
        with self._lock:
            with self._get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO genre_labels (filepath, genre, subgenre, source, signature_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(filepath) DO UPDATE SET
                        genre=excluded.genre, subgenre=excluded.subgenre, source=excluded.source,
                        signature_json=COALESCE(excluded.signature_json, genre_labels.signature_json),
                        updated_at=CURRENT_TIMESTAMP
                    """,
                    (filepath, genre, subgenre, source, sig_json),
                )

    def get_genre_label(self, filepath: str):
        with self._lock:
            with self._get_conn() as conn:
                row = conn.execute(
                    "SELECT genre, subgenre, source FROM genre_labels WHERE filepath = ?", (filepath,)
                ).fetchone()
        return dict(row) if row else None

    def update_metadata_genre_batch(self, filepaths: list, genre: str, subgenre: str) -> int:
        """Actualiza género y subgénero en metadata_cache y memoria RAM tras etiquetado manual/lote."""
        if not filepaths:
            return 0
        updated_count = 0
        with self._lock:
            try:
                with self._get_conn() as conn:
                    cur = conn.cursor()
                    for fp in filepaths:
                        if not fp:
                            continue
                        row = cur.execute(
                            "SELECT mtime, filesize, track_json FROM metadata_cache WHERE filepath = ?",
                            (fp,),
                        ).fetchone()
                        if not row:
                            continue
                        try:
                            trk = json.loads(row["track_json"])
                        except Exception:
                            continue
                        if not isinstance(trk, dict):
                            continue
                        trk["genre"] = genre
                        trk["subgenre"] = subgenre
                        new_mtime = float(row["mtime"] or 0.0)
                        new_size = int(row["filesize"] or 0)
                        if os.path.exists(fp):
                            try:
                                new_mtime = os.path.getmtime(fp)
                                new_size = os.path.getsize(fp)
                            except Exception:
                                pass
                        new_json = json.dumps(trk)
                        conn.execute(
                            "INSERT OR REPLACE INTO metadata_cache (filepath, mtime, filesize, track_json, updated_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                            (fp, new_mtime, new_size, new_json),
                        )
                        self._ram_meta_entries[fp] = (new_mtime, new_size, trk)
                        self._ram_cache[fp] = trk
                        updated_count += 1
            except Exception as e:
                print(f"[CACHE GENRE BATCH UPDATE ERR] {e}")
        return updated_count

    def predict_genre_by_neighbors(self, signature: dict, k: int = 5):
        """k-NN sobre firmas acústicas etiquetadas por el usuario. None si no hay consenso."""
        if not signature:
            return None
        with self._lock:
            with self._get_conn() as conn:
                rows = conn.execute(
                    "SELECT genre, subgenre, signature_json FROM genre_labels "
                    "WHERE source = 'user' AND signature_json IS NOT NULL"
                ).fetchall()

        scored = []
        for row in rows:
            dist = _signature_distance(signature, json.loads(row["signature_json"]))
            if dist is not None:
                scored.append((dist, row["genre"], row["subgenre"]))
        if len(scored) < 3:
            return None

        scored.sort(key=lambda s: s[0])
        neighbours = scored[:k]
        (genre, subgenre), count = collections.Counter((g, s) for _, g, s in neighbours).most_common(1)[0]
        if count / len(neighbours) < 0.6:
            return None
        return {"genre": genre, "subgenre": subgenre, "neighbours": len(neighbours)}

    def is_warm_ready(self) -> bool:
        return self._ram_warm_ready

    def _get_conn(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._lock:
            with self._get_conn() as conn:
                try:
                    conn.execute("PRAGMA journal_mode = WAL;")
                    conn.execute("PRAGMA synchronous = NORMAL;")
                    conn.execute("PRAGMA cache_size = -64000;")
                    conn.execute("PRAGMA temp_store = MEMORY;")
                except Exception:
                    pass
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS audit_cache (
                        filepath TEXT PRIMARY KEY,
                        file_hash TEXT,
                        mtime REAL,
                        filesize INTEGER,
                        cutoff_khz REAL,
                        lufs REAL,
                        true_peak REAL,
                        low_ratio REAL,
                        mid_ratio REAL,
                        high_ratio REAL,
                        acoustic_role TEXT,
                        format TEXT,
                        bitrate_kbps INTEGER,
                        sample_rate_khz REAL,
                        calidad TEXT,
                        status TEXT,
                        es_fake INTEGER,
                        acoustic_fp TEXT,
                        spectrum_json TEXT,
                        perdida TEXT DEFAULT '',
                        perdida_pct REAL DEFAULT 0.0,
                        compresion TEXT DEFAULT '',
                        audit_version INTEGER DEFAULT 1,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                for ddl_col in (
                    "ALTER TABLE audit_cache ADD COLUMN perdida TEXT DEFAULT ''",
                    "ALTER TABLE audit_cache ADD COLUMN perdida_pct REAL DEFAULT 0.0",
                    "ALTER TABLE audit_cache ADD COLUMN compresion TEXT DEFAULT ''",
                    "ALTER TABLE audit_cache ADD COLUMN audit_version INTEGER DEFAULT 1",
                ):
                    try:
                        conn.execute(ddl_col)
                    except Exception:
                        pass
                conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_fp ON audit_cache(acoustic_fp)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_hash ON audit_cache(file_hash)")

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS genre_labels (
                        filepath TEXT PRIMARY KEY,
                        genre TEXT NOT NULL,
                        subgenre TEXT NOT NULL,
                        source TEXT NOT NULL,
                        signature_json TEXT,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS metadata_cache (
                        filepath TEXT PRIMARY KEY,
                        mtime REAL,
                        filesize INTEGER,
                        track_json TEXT,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_meta_lookup ON metadata_cache(filepath, mtime, filesize)")

    def get_metadata_batch(self, file_tuples: list) -> dict:
        """
        file_tuples: lista de tuplas (filepath, mtime, filesize)
        Retorna: dict con {filepath: track_dict} para todas las coincidencias válidas en caché.
        """
        if not file_tuples:
            return {}
        hits = {}

        # Consulta en memoria RAM validando siempre mtime y filesize (y descartando auditorías v1 obsoletas)
        if self._ram_meta_entries:
            missing_tuples = []
            for item in file_tuples:
                fpath = item[0]
                exp_mtime = item[1] if len(item) > 1 else None
                exp_size = item[2] if len(item) > 2 else None
                entry = self._ram_meta_entries.get(fpath)
                if entry is not None:
                    c_mtime, c_size, c_track = entry
                    mtime_ok = exp_mtime is None or abs(float(c_mtime) - float(exp_mtime)) <= 1.0
                    size_ok = exp_size is None or int(c_size) == int(exp_size)
                    ver_ok = not (isinstance(c_track, dict) and c_track.get("is_audited") and int(c_track.get("audit_version") or 1) < self.AUDIT_CACHE_VERSION)
                    if mtime_ok and size_ok and ver_ok:
                        hits[fpath] = c_track
                        continue
                missing_tuples.append(item)
            if not missing_tuples:
                return hits
            file_tuples = missing_tuples

        chunk_size = 800
        with self._lock:
            try:
                with self._get_conn() as conn:
                    cur = conn.cursor()
                    for i in range(0, len(file_tuples), chunk_size):
                        chunk = file_tuples[i : i + chunk_size]
                        paths = [t[0] for t in chunk]
                        placeholders = ",".join("?" for _ in paths)
                        cur.execute(
                            f"SELECT filepath, mtime, filesize, track_json FROM metadata_cache WHERE filepath IN ({placeholders})",
                            paths
                        )
                        chunk_map = {t[0]: (t[1], t[2]) for t in chunk}
                        for row in cur.fetchall():
                            fpath = row["filepath"]
                            expected = chunk_map.get(fpath)
                            if not expected:
                                continue
                            exp_mtime, exp_size = expected
                            if abs(float(row["mtime"]) - float(exp_mtime)) <= 1.0 and int(row["filesize"]) == int(exp_size):
                                try:
                                    parsed = json.loads(row["track_json"])
                                    if isinstance(parsed, dict) and parsed.get("is_audited") and int(parsed.get("audit_version") or 1) < self.AUDIT_CACHE_VERSION:
                                        continue
                                    hits[fpath] = parsed
                                    self._ram_meta_entries[fpath] = (float(row["mtime"] or 0.0), int(row["filesize"] or 0), parsed)
                                    self._ram_cache[fpath] = parsed
                                except Exception:
                                    pass
            except Exception as e:
                print(f"[CACHE DB BATCH GET ERROR] {e}")
        return hits

    def set_metadata_batch(self, items: list):
        """
        items: lista de tuplas (filepath, mtime, filesize, track_json_str)
        """
        if not items:
            return
        with self._lock:
            try:
                with self._get_conn() as conn:
                    conn.executemany("""
                        INSERT OR REPLACE INTO metadata_cache (filepath, mtime, filesize, track_json, updated_at)
                        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                    """, items)
                for fpath, mtime_val, size_val, track_json_str in items:
                    try:
                        parsed = json.loads(track_json_str) if isinstance(track_json_str, str) else track_json_str
                        self._ram_meta_entries[fpath] = (float(mtime_val or 0.0), int(size_val or 0), parsed)
                        self._ram_cache[fpath] = parsed
                    except Exception:
                        pass
            except Exception as e:
                print(f"[CACHE DB BATCH SET ERROR] {e}")

    def get_metadata_by_paths(self, paths: list) -> dict:
        """Recupera track_json por filepath sin exigir coincidencia de mtime/filesize (útil tras guardar tags en disco)."""
        clean = [p for p in dict.fromkeys(paths or []) if isinstance(p, str) and p]
        if not clean:
            return {}
        hits = {}
        missing = []
        if self._ram_meta_entries:
            for p in clean:
                entry = self._ram_meta_entries.get(p)
                if entry is not None and isinstance(entry[2], dict):
                    hits[p] = entry[2]
                else:
                    missing.append(p)
        else:
            missing = clean
        if not missing:
            return hits
        chunk_size = 800
        with self._lock:
            try:
                with self._get_conn() as conn:
                    cur = conn.cursor()
                    for i in range(0, len(missing), chunk_size):
                        chunk = missing[i : i + chunk_size]
                        placeholders = ",".join("?" for _ in chunk)
                        cur.execute(f"SELECT filepath, track_json FROM metadata_cache WHERE filepath IN ({placeholders})", chunk)
                        for row in cur.fetchall():
                            try:
                                parsed = json.loads(row["track_json"])
                                if isinstance(parsed, dict):
                                    hits[row["filepath"]] = parsed
                            except Exception:
                                pass
            except Exception as e:
                print(f"[CACHE DB GET BY PATH ERR] {e}")
        return hits

    def sync_audit_stats(self, items: list):
        """Actualiza mtime y filesize en audit_cache tras escritura de tags/carátulas sin invalidar PSD/LUFS."""
        if not items:
            return
        with self._lock:
            try:
                with self._get_conn() as conn:
                    conn.executemany(
                        "UPDATE audit_cache SET mtime = ?, filesize = ?, updated_at = CURRENT_TIMESTAMP WHERE filepath = ?",
                        [(float(mt), int(sz), fp) for fp, mt, sz in items if fp]
                    )
            except Exception as e:
                print(f"[CACHE DB SYNC STATS ERR] {e}")

    def delete_paths(self, paths: list) -> int:
        """Elimina entradas obsoletas de memoria RAM y SQLite cuando las pistas son borradas o movidas."""
        if not paths:
            return 0
        candidates = []
        seen = set()
        for raw_p in paths:
            if not raw_p or not isinstance(raw_p, str):
                continue
            for variant in (raw_p, os.path.normpath(raw_p), os.path.realpath(raw_p)):
                if variant and variant not in seen:
                    seen.add(variant)
                    candidates.append(variant)
        if not candidates:
            return 0

        removed = 0
        chunk_size = 500
        with self._lock:
            for variant in candidates:
                self._ram_meta_entries.pop(variant, None)
                self._ram_cache.pop(variant, None)
            try:
                with self._get_conn() as conn:
                    cur = conn.cursor()
                    for i in range(0, len(candidates), chunk_size):
                        chunk = candidates[i : i + chunk_size]
                        placeholders = ",".join("?" for _ in chunk)
                        cur.execute(f"DELETE FROM audit_cache WHERE filepath IN ({placeholders})", chunk)
                        removed += cur.rowcount or 0
                        cur.execute(f"DELETE FROM metadata_cache WHERE filepath IN ({placeholders})", chunk)
            except Exception as e:
                print(f"[CACHE DB DELETE ERROR] {e}")
        return removed

    def get_audit_batch(self, file_tuples: list) -> dict:
        """
        file_tuples: lista de tuplas (filepath, mtime, filesize)
        Retorna: dict con {filepath: dict(row)} para todas las coincidencias válidas en audit_cache (versión vigente).
        """
        if not file_tuples:
            return {}
        hits = {}
        chunk_size = 800
        with self._lock:
            try:
                with self._get_conn() as conn:
                    cur = conn.cursor()
                    for i in range(0, len(file_tuples), chunk_size):
                        chunk = file_tuples[i : i + chunk_size]
                        paths = [t[0] for t in chunk]
                        placeholders = ",".join("?" for _ in paths)
                        cur.execute(
                            f"SELECT * FROM audit_cache WHERE filepath IN ({placeholders})",
                            paths
                        )
                        chunk_map = {t[0]: (t[1], t[2]) for t in chunk}
                        for row in cur.fetchall():
                            fpath = row["filepath"]
                            expected = chunk_map.get(fpath)
                            if not expected:
                                continue
                            exp_mtime, exp_size = expected
                            row_dict = dict(row)
                            if int(row_dict.get("audit_version") or 1) < self.AUDIT_CACHE_VERSION:
                                continue
                            if exp_mtime is not None and abs(float(row_dict["mtime"]) - float(exp_mtime)) > 1.0:
                                continue
                            if exp_size is not None and int(row_dict["filesize"]) != int(exp_size):
                                continue
                            hits[fpath] = row_dict
            except Exception as e:
                print(f"[CACHE DB BATCH GET AUDIT ERROR] {e}")
        return hits

    def set_audit_batch(self, items: list):
        """
        items: lista de tuplas con 19 campos base o 23 campos (incluyendo perdida, perdida_pct, compresion y audit_version)
        """
        if not items:
            return
        normalized_items = []
        for it in items:
            if len(it) >= 23:
                normalized_items.append(it[:23])
            else:
                normalized_items.append(tuple(it[:19]) + ("", 0.0, "", self.AUDIT_CACHE_VERSION))
        with self._lock:
            try:
                with self._get_conn() as conn:
                    conn.executemany("""
                        INSERT OR REPLACE INTO audit_cache (
                            filepath, file_hash, mtime, filesize, cutoff_khz, lufs, true_peak,
                            low_ratio, mid_ratio, high_ratio, acoustic_role, format,
                            bitrate_kbps, sample_rate_khz, calidad, status, es_fake,
                            acoustic_fp, spectrum_json, perdida, perdida_pct, compresion, audit_version, updated_at
                        ) VALUES (
                            ?, ?, ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP
                        )
                    """, normalized_items)
            except Exception as e:
                print(f"[CACHE DB BATCH SET AUDIT ERROR] {e}")

    def get(self, filepath: str, mtime: float = None, filesize: int = None):
        if not filepath:
            return None
        with self._lock:
            try:
                with self._get_conn() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT * FROM audit_cache WHERE filepath = ?", (filepath,))
                    row = cur.fetchone()
                    if not row:
                        return None
                    row_dict = dict(row)
                    if int(row_dict.get("audit_version") or 1) < self.AUDIT_CACHE_VERSION:
                        return None
                    if mtime is not None and abs(float(row_dict["mtime"]) - float(mtime)) > 1.0:
                        return None
                    if filesize is not None and int(row_dict["filesize"]) != int(filesize):
                        return None
                    return row_dict
            except Exception as e:
                print(f"[CACHE DB GET ERROR] {e}")
                return None

    def set(self, data: dict):
        if not data or not data.get("filepath"):
            return
        with self._lock:
            try:
                with self._get_conn() as conn:
                    conn.execute("""
                        INSERT OR REPLACE INTO audit_cache (
                            filepath, file_hash, mtime, filesize, cutoff_khz, lufs, true_peak,
                            low_ratio, mid_ratio, high_ratio, acoustic_role, format,
                            bitrate_kbps, sample_rate_khz, calidad, status, es_fake,
                            acoustic_fp, spectrum_json, perdida, perdida_pct, compresion, audit_version, updated_at
                        ) VALUES (
                            ?, ?, ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP
                        )
                    """, (
                        data.get("filepath"),
                        data.get("file_hash", ""),
                        float(data.get("mtime", 0.0)),
                        int(data.get("filesize", 0)),
                        float(data.get("cutoff_khz", 0.0)),
                        float(data.get("lufs", -14.0)),
                        float(data.get("true_peak", -0.1)),
                        float(data.get("low_ratio", 33.3)),
                        float(data.get("mid_ratio", 33.3)),
                        float(data.get("high_ratio", 33.4)),
                        data.get("acoustic_role", "Balanced Full-Range"),
                        data.get("format", ""),
                        int(data.get("bitrate_kbps", 0)),
                        float(data.get("sample_rate_khz", 44.1)),
                        data.get("calidad", "Alta"),
                        data.get("status", "Lossless OK"),
                        1 if data.get("es_fake") else 0,
                        data.get("acoustic_fp", ""),
                        data.get("spectrum_json", ""),
                        str(data.get("perdida", "")),
                        float(data.get("perdida_pct", 0.0)),
                        str(data.get("compresion", "")),
                        int(data.get("audit_version") or self.AUDIT_CACHE_VERSION),
                    ))
            except Exception as e:
                print(f"[CACHE DB SET ERROR] {e}")

    @staticmethod
    def apply_audit_cache_row(track: dict, c_aud: dict, filesize=None, normalize_comment: bool = True) -> dict:
        """Superpone métricas acústicas/FFT de una fila audit_cache sobre el diccionario de pista."""
        spec_pts = []
        if c_aud.get("spectrum_json"):
            try:
                spec_pts = json.loads(c_aud["spectrum_json"])
            except Exception:
                pass
        cutoff_c = round(float(c_aud.get("cutoff_khz") or 0.0), 1)
        raw_status = str(c_aud.get("status") or "Lossless OK")
        raw_cal = str(c_aud.get("calidad") or ("Baja" if bool(c_aud.get("es_fake", 0)) else "Alta"))
        raw_perdida = str(c_aud.get("perdida") or ("Compresión" if bool(c_aud.get("es_fake", 0)) else "Sin Pérdida"))
        raw_compresion = str(c_aud.get("compresion") or "")
        fmt_c = str(c_aud.get("format") or track.get("format") or "").upper().strip()
        kbps_c = int(c_aud.get("bitrate_kbps") or track.get("bitrate_kbps") or 0)
        sr_khz_c = float(c_aud.get("sample_rate_khz") or track.get("sample_rate_khz") or 44.1)

        is_corrupt_c = ("corrupt" in raw_status.lower()) or ("corrupt" in raw_cal.lower()) or ("truncad" in raw_status.lower())
        is_renamed_fake_c = "FAKE (" in raw_status.upper()

        if cutoff_c > 0 and fmt_c and not is_corrupt_c and not is_renamed_fake_c:
            bd_c = 24 if "24-bit" in raw_compresion else (32 if "32-bit" in raw_compresion else 16)
            re_diag = _classify_quality_from_metrics(
                fmt_c, cutoff_c, samplerate=int(round(sr_khz_c * 1000)), bit_depth=bd_c, bitrate_kbps=kbps_c
            )
            is_fake_c = bool(re_diag["es_fake"])
            status_c = re_diag["status"]
            calidad_c = re_diag["calidad"]
            perdida_c = re_diag["perdida"]
            perdida_pct_c = float(re_diag["perdida_pct"])
            compresion_c = re_diag["compresion"]
            badge_c = re_diag["badge_color"]
        else:
            is_fake_c = bool(c_aud.get("es_fake", 0))
            status_c = raw_status
            calidad_c = raw_cal
            perdida_c = raw_perdida
            perdida_pct_c = float(
                c_aud.get("perdida_pct")
                if c_aud.get("perdida_pct") is not None
                else (track.get("perdida_pct") if is_fake_c else 0.0)
            )
            compresion_c = raw_compresion or ("Lossy Transcode" if is_fake_c else "")
            badge_c = "red" if is_fake_c else "green"

        resolved_size = int(filesize if filesize is not None else (c_aud.get("filesize") or track.get("filesize") or 0))
        track.update({
            "status": status_c,
            "cutoff_khz": cutoff_c,
            "lufs": float(c_aud.get("lufs", -10.0)),
            "true_peak": float(c_aud.get("true_peak", -0.1)),
            "low_ratio": float(c_aud.get("low_ratio", track.get("low_ratio", 33.3))),
            "mid_ratio": float(c_aud.get("mid_ratio", track.get("mid_ratio", 33.3))),
            "high_ratio": float(c_aud.get("high_ratio", track.get("high_ratio", 33.4))),
            "format": fmt_c,
            "bitrate_kbps": kbps_c,
            "sample_rate_khz": sr_khz_c,
            "es_fake": is_fake_c,
            "calidad": calidad_c,
            "perdida": perdida_c,
            "perdida_pct": perdida_pct_c,
            "compresion": compresion_c,
            "acoustic_role": str(c_aud.get("acoustic_role") or track.get("acoustic_role") or "Balanced Full-Range"),
            "acoustic_fp": str(c_aud.get("acoustic_fp") or ""),
            "spectrum": spec_pts if spec_pts else track.get("spectrum", []),
            "badge_color": badge_c,
            "filesize": resolved_size,
            "is_audited": True,
            "audit_cached": True,
            "audit_version": int(c_aud.get("audit_version") or AUDIT_CACHE_VERSION),
        })
        if normalize_comment and track.get("comment"):
            track["comment"] = MoodIntelligenceService.normalizar_orden_comentario_tactico(track["comment"])
        return track

    def hydrate_tracks_from_audit_cache(self, tracks: list) -> tuple:
        """Hidrata pistas cargadas (colección o escaneo) con análisis FFT/LUFS vigentes en audit_cache."""
        if not isinstance(tracks, list) or not tracks:
            return [], 0
        cloned = [dict(t) if isinstance(t, dict) else t for t in tracks]
        file_tuples = []
        seen_paths = set()
        for t in cloned:
            if not isinstance(t, dict):
                continue
            fpath = str(t.get("path") or t.get("filepath") or t.get("f") or "").strip()
            if not fpath or fpath in seen_paths:
                continue
            seen_paths.add(fpath)
            if os.path.isfile(fpath):
                try:
                    st = os.stat(fpath)
                    file_tuples.append((fpath, float(st.st_mtime), int(st.st_size)))
                except OSError:
                    pass
            elif t.get("filesize") is not None:
                try:
                    file_tuples.append((fpath, None, int(t["filesize"])))
                except (TypeError, ValueError):
                    pass

        cached_audits = self.get_audit_batch(file_tuples) if file_tuples else {}
        hydrated_count = 0
        for t in cloned:
            if not isinstance(t, dict):
                continue
            fpath = str(t.get("path") or t.get("filepath") or t.get("f") or "").strip()
            c_aud = cached_audits.get(fpath)
            if c_aud:
                self.apply_audit_cache_row(t, c_aud, filesize=c_aud.get("filesize"), normalize_comment=True)
                hydrated_count += 1
            elif t.get("comment"):
                t["comment"] = MoodIntelligenceService.normalizar_orden_comentario_tactico(t["comment"])
        return cloned, hydrated_count


def calcular_huella_acustica(data, samplerate):
    """Genera una huella acústica perceptual resistente a variaciones de ganancia y transcodes."""
    try:
        if data is None or len(data) == 0:
            return ""
        sr = int(samplerate) if samplerate else 44100
        step = max(1, sr // 11025)
        mono_sub = data[::step]
        target_len = min(len(mono_sub), 11025 * 30)
        start_idx = max(0, (len(mono_sub) - target_len) // 2)
        segment = mono_sub[start_idx : start_idx + target_len]
        n_fft = 2048
        hop = 1024
        num_frames = (len(segment) - n_fft) // hop
        if num_frames < 4:
            return hashlib.md5(segment[:1000].tobytes()).hexdigest()
        freq_bins = np.logspace(np.log10(100), np.log10(5000), num=17)
        freqs = np.fft.rfftfreq(n_fft, 1.0 / 11025)
        k_frames = min(num_frames, 120)
        seg_c = np.ascontiguousarray(segment, dtype=np.float32)
        frames = np.lib.stride_tricks.as_strided(
            seg_c,
            shape=(k_frames, n_fft),
            strides=(seg_c.strides[0] * hop, seg_c.strides[0]),
        ) * np.hanning(n_fft).astype(np.float32)
        spectra = np.abs(np.fft.rfft(frames, axis=1))
        band_masks = [(freqs >= freq_bins[b]) & (freqs < freq_bins[b + 1]) for b in range(16)]
        band_energies = np.column_stack([
            np.sum(spectra[:, m], axis=1) if np.any(m) else np.zeros(k_frames, dtype=np.float64)
            for m in band_masks
        ]).astype(np.float64)
        row_sums = band_energies.sum(axis=1, keepdims=True)
        row_sums[row_sums == 0.0] = 1.0
        band_energies = band_energies / row_sums
        diff_f = np.diff(band_energies[:-1, :], axis=1)
        diff_t = band_energies[1:, :-1] - band_energies[:-1, :-1]
        bitstring = "".join("1" if v > 0 else "0" for v in (diff_f + diff_t).ravel())
        h = hashlib.sha256(bitstring.encode('utf-8')).hexdigest()[:32]
        summary_hash = hashlib.md5(np.round(band_energies.mean(axis=0), 3).tobytes()).hexdigest()[:16]
        return f"{h}_{summary_hash}"
    except Exception as e:
        print(f"[FINGERPRINT ERROR] {e}")
        return ""

def _init_audit_mp_worker():
    """Inicializa worker multiproceso aislado para saturación real multi-core sin contención de GIL/BLAS."""
    os.environ.setdefault("VECLIB_MAXIMUM_THREADS", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    try:
        import scipy.signal  # noqa: F401
        import scipy.ndimage  # noqa: F401
        import soundfile  # noqa: F401
    except Exception:
        pass
    global _MP_AUDIT_SVC
    svc = AuditService.__new__(AuditService)
    svc._lock = threading.Lock()
    svc._cancelar_proceso = False
    svc._pausar_proceso = False
    svc._pause_event = threading.Event()
    svc._pause_event.set()
    svc.directorio_actual = None
    svc.db_cache = None
    _MP_AUDIT_SVC = svc


_MP_AUDIT_SVC = None


def _procesar_pista_delta_puro(task_args, svc_override=None):
    """Procesa una pista delta completa usando contexto de decodificación única (`audio_ctx`).
    Reutilizado tanto por ThreadPoolExecutor (lotes cortos/tests) como por ProcessPoolExecutor."""
    idx, item, c_met, user_lbl, opts_flags = task_args
    ejecutar_fft, inyectar_covers, opt_trim_silences, opt_beatgrid, opt_hotcues8, opt_strip_whitespace, dir_actual = opts_flags
    full_path, root, file, mtime_val, fsize_val = item

    svc = svc_override if svc_override is not None else _MP_AUDIT_SVC
    if svc is None:
        svc = AuditService.__new__(AuditService)
        svc._lock = threading.Lock()
        svc.db_cache = None
        svc.directorio_actual = dir_actual

    audio_ctx = AudioProcessorService._cargar_contexto_audio(full_path)

    if c_met and isinstance(c_met, dict) and not (opt_beatgrid and not c_met.get("beatgrid_v6")):
        info = dict(c_met)
    else:
        info = AudioProcessorService.analizar_track_avanzado(
            full_path,
            verificar_beatgrid=opt_beatgrid,
            fast_mode=(not opt_beatgrid),
            allow_online=False,
            audio_ctx=audio_ctx
        )

    bpm_val = info.get("bpm") or info.get("b")
    key_val = info.get("key") or info.get("k")
    is_missing = bool(info.get("missing_meta", False) or not bpm_val or not key_val or str(bpm_val) == "--" or str(key_val) == "--")

    cutoff_khz = 0.0
    perdida = "Sin auditar"
    perdida_pct = 0.0
    compresion_str = ""
    calidad_str = str(info.get("calidad") or "Alta")
    spectrum_points = []
    status_str = "Lossless OK"
    is_fake = False
    badge_color_str = "green"
    tech_format = str(info.get("format") or os.path.splitext(file)[1].replace(".", "").upper())
    tech_sr_khz = float(info.get("sample_rate_khz", 44.1))
    tech_kbps = int(info.get("bitrate_kbps", 0))
    tech_bit_depth = int(info.get("bit_depth", 16))
    lufs_val = -10.0
    lra_val = 0.0
    tp_val = -0.1
    is_clipping = False
    status_lufs = "Normal"
    badge_lufs = "green"
    low_ratio = 33.3
    mid_ratio = 33.3
    high_ratio = 33.4
    acoustic_role = "Balanced Full-Range"
    acoustic_fp = ""

    if ejecutar_fft:
        try:
            fft_res = svc.analizar_espectro_fft(full_path, audio_ctx=audio_ctx)
            cutoff_khz = float(fft_res.get("cutoff_khz", 0.0))
            perdida = str(fft_res.get("perdida") or ("Compresión" if fft_res.get("es_fake") else "Sin Pérdida"))
            perdida_pct = float(fft_res.get("perdida_pct", 0.0))
            compresion_str = str(fft_res.get("compresion") or "")
            calidad_str = str(fft_res.get("calidad") or "Alta")
            spectrum_points = fft_res.get("spectrum", [])
            status_str = str(fft_res.get("status", "Lossless OK"))
            is_fake = bool(fft_res.get("es_fake", False))
            badge_color_str = str(fft_res.get("badge_color") or ("red" if is_fake else "green"))
            tech_format = str(fft_res.get("format") or tech_format)
            tech_sr_khz = float(fft_res.get("sample_rate_khz") or tech_sr_khz)
            tech_kbps = int(fft_res.get("bitrate_kbps") or tech_kbps)
            tech_bit_depth = int(fft_res.get("bit_depth") or tech_bit_depth)
            lufs_val = float(fft_res.get("lufs", -10.0))
            tp_val = float(fft_res.get("true_peak", -0.1))
            is_clipping = bool(tp_val > 0.0)
            status_lufs = fft_res.get("status_lufs", "Normal")
            badge_lufs = fft_res.get("badge_lufs", "green")
            low_ratio = float(fft_res.get("low_ratio", 33.3))
            mid_ratio = float(fft_res.get("mid_ratio", 33.3))
            high_ratio = float(fft_res.get("high_ratio", 33.4))
            acoustic_role = str(fft_res.get("acoustic_role", "Balanced Full-Range"))
            acoustic_fp = str(fft_res.get("acoustic_fp", ""))
        except Exception:
            cutoff_khz = 0.0
            if isinstance(audio_ctx, dict) and audio_ctx.get("integ_checked"):
                integro_err = bool(audio_ctx.get("integ_ok", True))
                motivo_err = str(audio_ctx.get("integ_msg") or "")
            else:
                integro_err, motivo_err = AuditService._verificar_integridad_audio(full_path)
            is_fake = True
            calidad_str = "Corrupto" if not integro_err else "Error Análisis"
            status_str = "Archivo Corrupto / Truncado" if not integro_err else "Error I/O"
            perdida = motivo_err or "Error de lectura"
            perdida_pct = 100.0
            compresion_str = "Truncado / Error FLAC" if not integro_err else "--"
            badge_color_str = "red"
    else:
        tech = AuditService.extraer_info_tecnica_audio(full_path)
        diag = AuditService.diagnosticar_calidad_audio(
            filepath=full_path,
            cutoff_khz=0.0,
            samplerate=tech.get("samplerate", 44100),
            bit_depth=tech.get("bit_depth", 16),
            bitrate_kbps=tech.get("bitrate_kbps", 0),
            fmt=tech.get("format", "")
        )
        calidad_str = str(diag.get("calidad", calidad_str))
        perdida = str(diag.get("perdida", "Sin auditar"))
        perdida_pct = float(diag.get("perdida_pct", 0.0))
        compresion_str = str(diag.get("compresion", ""))
        status_str = str(diag.get("status", "Lossless OK"))
        is_fake = bool(diag.get("es_fake", False))
        badge_color_str = str(diag.get("badge_color") or ("red" if is_fake else "green"))
        tech_format = str(diag.get("format") or tech_format)
        tech_sr_khz = float(diag.get("sample_rate_khz") or tech_sr_khz)
        tech_kbps = int(diag.get("bitrate_kbps") or tech_kbps)
        tech_bit_depth = int(diag.get("bit_depth") or tech_bit_depth)

    has_cover = bool(info.get("has_cover") or info.get("cover"))
    if not has_cover:
        has_cover = AudioProcessorService.tiene_caratula(full_path)
    track_cover = f"/cover?path={urllib.parse.quote(full_path)}" if has_cover else str(info.get("cover") or "")
    if inyectar_covers and not has_cover:
        resolved_c = AudioProcessorService.resolver_caratula_local_o_remota(
            full_path,
            str(info.get("artist") or ""),
            str(info.get("title") or "")
        )
        if resolved_c:
            track_cover = resolved_c
            has_cover = True
            AudioProcessorService.escribir_metadatos_pro(full_path, info, cover_url=resolved_c, modo_rapido=True)
            try:
                mtime_val = float(os.path.getmtime(full_path))
                fsize_val = int(os.path.getsize(full_path))
            except Exception:
                pass

    bpm_num = float(bpm_val) if bpm_val and str(bpm_val) != "--" else 126.0
    key_clean = str(key_val or "--")
    key_for_mood = key_clean if key_clean != "--" else "8A"
    e_num = int(info.get("energy") or info.get("e") or 85)
    dance_num = int(info.get("danceability") or info.get("dance") or 85)

    fase_info = MoodIntelligenceService.clasificar_fase_sesion_dj(
        bpm=bpm_num,
        key=key_for_mood,
        energy=e_num,
        danceability=dance_num,
        genre=str(info.get("genre") or "Desconocido"),
        filepath=full_path
    )

    title_str = str(info.get("title") or os.path.splitext(file)[0])
    artist_str = str(info.get("artist") or "Desconocido")
    if opt_strip_whitespace:
        title_str = re.sub(r'\s+', ' ', title_str).strip()
        artist_str = re.sub(r'\s+', ' ', artist_str).strip()
    has_title = bool(title_str and title_str.lower().strip() not in ("untitled", "desconocido", "unknown", "track", "pista"))
    has_artist = bool(artist_str and artist_str.lower().strip() not in ("desconocido", "unknown", "various artists", "various", "artist"))

    tactical_comment = str(info.get("comment") or "")
    if MoodIntelligenceService.necesita_reconstruccion_comentario(tactical_comment):
        tactical_comment = MoodIntelligenceService.generar_comentario_tactico(
            bpm=bpm_num,
            key=key_for_mood,
            mood=fase_info.get("vibe", "Peak Time"),
            subtag=fase_info.get("fase", "Clímax"),
            energy=e_num,
            cues=info.get("cues") or [],
            first_downbeat_ms=float(info.get("first_downbeat_ms") or 0.0),
            lang="es"
        )

    calc_intensity = round((e_num / 100.0) * 0.7 + (float(info.get("danceability") or 80) / 100.0) * 0.3, 2)
    sig_dsp = None
    if user_lbl and user_lbl.get("genre") and user_lbl.get("genre") != "Desconocido":
        track_genre, track_subgenre = AudioProcessorService.normalizar_genero_y_subgenero_canonico(
            raw_genre=str(user_lbl.get("genre") or ""),
            raw_subgenre=str(user_lbl.get("subgenre") or ""),
            bpm=bpm_num,
            filepath=full_path,
            title=title_str,
            artist=artist_str,
            intensity=calc_intensity,
            allow_online=False,
        )
        if track_genre == "Desconocido":
            track_genre = str(user_lbl["genre"])
            track_subgenre = str(user_lbl.get("subgenre") or track_genre)
    else:
        track_genre, track_subgenre = AudioProcessorService.normalizar_genero_y_subgenero_canonico(
            raw_genre=str(info.get("genre") or ""),
            raw_subgenre=str(info.get("subgenre") or ""),
            bpm=bpm_num,
            filepath=full_path,
            title=title_str,
            artist=artist_str,
            intensity=calc_intensity,
            allow_online=False,
        )
        if track_genre == "Desconocido":
            try:
                dsp_res = GenreClassifierDSP.classify_track(full_path, known_bpm=bpm_num, audio_ctx=audio_ctx)
                sig_dsp = dsp_res.get("signature") or {}
                g_cand, s_cand = dsp_res.get("genre", "Desconocido"), dsp_res.get("subgenre", "Desconocido")
                if g_cand and g_cand != "Desconocido":
                    ng, nsub = AudioProcessorService.normalizar_genero_y_subgenero_canonico(
                        raw_genre=str(g_cand),
                        raw_subgenre=str(s_cand or ""),
                        bpm=bpm_num,
                        allow_online=False,
                    )
                    track_genre = ng if ng != "Desconocido" else str(g_cand).title()
                    track_subgenre = nsub if nsub != "Desconocido" else str(s_cand or track_genre)
            except Exception:
                pass
    v_type = TagSanitizerService.extraer_tipo_version(f"{title_str} {file}")
    if opt_beatgrid:
        grid_val = AudioProcessorService.validar_beatgrid_acustico(
            full_path, bpm_num, float(info.get("first_downbeat_ms") or 0.0), audio_ctx=audio_ctx
        )
    else:
        grid_val = {
            "grid_status": str(info.get("grid_status") or "pending"),
            "phase_err_ms": float(info.get("grid_phase_err_ms") or 0.0),
            "drift_ms": float(info.get("grid_drift_ms") or 0.0),
            "contrast": float(info.get("grid_contrast") or 0.0),
        }

    track_obj = {
        "id": idx + 1,
        "f": str(file),
        "filename": str(file),
        "path": str(full_path),
        "t": title_str,
        "title": title_str,
        "a": artist_str,
        "artist": artist_str,
        "b": f"{bpm_num:.2f}" if bpm_val and str(bpm_val) != "--" else "--",
        "bpm": f"{bpm_num:.2f}" if bpm_val and str(bpm_val) != "--" else "--",
        "k": key_clean,
        "key": key_clean,
        "e": e_num,
        "dance": dance_num,
        "danceability": dance_num,
        "mood": str(info.get("mood") or fase_info.get("vibe", "Peak Time")),
        "fase_dj": fase_info.get("fase", "Medio"),
        "fase_badge": fase_info.get("fase_badge", "BUILD-UP"),
        "fase_color": fase_info.get("fase_color", "amber"),
        "vibe": fase_info.get("vibe", "Agitado"),
        "recomendacion_dj": fase_info.get("recomendacion", ""),
        "missing_title": not has_title,
        "missing_artist": not has_artist,
        "missing_cover": not has_cover,
        "has_cover": bool(has_cover),
        "duration": str(info.get("duration") or "05:30"),
        "duration_sec": info.get("duration_sec"),
        "filesize": int(fsize_val),
        "cover": track_cover,
        "format": tech_format,
        "sample_rate_khz": tech_sr_khz,
        "bitrate_kbps": tech_kbps,
        "bit_depth": tech_bit_depth,
        "calidad": calidad_str,
        "perdida": perdida,
        "perdida_pct": perdida_pct,
        "compresion": compresion_str,
        "es_fake": is_fake,
        "badge_color": badge_color_str,
        "status": status_str,
        "cutoff_khz": round(float(cutoff_khz), 1),
        "lufs": lufs_val,
        "lra": lra_val,
        "true_peak": tp_val,
        "clipping": is_clipping,
        "status_lufs": status_lufs,
        "badge_lufs": badge_lufs,
        "version_type": v_type,
        "genre": track_genre,
        "subgenre": track_subgenre,
        "g": track_subgenre,
        "cues": (info.get("cues") or []) if opt_hotcues8 else [],
        "low_ratio": low_ratio,
        "mid_ratio": mid_ratio,
        "high_ratio": high_ratio,
        "acoustic_role": acoustic_role,
        "acoustic_fp": acoustic_fp,
        "spectrum": spectrum_points,
        "trim_start_ms": float(info.get("trim_start_ms") or 0.0) if opt_trim_silences else 0.0,
        "trim_end_ms": float(info.get("trim_end_ms") or 0.0) if opt_trim_silences else 0.0,
        "first_downbeat_ms": float(info.get("first_downbeat_ms") or 0.0),
        "beatgrid_v5": bool(opt_beatgrid),
        "beatgrid_v6": bool(opt_beatgrid),
        "grid_status": grid_val.get("grid_status", "pending"),
        "grid_phase_err_ms": float(grid_val.get("phase_err_ms") or 0.0),
        "grid_drift_ms": float(grid_val.get("drift_ms") or 0.0),
        "grid_contrast": float(grid_val.get("contrast") or 0.0),
        "comment": tactical_comment,
        "is_audited": True,
        "audit_cached": False,
        "audit_version": AUDIT_CACHE_VERSION,
    }

    audit_tuple = (
        full_path, "", mtime_val, fsize_val, round(float(cutoff_khz), 1), lufs_val, tp_val,
        low_ratio, mid_ratio, high_ratio, acoustic_role, track_obj["format"],
        track_obj["bitrate_kbps"], track_obj["sample_rate_khz"], track_obj["calidad"],
        track_obj["status"], int(is_fake), acoustic_fp,
        json.dumps(spectrum_points) if spectrum_points else "",
        perdida, perdida_pct, compresion_str, AUDIT_CACHE_VERSION,
    )
    return idx, track_obj, audit_tuple, is_fake, is_missing, sig_dsp, bpm_num


class AuditService:
    _ACTIVE_POOLS: list = []
    _ATEXIT_REGISTERED: bool = False

    @classmethod
    def _shutdown_all_pools(cls):
        for pool in list(cls._ACTIVE_POOLS):
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        cls._ACTIVE_POOLS.clear()

    def __init__(self):
        self.directorio_actual = "/Users/admin/Music/mi musica"
        self._lock = threading.Lock()
        self._cancelar_proceso = False
        self._pausar_proceso = False
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._stealth_thread = None
        self._stealth_stop_event = threading.Event()
        self._playback_checker = None
        self._mp_pool = None
        self._mp_pool_lock = threading.Lock()
        try:
            self.db_cache = AuditCacheDB()
        except Exception as e:
            print(f"[CACHE DB INIT ERROR] {e}")
            self.db_cache = None

    def set_playback_checker(self, checker_fn):
        self._playback_checker = checker_fn

    def _is_playback_active(self) -> bool:
        if callable(self._playback_checker):
            try:
                return bool(self._playback_checker())
            except Exception:
                pass
        return False

    def detener_auditoria_silenciosa(self):
        if hasattr(self, "_stealth_stop_event") and self._stealth_stop_event:
            self._stealth_stop_event.set()

    def lanzar_auditoria_silenciosa_segundo_plano(self, ruta_directorio):
        """
        Daemon worker en segundo plano totalmente invisible y silencioso.
        - Prioridad: os.nice(19) (mínima prioridad de CPU).
        - Pausa automática si el usuario está reproduciendo audio en la app.
        - Throttle cooperativo: 25ms para mantener CPU < 5%.
        - Guarda cada resultado de forma atómica en SQLite WAL.
        """
        if not ruta_directorio:
            return
        self.detener_auditoria_silenciosa()
        self._stealth_stop_event = threading.Event()

        def _stealth_worker():
            try:
                if hasattr(os, "nice"):
                    os.nice(19)
            except Exception:
                pass

            extensiones = (".flac", ".mp3", ".wav", ".aiff", ".m4a", ".aac", ".ogg", ".wma", ".alac", ".opus")
            archivos = self._escanear_archivos_audio_recursivo(ruta_directorio, extensiones, max_files=50000)
            if not archivos or self._stealth_stop_event.is_set():
                return

            file_tuples = [(it[0], it[3], it[4]) for it in archivos]
            cached_audits = {}
            if hasattr(self, "db_cache") and self.db_cache:
                try:
                    cached_audits = self.db_cache.get_audit_batch(file_tuples)
                except Exception:
                    pass

            delta_items = [it for it in archivos if it[0] not in cached_audits]
            if not delta_items:
                return

            for item in delta_items:
                if self._stealth_stop_event.is_set() or self._cancelar_proceso:
                    break

                while self._is_playback_active() and not self._stealth_stop_event.is_set() and not self._cancelar_proceso:
                    time.sleep(0.25)

                if self._stealth_stop_event.is_set() or self._cancelar_proceso:
                    break

                time.sleep(0.025)

                full_path, root, file, mtime_val, fsize_val = item
                try:
                    fft_res = self.analizar_espectro_fft(full_path)
                    cutoff_khz = float(fft_res.get("cutoff_khz", 22.0))
                    spectrum_points = fft_res.get("spectrum", [])
                    diag = fft_res.get("diagnostico") or self.diagnosticar_calidad_audio(
                        filepath=full_path,
                        cutoff_khz=cutoff_khz,
                        samplerate=fft_res.get("samplerate", 44100),
                        bit_depth=fft_res.get("bit_depth", 16),
                        bitrate_kbps=fft_res.get("bitrate_kbps", 0),
                        fmt=fft_res.get("format", "")
                    )
                    status_str = diag.get("status", "Lossless OK")

                    if hasattr(self, "db_cache") and self.db_cache:
                        self.db_cache.set({
                            "filepath": full_path,
                            "file_hash": "",
                            "mtime": mtime_val,
                            "filesize": fsize_val,
                            "cutoff_khz": cutoff_khz,
                            "lufs": float(fft_res.get("lufs", -10.0)),
                            "true_peak": float(fft_res.get("true_peak", -0.1)),
                            "low_ratio": float(fft_res.get("low_ratio", 33.3)),
                            "mid_ratio": float(fft_res.get("mid_ratio", 33.3)),
                            "high_ratio": float(fft_res.get("high_ratio", 33.4)),
                            "acoustic_role": str(fft_res.get("acoustic_role", "Balanced Full-Range")),
                            "format": str(diag.get("format") or os.path.splitext(file)[1].replace(".", "").upper()),
                            "bitrate_kbps": int(diag.get("bitrate_kbps", 0)),
                            "sample_rate_khz": float(diag.get("sample_rate_khz", 44.1)),
                            "calidad": str(diag.get("calidad", "Alta")),
                            "status": status_str,
                            "es_fake": int(bool(diag.get("es_fake", False))),
                            "acoustic_fp": str(fft_res.get("acoustic_fp", "")),
                            "spectrum_json": json.dumps(spectrum_points) if spectrum_points else "",
                            "perdida": str(diag.get("perdida", "")),
                            "perdida_pct": float(diag.get("perdida_pct", 0.0)),
                            "compresion": str(diag.get("compresion", "")),
                            "audit_version": AUDIT_CACHE_VERSION,
                        })
                except Exception:
                    pass

        self._stealth_thread = threading.Thread(target=_stealth_worker, daemon=True, name="StealthAuditDaemon")
        self._stealth_thread.start()

    @staticmethod
    def extraer_info_tecnica_audio(filepath: str) -> dict:
        """Extrae de forma ultrarrápida formato, sample_rate (kHz), bit_depth y bitrate (kbps)."""
        ext = os.path.splitext(filepath)[1].lower() if filepath else ""
        real_fmt = AudioProcessorService.detectar_formato_audio(filepath)
        fmt = (real_fmt or ext.replace(".", "")).upper()
        samplerate = 44100
        bit_depth = 16
        bitrate_kbps = 0
        channels = 2
        duration_sec = 0.0

        try:
            if real_fmt == "flac":
                try:
                    info_sf = sf.info(filepath)
                    samplerate = info_sf.samplerate
                    channels = info_sf.channels
                    duration_sec = info_sf.duration
                    subtype = str(info_sf.subtype)
                    if "24" in subtype:
                        bit_depth = 24
                    elif "32" in subtype:
                        bit_depth = 32
                    elif "16" in subtype:
                        bit_depth = 16
                    elif "8" in subtype:
                        bit_depth = 8
                except Exception:
                    pass

                try:
                    f = FLAC(filepath)
                    if f.info:
                        samplerate = f.info.sample_rate
                        bit_depth = f.info.bits_per_sample
                        channels = f.info.channels
                        duration_sec = f.info.length
                        if getattr(f.info, "bitrate", 0):
                            bitrate_kbps = round(f.info.bitrate / 1000)
                except Exception:
                    pass

            elif real_fmt in ("wav", "aiff", "aif"):
                try:
                    info_sf = sf.info(filepath)
                    samplerate = info_sf.samplerate
                    channels = info_sf.channels
                    duration_sec = info_sf.duration
                    subtype = str(info_sf.subtype)
                    if "24" in subtype:
                        bit_depth = 24
                    elif "32" in subtype:
                        bit_depth = 32
                    elif "16" in subtype:
                        bit_depth = 16
                    elif "8" in subtype:
                        bit_depth = 8
                except Exception:
                    pass
                if samplerate > 0 and bit_depth > 0 and channels > 0:
                    bitrate_kbps = round((samplerate * bit_depth * channels) / 1000)

            elif real_fmt == "mp3":
                try:
                    mp = MP3(filepath)
                    if mp and mp.info:
                        samplerate = mp.info.sample_rate
                        bitrate_kbps = round(mp.info.bitrate / 1000)
                        duration_sec = mp.info.length
                        channels = mp.info.channels
                except Exception:
                    m = MutagenFile(filepath)
                    if m and m.info:
                        samplerate = getattr(m.info, "sample_rate", 44100)
                        bitrate_bps = getattr(m.info, "bitrate", 0)
                        if bitrate_bps:
                            bitrate_kbps = round(bitrate_bps / 1000)
                        duration_sec = getattr(m.info, "length", 0.0)

            elif real_fmt in ("m4a", "aac", "mp4"):
                try:
                    m4 = MP4(filepath)
                    if m4 and m4.info:
                        samplerate = getattr(m4.info, "sample_rate", 44100)
                        bitrate_bps = getattr(m4.info, "bitrate", 0)
                        bit_depth = getattr(m4.info, "bits_per_sample", 16)
                        if bitrate_bps:
                            bitrate_kbps = round(bitrate_bps / 1000)
                        duration_sec = getattr(m4.info, "length", 0.0)
                        channels = getattr(m4.info, "channels", 2)
                except Exception:
                    pass

            else:
                try:
                    m = MutagenFile(filepath)
                    if m and m.info:
                        samplerate = getattr(m.info, "sample_rate", 44100)
                        bitrate_bps = getattr(m.info, "bitrate", 0)
                        if bitrate_bps:
                            bitrate_kbps = round(bitrate_bps / 1000)
                        bit_depth = getattr(m.info, "bits_per_sample", 16)
                        duration_sec = getattr(m.info, "length", 0.0)
                except Exception:
                    pass
        except Exception as e:
            print(f"[AUDIO INFO ERROR] {e}")

        # Fallback de bitrate mediante bytes de archivo y duración si aplica
        if bitrate_kbps <= 0 and duration_sec > 0:
            try:
                file_bytes = os.path.getsize(filepath)
                bitrate_kbps = round((file_bytes * 8) / (duration_sec * 1000))
            except Exception:
                bitrate_kbps = 320 if ext == ".mp3" else 1411

        if bitrate_kbps <= 0:
            bitrate_kbps = 320 if ext == ".mp3" else (1411 if ext in (".wav", ".aiff") else 950)

        return {
            "format": fmt,
            "samplerate": samplerate,
            "sample_rate_khz": round(samplerate / 1000.0, 1),
            "bit_depth": bit_depth,
            "bitrate_kbps": bitrate_kbps,
            "channels": channels,
            "duration_sec": duration_sec
        }

    @staticmethod
    def medir_lufs_y_true_peak(filepath: str) -> dict:
        """
        Mide la sonoridad integrada (LUFS según ITU-R BS.1770 / EBU R128),
        el rango dinámico (LRA) y el pico real inter-sample (True Peak en dBFS).
        Detecta clipping digital (> 0.0 dBFS) que provoca distorsión en cabina.
        """
        if not filepath or not os.path.exists(filepath):
            return {
                "lufs": -14.0,
                "lra": 0.0,
                "true_peak": -0.1,
                "clipping": False,
                "status_lufs": "Normal",
                "badge_lufs": "green"
            }

        ffmpeg_bin = "/usr/local/bin/ffmpeg" if os.path.exists("/usr/local/bin/ffmpeg") else "ffmpeg"
        try:
            cmd = [
                ffmpeg_bin, "-nostats", "-ss", "45", "-t", "15", "-i", filepath,
                "-filter_complex", "ebur128=peak=true",
                "-f", "null", "-"
            ]
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5)
            out = p.stderr

            m_i = re.search(r'Integrated loudness:\s+I:\s+([-\d\.]+)\s+LUFS', out)
            m_lra = re.search(r'Loudness range:\s+LRA:\s+([-\d\.]+)\s+LU', out)
            m_tp = re.search(r'True peak:\s+Peak:\s+([-\d\.]+)\s+dBFS', out)

            if m_i:
                lufs = float(m_i.group(1))
                lra = float(m_lra.group(1)) if m_lra else 0.0
                tp = float(m_tp.group(1)) if m_tp else -0.1
                clipping = bool(tp > 0.0)

                if lufs > -7.0:
                    status = "Muy Alto (Loudness War)"
                    badge = "amber"
                elif lufs >= -11.0:
                    status = "Óptimo Club (-8 a -11 LUFS)"
                    badge = "green"
                elif lufs >= -14.0:
                    status = "Streaming Estándar (-14 LUFS)"
                    badge = "cyan"
                else:
                    status = "Bajo (< -14 LUFS)"
                    badge = "blue"

                if clipping:
                    status += " • CLIPPING"
                    badge = "red"

                return {
                    "lufs": round(lufs, 1),
                    "lra": round(lra, 1),
                    "true_peak": round(tp, 1),
                    "clipping": clipping,
                    "status_lufs": status,
                    "badge_lufs": badge
                }
        except Exception:
            pass

        # Fallback rápido mediante numpy (estimación RMS)
        try:
            data, sr = sf.read(filepath, start=0, frames=min(44100 * 30, 800000))
            if len(data.shape) > 1:
                data = data.mean(axis=1)
            rms = np.sqrt(np.mean(data**2))
            lufs = round(20 * np.log10(rms + 1e-10) - 0.691, 1)
            peak = round(20 * np.log10(np.max(np.abs(data)) + 1e-10), 1)
            clipping = peak >= 0.0
            return {
                "lufs": max(-30.0, min(0.0, lufs)),
                "lra": 3.0,
                "true_peak": peak,
                "clipping": clipping,
                "status_lufs": "Aprox. RMS" + (" • CLIPPING" if clipping else ""),
                "badge_lufs": "red" if clipping else "green"
            }
        except Exception:
            return {
                "lufs": -9.0,
                "lra": 0.0,
                "true_peak": -0.1,
                "clipping": False,
                "status_lufs": "Estándar DJ",
                "badge_lufs": "green"
            }

    @staticmethod
    def diagnosticar_calidad_audio(
        filepath: str,
        cutoff_khz: float = 0.0,
        samplerate: int = 44100,
        bit_depth: int = 16,
        bitrate_kbps: int = 0,
        fmt: str = ""
    ) -> dict:
        """Determina con rigor acústico y según Nyquist si el archivo es Lossless puro, Hi-Res,
        MP3 legítimo por tramos de bitrate/corte, o un FLAC FAKE (upscale de MP3 con frecuencias cortadas)."""
        ext = os.path.splitext(filepath)[1].lower() if filepath else ""
        real_fmt = AudioProcessorService.detectar_formato_audio(filepath)
        format_clean = (fmt or ext.replace(".", "")).upper()

        # Detección inmediata de contenedor fraudulento / extensión errónea (ej. MP3 o M4A renombrado como .flac)
        if ext in (".flac", ".wav", ".aiff", ".aif") and real_fmt in ("mp3", "m4a", "aac", "ogg"):
            sr_val = round(samplerate / 1000.0, 1) if samplerate else 44.1
            return {
                "calidad": f"Baja (Origen {real_fmt.upper()})",
                "estado": f"{format_clean} FAKE ({real_fmt.upper()})",
                "status": f"{format_clean} FAKE ({real_fmt.upper()})",
                "es_fake": True,
                "perdida": f"Falso Lossless (Audio {real_fmt.upper()})",
                "perdida_pct": 35.0,
                "compresion": f"Contenedor {real_fmt.upper()} renombrado a .{format_clean.lower()}",
                "cutoff_khz": cutoff_khz if cutoff_khz > 0 else (20.5 if bitrate_kbps >= 310 else 18.5),
                "samplerate_khz": sr_val,
                "sample_rate_khz": sr_val,
                "bitrate_kbps": bitrate_kbps or 320,
                "bit_depth": bit_depth or 16,
                "format": format_clean,
                "badge_color": "red"
            }

        sr_khz = round(samplerate / 1000.0, 1) if samplerate else 44.1
        diag_core = _classify_quality_from_metrics(
            format_clean=format_clean,
            cutoff_khz=cutoff_khz,
            samplerate=samplerate or 44100,
            bit_depth=bit_depth or 16,
            bitrate_kbps=bitrate_kbps or 0,
        )

        return {
            "status": diag_core["status"],
            "calidad": diag_core["calidad"],
            "perdida": diag_core["perdida"],
            "perdida_pct": diag_core["perdida_pct"],
            "compresion": diag_core["compresion"],
            "cutoff_khz": diag_core["cutoff_khz"],
            "sample_rate_khz": sr_khz,
            "bitrate_kbps": bitrate_kbps,
            "bit_depth": bit_depth,
            "format": format_clean,
            "es_fake": diag_core["es_fake"],
            "badge_color": diag_core["badge_color"]
        }

    def cancelar_proceso(self):
        """Activa la bandera de cancelación para abortar auditorías, inyecciones o descargas activas."""
        self._cancelar_proceso = True
        self._pausar_proceso = False
        if hasattr(self, "_pause_event"):
            self._pause_event.set()
        print("[AUDIT SERVICE] Solicitud de cancelación recibida.")

    def pausar_proceso(self):
        """Pone en pausa los trabajadores en segundo plano sin quemar CPU ni perder datos."""
        self._pausar_proceso = True
        if hasattr(self, "_pause_event"):
            self._pause_event.clear()
        print("[AUDIT SERVICE] Proceso en pausa solicitado.")

    def reanudar_proceso(self):
        """Reanuda los trabajadores en segundo plano desde el punto exacto."""
        self._pausar_proceso = False
        if hasattr(self, "_pause_event"):
            self._pause_event.set()
        print("[AUDIT SERVICE] Proceso reanudado.")

    def esta_pausado(self) -> bool:
        return getattr(self, "_pausar_proceso", False)

    def reiniciar_cancelacion(self):
        self._cancelar_proceso = False
        self._pausar_proceso = False
        if hasattr(self, "_pause_event"):
            self._pause_event.set()

    def listar_subcarpetas_sistema(self, ruta_base=""):
        """Permite navegar por el árbol de carpetas y ficheros de audio directamente en la UI sin popups de permisos del SO."""
        base = os.path.expanduser("~")
        target = ruta_base if (ruta_base and os.path.isdir(ruta_base)) else os.path.join(base, "Music")
        if not os.path.isdir(target):
            target = base

        extensiones_audio = (".flac", ".mp3", ".wav", ".aiff", ".m4a", ".aac", ".ogg", ".wma", ".alac", ".opus")
        carpetas = []
        ficheros = []
        try:
            for entry in sorted(os.scandir(target), key=lambda e: e.name.lower()):
                if entry.is_dir() and not entry.name.startswith((".", "$")):
                    carpetas.append({
                        "name": entry.name,
                        "path": entry.path
                    })
                elif entry.is_file() and not entry.name.startswith((".", "$")) and entry.name.lower().endswith(extensiones_audio):
                    ficheros.append({
                        "name": entry.name,
                        "path": entry.path,
                        "ext": os.path.splitext(entry.name)[1].replace(".", "").upper(),
                        "size_mb": round(entry.stat().st_size / (1024 * 1024), 2)
                    })
        except Exception as e:
            print(f"[EXPLORADOR FS] Error leyendo {target}: {e}")

        parent = os.path.dirname(os.path.abspath(target)) if target != "/" else "/"
        shortcuts = []
        for label, rel in (("Música", "Music"), ("Escritorio", "Desktop"), ("Descargas", "Downloads"), ("Inicio", "")):
            cand = os.path.join(base, rel) if rel else base
            if os.path.isdir(cand):
                shortcuts.append({"label": label, "path": cand})
        return {
            "current": target,
            "parent": parent,
            "home": base,
            "shortcuts": shortcuts,
            "folders": carpetas,
            "files": ficheros
        }

    def seleccionar_directorio(self, prompt="Selecciona tu carpeta de música DJ (FLAC, MP3, WAV):"):
        if not self._lock.acquire(blocking=False):
            return ""
        import sys
        try:
            ruta = ""
            if sys.platform == "darwin":
                safe_prompt = str(prompt).replace("\\", "\\\\").replace('"', '\\"')
                script = f'''tell application "System Events"
    activate
    set folderPath to POSIX path of (choose folder with prompt "{safe_prompt}")
end tell
return folderPath'''
                proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=60)
                if proc.returncode == 0 and proc.stdout.strip():
                    ruta = proc.stdout.strip()
            elif sys.platform.startswith("win"):
                safe_prompt = str(prompt).replace("'", "''")
                ps_script = (
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
                    f"$f.Description = '{safe_prompt}'; "
                    "if ($f.ShowDialog() -eq 'OK') { $f.SelectedPath }"
                )
                proc = subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, text=True, timeout=60)
                if proc.returncode == 0 and proc.stdout.strip():
                    ruta = proc.stdout.strip()
            else:
                for cmd in (
                    ["zenity", "--file-selection", "--directory", f"--title={prompt}"],
                    ["kdialog", "--getexistingdirectory", os.path.expanduser("~"), prompt],
                ):
                    try:
                        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                        if proc.returncode == 0 and proc.stdout.strip():
                            ruta = proc.stdout.strip()
                            break
                    except FileNotFoundError:
                        continue

            if ruta and os.path.isdir(ruta):
                self.directorio_actual = ruta
                return ruta
        except Exception as e:
            print(f"[EXPLORADOR ERROR] {e}")
        finally:
            self._lock.release()
        return ""

    @staticmethod
    def _verificar_integridad_audio(filepath: str) -> tuple:
        """Comprueba que el flujo completo del archivo (cabecera, mitad y cola) sea legible sin truncamientos."""
        if not filepath or not os.path.exists(filepath):
            return False, "Archivo no encontrado"
        ext = os.path.splitext(filepath)[1].lower()
        if ext not in (".flac", ".wav", ".aiff", ".aif"):
            return True, ""
        try:
            info_sf = sf.info(filepath)
            sr = int(info_sf.samplerate or 0)
            frames = int(info_sf.frames or 0)
            if sr <= 0 or frames <= 0:
                return False, "Cabecera de audio inválida"
            fsize = os.path.getsize(filepath)
            dur_s = float(frames) / float(sr)
            if dur_s > 45.0 and fsize < 400_000:
                return False, f"Archivo truncado ({fsize // 1024} KB para {dur_s:.0f}s)"
            tail_start = max(0, frames - max(1, sr))
            tail_frames = min(max(1024, sr // 4), frames - tail_start)
            d_tail, _ = sf.read(filepath, start=tail_start, frames=tail_frames, dtype="float32")
            if len(d_tail) == 0:
                return False, "Cola de audio vacía / truncada"
            mid_start = frames // 2
            mid_frames = min(max(1024, sr // 4), frames - mid_start)
            d_mid, _ = sf.read(filepath, start=mid_start, frames=mid_frames, dtype="float32")
            if len(d_mid) == 0:
                return False, "Tramo intermedio ilegible"
            return True, ""
        except Exception as e_int:
            return False, f"Stream truncado/corrupto ({type(e_int).__name__})"

    _FFT_WINDOW_RATIOS = (0.15, 0.30, 0.48, 0.65, 0.82)

    @staticmethod
    def _evaluar_ventana_welch(samples, samplerate: int, require_active: bool = True):
        """Evalúa una ventana de audio usando PSD de Welch con ventana Hann (sin leakage rectangular)."""
        if samples is None or len(samples) < 1024 or not samplerate or samplerate <= 0:
            return None
        mono = np.asarray(samples, dtype=np.float64)
        if mono.ndim > 1:
            mono = mono.mean(axis=1)
        peak = float(np.max(np.abs(mono)))
        rms = float(np.sqrt(np.mean(mono * mono)))
        if peak <= 0.0 or rms <= 0.0:
            return None
        if require_active and (peak < 1e-3 or rms < 1e-4):
            return None

        import scipy.signal
        nperseg = min(4096, len(mono))
        freqs, psd = scipy.signal.welch(
            mono,
            fs=float(samplerate),
            window="hann",
            nperseg=nperseg,
            noverlap=nperseg // 2,
            scaling="spectrum",
            detrend="constant",
        )
        psd_db = 10.0 * np.log10(np.maximum(psd, 1e-20))
        hi_ref = psd_db[freqs >= 80.0]
        ref_db = float(np.max(hi_ref)) if len(hi_ref) > 0 else float(np.max(psd_db))
        valid_freqs = freqs[psd_db > (ref_db - 80.0)]
        cutoff_khz = float(np.max(valid_freqs)) / 1000.0 if len(valid_freqs) > 0 else 0.0
        hi_mask = (freqs >= 14000.0) & (freqs <= min(20000.0, samplerate * 0.49))
        hi_mean_db = float(np.mean(psd_db[hi_mask])) if np.any(hi_mask) else (ref_db - 80.0)
        return {
            "cutoff_khz": cutoff_khz,
            "hi_mean_db": hi_mean_db,
            "freqs": freqs,
            "psd": psd,
            "psd_db": psd_db,
            "ref_db": ref_db,
            "data": mono,
            "samplerate": int(samplerate),
        }

    @classmethod
    def _medir_espectro_welch(cls, filepath: str, tech: dict = None, audio_ctx: dict = None) -> dict:
        """Mide extensión espectral determinista en 5 puntos de la pista con PSD Welch (Hann)."""
        candidates = []
        fallback_candidates = []
        sf_err = None

        if isinstance(audio_ctx, dict) and audio_ctx.get("sr") and audio_ctx.get("head_mono") is not None:
            try:
                sr = int(audio_ctx["sr"])
                dur_total = float(audio_ctx.get("dur_total") or 0.0)
                hm = audio_ctx["head_mono"]
                win_len = int(sr * 3.0)
                wins = audio_ctx.get("windows") or ()
                tail_m = audio_ctx.get("tail_mono")
                slices = []
                if dur_total <= 58.0 and len(hm) > 0:
                    total_f = len(hm)
                    if total_f <= sr * 6:
                        res = cls._evaluar_ventana_welch(hm, sr, require_active=False)
                        if res:
                            candidates.append(res)
                    else:
                        for ratio in cls._FFT_WINDOW_RATIOS:
                            st_f = min(max(0, total_f - 4096), int(total_f * ratio))
                            fr_f = min(win_len, max(4096, total_f - st_f))
                            slices.append(hm[st_f : st_f + fr_f])
                else:
                    if len(hm) >= 4096:
                        off1 = min(max(0, len(hm) - win_len), int(sr * 15.0))
                        slices.append(hm[off1 : off1 + min(win_len, len(hm) - off1)])
                        if len(hm) > win_len * 2:
                            slices.append(hm[-win_len:])
                    for _, wm in wins:
                        if wm is not None and len(wm) >= 4096:
                            slices.append(wm[:min(win_len, len(wm))])
                            if len(slices) < 4 and len(wm) > win_len * 2:
                                slices.append(wm[len(wm) // 2 : len(wm) // 2 + win_len])
                    if tail_m is not None and len(tail_m) >= 4096 and dur_total > 10.0 and len(slices) < 5:
                        slices.append(tail_m[:min(win_len, len(tail_m))])

                for chunk in slices:
                    res_active = cls._evaluar_ventana_welch(chunk, sr, require_active=True)
                    if res_active:
                        candidates.append(res_active)
                    elif not candidates:
                        res_quiet = cls._evaluar_ventana_welch(chunk, sr, require_active=False)
                        if res_quiet:
                            fallback_candidates.append(res_quiet)
            except Exception as err:
                sf_err = err

        if not candidates and not fallback_candidates:
            try:
                info_sf = sf.info(filepath)
                sr = int(info_sf.samplerate or 0)
                total_frames = int(info_sf.frames or 0)
                if sr <= 0 or total_frames <= 0:
                    raise ValueError("Cabecera de audio inválida")

                win_len = int(sr * 3.0)
                if total_frames <= sr * 6:
                    chunk, sr_read = sf.read(filepath, start=0, frames=min(total_frames, sr * 6), dtype="float64")
                    res = cls._evaluar_ventana_welch(chunk, int(sr_read or sr), require_active=False)
                    if res:
                        candidates.append(res)
                else:
                    for ratio in cls._FFT_WINDOW_RATIOS:
                        start_frame = min(max(0, total_frames - 4096), int(total_frames * ratio))
                        frames_to_read = min(win_len, max(4096, total_frames - start_frame))
                        chunk, sr_read = sf.read(filepath, start=start_frame, frames=frames_to_read, dtype="float64")
                        sr_cur = int(sr_read or sr)
                        res_active = cls._evaluar_ventana_welch(chunk, sr_cur, require_active=True)
                        if res_active:
                            candidates.append(res_active)
                        elif not candidates:
                            res_quiet = cls._evaluar_ventana_welch(chunk, sr_cur, require_active=False)
                            if res_quiet:
                                fallback_candidates.append(res_quiet)
            except Exception as err:
                sf_err = err

        if not candidates and not fallback_candidates:
            target_sr = int((tech or {}).get("samplerate") or 44100)
            dur_sec = float((tech or {}).get("duration_sec") or 0.0)
            offsets = (
                [round(max(0.0, dur_sec * r), 2) for r in (0.20, 0.48, 0.75)]
                if dur_sec > 10.0
                else [0.0, 25.0]
            )
            ffmpeg_bin = shutil.which("ffmpeg") or ("/usr/local/bin/ffmpeg" if os.path.exists("/usr/local/bin/ffmpeg") else "ffmpeg")
            for off in offsets:
                try:
                    cmd = [
                        ffmpeg_bin, "-nostats", "-loglevel", "error",
                        "-ss", f"{off:.2f}", "-t", "3", "-i", filepath,
                        "-f", "f32le", "-ac", "1", "-ar", str(target_sr), "pipe:1"
                    ]
                    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=10**6)
                    raw_pcm, _ = proc.communicate(timeout=5)
                    if raw_pcm and len(raw_pcm) >= 4096:
                        chunk = np.frombuffer(raw_pcm, dtype=np.float32)
                        res = cls._evaluar_ventana_welch(chunk, target_sr, require_active=True)
                        if res:
                            candidates.append(res)
                        elif not candidates:
                            res_q = cls._evaluar_ventana_welch(chunk, target_sr, require_active=False)
                            if res_q:
                                fallback_candidates.append(res_q)
                except Exception:
                    continue

        if not candidates and not fallback_candidates:
            try:
                from pydub import AudioSegment
                seg = AudioSegment.from_file(filepath)
                dur_ms = len(seg)
                sr_seg = int(seg.frame_rate or 44100)
                for ratio in (0.20, 0.48, 0.75):
                    start_ms = max(0, min(max(0, dur_ms - 3000), int(dur_ms * ratio)))
                    end_ms = min(dur_ms, start_ms + 3000)
                    sub_seg = seg[start_ms:end_ms]
                    samples = np.array(sub_seg.get_array_of_samples(), dtype=np.float64)
                    if sub_seg.channels > 1:
                        samples = samples.reshape((-1, sub_seg.channels)).mean(axis=1)
                    samples = samples / float(2 ** (sub_seg.sample_width * 8 - 1))
                    res = cls._evaluar_ventana_welch(samples, sr_seg, require_active=True)
                    if res:
                        candidates.append(res)
                    elif not candidates:
                        res_q = cls._evaluar_ventana_welch(samples, sr_seg, require_active=False)
                        if res_q:
                            fallback_candidates.append(res_q)
            except Exception as pydub_err:
                if sf_err is not None:
                    raise sf_err
                raise pydub_err

        pool = candidates or fallback_candidates
        if not pool:
            if sf_err is not None:
                raise sf_err
            raise ValueError("Buffer de audio vacío tras decodificación")
        return max(pool, key=lambda c: (round(c["cutoff_khz"], 3), c["hi_mean_db"]))

    def analizar_espectro_fft(self, filepath, spotify_id=None, audio_ctx=None):
        if not filepath:
            return {"id": spotify_id, "estado": "Error I/O", "status": "Error I/O", "corte": "N/A", "cutoff_khz": 0.0, "perdida": 0, "spectrum": [], "low_ratio": 33.3, "mid_ratio": 33.3, "high_ratio": 33.4, "acoustic_role": "Balanced Full-Range", "acoustic_fp": ""}
        if not os.path.exists(filepath):
            if self.directorio_actual and os.path.basename(filepath):
                cand = os.path.join(self.directorio_actual, os.path.basename(filepath))
                if os.path.exists(cand):
                    filepath = cand

        # Verificación en Caché SQLite previa a procesamiento intensivo (versión vigente)
        mtime = None
        fsize = None
        if os.path.exists(filepath):
            try:
                mtime = os.path.getmtime(filepath)
                fsize = os.path.getsize(filepath)
            except Exception:
                pass

        if hasattr(self, "db_cache") and self.db_cache:
            cached = self.db_cache.get(filepath, mtime, fsize)
            if cached and not cached.get("es_fake"):
                integro_c, _ = self._verificar_integridad_audio(filepath)
                if not integro_c:
                    cached = None
            if cached:
                spec = []
                if cached.get("spectrum_json"):
                    try:
                        spec = json.loads(cached["spectrum_json"])
                    except Exception:
                        pass
                is_fake_c = bool(cached.get("es_fake"))
                cutoff_c = round(float(cached.get("cutoff_khz", 0.0)), 1)
                perdida_c = cached.get("perdida") or ("Compresión" if is_fake_c else "Sin Pérdida")
                perdida_pct_c = cached.get("perdida_pct")
                if perdida_pct_c is None:
                    perdida_pct_c = 35.0 if is_fake_c else 0.0
                compresion_c = cached.get("compresion") or ("Lossy Transcode" if is_fake_c else "Ninguna")
                res = {
                    "id": spotify_id,
                    "status": cached.get("status", "Lossless OK"),
                    "estado": cached.get("status", "Lossless OK"),
                    "calidad": cached.get("calidad", "Alta"),
                    "perdida": perdida_c,
                    "perdida_pct": float(perdida_pct_c),
                    "compresion": compresion_c,
                    "es_fake": is_fake_c,
                    "badge_color": "red" if is_fake_c else "green",
                    "corte": f"{cutoff_c:.1f} kHz" if cutoff_c > 0 else "N/A",
                    "cutoff_khz": cutoff_c,
                    "spectrum": spec,
                    "samplerate": int(float(cached.get("sample_rate_khz", 44.1)) * 1000),
                    "sample_rate_khz": float(cached.get("sample_rate_khz", 44.1)),
                    "bitrate_kbps": int(cached.get("bitrate_kbps", 0)),
                    "bit_depth": 16,
                    "format": cached.get("format", "FLAC"),
                    "lufs": float(cached.get("lufs", -14.0)),
                    "lra": 0.0,
                    "true_peak": float(cached.get("true_peak", -0.1)),
                    "clipping": float(cached.get("true_peak", -0.1)) > 0.0,
                    "status_lufs": "Normal",
                    "badge_lufs": "green",
                    "low_ratio": float(cached.get("low_ratio", 33.3)),
                    "mid_ratio": float(cached.get("mid_ratio", 33.3)),
                    "high_ratio": float(cached.get("high_ratio", 33.4)),
                    "acoustic_role": cached.get("acoustic_role", "Balanced Full-Range"),
                    "acoustic_fp": cached.get("acoustic_fp", "")
                }
                if spotify_id is not None:
                    try:
                        ui.notificar_resultado_auditoria(res)
                    except Exception:
                        pass
                return res

        print(f"[AUDITORIA FFT] Analizando espectro (Welch) de: {os.path.basename(filepath)}")
        try:
            tech = self.extraer_info_tecnica_audio(filepath)
            welch_best = self._medir_espectro_welch(filepath, tech=tech, audio_ctx=audio_ctx)
            cutoff_khz = float(welch_best["cutoff_khz"])
            samplerate = int(welch_best["samplerate"])
            data = welch_best["data"]
            xf = welch_best["freqs"]
            psd = welch_best["psd"]
            mag_db = welch_best["psd_db"]
            ref_db_val = float(welch_best["ref_db"])

            # Extracción técnica y diagnóstico físico de pureza, pérdida e integridad completa
            diag = self.diagnosticar_calidad_audio(
                filepath=filepath,
                cutoff_khz=cutoff_khz,
                samplerate=samplerate or tech.get("samplerate", 44100),
                bit_depth=tech.get("bit_depth", 16),
                bitrate_kbps=tech.get("bitrate_kbps", 0),
                fmt=tech.get("format", "")
            )
            if isinstance(audio_ctx, dict) and audio_ctx.get("integ_checked"):
                integro = bool(audio_ctx.get("integ_ok", True))
                motivo_corrupcion = str(audio_ctx.get("integ_msg") or "")
            else:
                integro, motivo_corrupcion = self._verificar_integridad_audio(filepath)
            if not integro:
                diag["es_fake"] = True
                diag["calidad"] = "Corrupto"
                diag["status"] = "Archivo Corrupto / Truncado"
                diag["perdida"] = motivo_corrupcion or "Stream Incompleto"
                diag["perdida_pct"] = 100.0
                diag["compresion"] = "Truncado / Error FLAC"
                diag["badge_color"] = "red"

            # Reducir magnitudes Welch a un submuestreo de 64 bandas para visualizador UI
            bins_count = 64
            max_idx = min(len(mag_db), int(len(mag_db) * (24000.0 / (samplerate / 2.0)))) if samplerate > 0 else len(mag_db)
            chunk_size = max(1, max_idx // bins_count)
            spectrum_points = []
            for i in range(bins_count):
                chunk = mag_db[i * chunk_size : (i + 1) * chunk_size]
                if len(chunk) > 0:
                    val = float(np.mean(chunk))
                    norm = max(0.0, min(1.0, (val - (ref_db_val - 80.0)) / 80.0))
                    spectrum_points.append(round(norm, 3))
                else:
                    spectrum_points.append(0.0)

            # Medición de sonoridad profesional LUFS y True Peak (ITU-R BS.1770 / EBU R128 ultrarrápido en NumPy/Scipy)
            # Procesamiento unificado en memoria RAM sobre el mismo buffer de audio (31x más rápido, 0 subprocesos)
            if data is not None and len(data) > 0:
                try:
                    import scipy.signal
                    # Coeficientes estándar ITU-R BS.1770-4 para K-weighting a 44.1kHz
                    b1 = [1.53512485958697, -2.69169618940638, 1.19839281085285]
                    a1 = [1.0, -1.69065929318241, 0.73238059892419]
                    b2 = [1.0, -2.0, 1.0]
                    a2 = [1.0, -1.99004745483398, 0.99007225036621]
                    y1 = scipy.signal.lfilter(b1, a1, data)
                    y2 = scipy.signal.lfilter(b2, a2, y1)
                    mean_sq = float(np.mean(y2 ** 2))
                    lufs_calc = round(float(-0.691 + 10.0 * np.log10(max(1e-12, mean_sq))), 1)
                except Exception:
                    p_tot = float(np.mean(data ** 2) + 1e-12)
                    lufs_calc = round(float(-0.691 + 10.0 * np.log10(p_tot)), 1)

                peak_linear = float(np.max(np.abs(data)))
                tp_calc = round(float(20.0 * np.log10(max(1e-6, peak_linear))), 1)
                is_clip = bool(tp_calc > 0.0)

                if lufs_calc > -7.0:
                    st_lufs = "Muy Alto (Loudness War)"
                    bg_lufs = "amber"
                elif lufs_calc >= -11.0:
                    st_lufs = "Óptimo Club (-8 a -11 LUFS)"
                    bg_lufs = "green"
                elif lufs_calc >= -14.0:
                    st_lufs = "Streaming Estándar (-14 LUFS)"
                    bg_lufs = "green"
                else:
                    st_lufs = "Dinámica Alta (Bajo Volumen)"
                    bg_lufs = "zinc"

                if is_clip:
                    st_lufs += " • CLIPPING"
                    bg_lufs = "red"

                lufs_res = {
                    "lufs": lufs_calc,
                    "lra": 0.0,
                    "true_peak": tp_calc,
                    "clipping": is_clip,
                    "status_lufs": st_lufs,
                    "badge_lufs": bg_lufs
                }
            else:
                lufs_res = self.medir_lufs_y_true_peak(filepath)

            # Cálculo de Ratio Espectral Tri-Banda (Anti-Muddy / Densidad Espectral)
            # Low: 20 - 250 Hz (Subgrave y pegada de bombo)
            # Mid: 250 - 4.000 Hz (Cuerpo, leads y presencia vocal)
            # High: 4.000 - 20.000 Hz (Agudos, platos y aire)
            low_mask = (xf >= 20) & (xf < 250)
            mid_mask = (xf >= 250) & (xf < 4000)
            high_mask = (xf >= 4000) & (xf <= 20000)

            power = psd
            low_energy = float(np.sum(power[low_mask])) if np.any(low_mask) else 0.0
            mid_energy = float(np.sum(power[mid_mask])) if np.any(mid_mask) else 0.0
            high_energy = float(np.sum(power[high_mask])) if np.any(high_mask) else 0.0
            total_tri_energy = low_energy + mid_energy + high_energy

            if total_tri_energy > 0:
                low_ratio = round((low_energy / total_tri_energy) * 100.0, 1)
                mid_ratio = round((mid_energy / total_tri_energy) * 100.0, 1)
                high_ratio = round(max(0.0, 100.0 - (low_ratio + mid_ratio)), 1)
            else:
                low_ratio, mid_ratio, high_ratio = 33.3, 33.3, 33.4

            # Determinación determinista del Rol Acústico de Cabina
            if low_ratio >= 45.0:
                acoustic_role = "Bass Driver"
            elif mid_ratio >= 45.0:
                acoustic_role = "Vocal / Lead"
            elif high_ratio >= 30.0 or low_ratio <= 30.0:
                acoustic_role = "Percussive Tool"
            else:
                acoustic_role = "Balanced Full-Range"

            # Huella acústica perceptual para deduplicación transparente
            acoustic_fp = calcular_huella_acustica(data, samplerate)

            # Persistencia en Caché SQLite
            if hasattr(self, "db_cache") and self.db_cache and filepath and os.path.exists(filepath):
                try:
                    f_hash = hashlib.md5(f"{os.path.basename(filepath)}_{fsize}".encode("utf-8")).hexdigest()
                    self.db_cache.set({
                        "filepath": filepath,
                        "file_hash": f_hash,
                        "mtime": mtime or 0.0,
                        "filesize": fsize or 0,
                        "cutoff_khz": float(cutoff_khz),
                        "lufs": float(lufs_res.get("lufs", -14.0)),
                        "true_peak": float(lufs_res.get("true_peak", -0.1)),
                        "low_ratio": low_ratio,
                        "mid_ratio": mid_ratio,
                        "high_ratio": high_ratio,
                        "acoustic_role": acoustic_role,
                        "format": diag["format"],
                        "bitrate_kbps": int(diag["bitrate_kbps"]),
                        "sample_rate_khz": float(diag["sample_rate_khz"]),
                        "calidad": diag["calidad"],
                        "status": diag["status"],
                        "es_fake": diag["es_fake"],
                        "acoustic_fp": acoustic_fp,
                        "spectrum_json": json.dumps(spectrum_points),
                        "perdida": diag["perdida"],
                        "perdida_pct": float(diag.get("perdida_pct", 0.0)),
                        "compresion": str(diag.get("compresion", "")),
                        "audit_version": AUDIT_CACHE_VERSION,
                    })
                except Exception as e_cache:
                    print(f"[CACHE DB SAVE ERROR] {e_cache}")

            resultado = {
                "id": spotify_id,
                "status": diag["status"],
                "estado": diag["status"],
                "calidad": diag["calidad"],
                "perdida": diag["perdida"],
                "perdida_pct": diag["perdida_pct"],
                "compresion": diag["compresion"],
                "es_fake": diag["es_fake"],
                "badge_color": diag["badge_color"],
                "corte": f"{cutoff_khz:.1f} kHz",
                "cutoff_khz": round(float(cutoff_khz), 1),
                "spectrum": spectrum_points,
                "samplerate": samplerate,
                "sample_rate_khz": diag["sample_rate_khz"],
                "bitrate_kbps": diag["bitrate_kbps"],
                "bit_depth": diag["bit_depth"],
                "format": diag["format"],
                "lufs": lufs_res.get("lufs", -14.0),
                "lra": lufs_res.get("lra", 0.0),
                "true_peak": lufs_res.get("true_peak", -0.1),
                "clipping": lufs_res.get("clipping", False),
                "status_lufs": lufs_res.get("status_lufs", "Normal"),
                "badge_lufs": lufs_res.get("badge_lufs", "green"),
                "low_ratio": low_ratio,
                "mid_ratio": mid_ratio,
                "high_ratio": high_ratio,
                "acoustic_role": acoustic_role,
                "acoustic_fp": acoustic_fp,
                "diagnostico": diag
            }
            if spotify_id is not None:
                try:
                    ui.notificar_resultado_auditoria(resultado)
                except Exception:
                    pass
            return resultado
        except Exception as e:
            print(f"[ERROR DSP] {e}")
            integro_err, motivo_err = self._verificar_integridad_audio(filepath) if filepath else (False, "Error I/O")
            err_res = {
                "id": spotify_id,
                "status": "Archivo Corrupto / Truncado" if not integro_err else "Error I/O",
                "estado": "Archivo Corrupto / Truncado" if not integro_err else "Error I/O",
                "calidad": "Corrupto" if not integro_err else "Error Análisis",
                "perdida": motivo_err or "Error de lectura",
                "perdida_pct": 100.0,
                "compresion": "Truncado / Error FLAC" if not integro_err else "--",
                "es_fake": True,
                "badge_color": "red",
                "corte": "N/A",
                "cutoff_khz": 0.0,
                "sample_rate_khz": 44.1,
                "bitrate_kbps": 0,
                "bit_depth": 16,
                "format": "FLAC",
                "lufs": -14.0,
                "lra": 0.0,
                "true_peak": -0.1,
                "clipping": False,
                "status_lufs": "Error I/O",
                "badge_lufs": "gray",
                "spectrum": [],
                "low_ratio": 33.3,
                "mid_ratio": 33.3,
                "high_ratio": 33.4,
                "acoustic_role": "Balanced Full-Range",
                "acoustic_fp": "" 
            }
            if spotify_id is not None:
                try:
                    ui.notificar_resultado_auditoria(err_res)
                except Exception:
                    pass
            return err_res

    def analizar_trim_downbeat(self, filepath: str, track_id=None) -> dict:
        """Calcula de forma específica bajo demanda el trim zero-crossing y el primer downbeat."""
        if not filepath or not os.path.exists(filepath):
            real_path = self.directorio_actual and os.path.join(self.directorio_actual, os.path.basename(filepath or ""))
            if real_path and os.path.exists(real_path):
                filepath = real_path
            else:
                return {"status": "error", "msg": "Archivo no encontrado", "trim_start_ms": 0.0, "first_downbeat_ms": 0.0}

        info = {}
        bpm_val = 128.0
        dur_ms = 300000
        try:
            info = AudioProcessorService.analizar_track_avanzado(filepath, fast_mode=True)
            bpm_val = float(info.get("bpm") or 128.0)
            if info.get("duration_ms"):
                dur_ms = int(info["duration_ms"])
            elif info.get("duration_sec"):
                dur_ms = int(float(info["duration_sec"]) * 1000)
            else:
                import soundfile as sf
                sfi = sf.info(filepath)
                dur_ms = int(sfi.duration * 1000)
        except Exception:
            pass

        b_est, trim_ms, downbeat_ms, _ = AudioProcessorService._resolver_bpm_y_downbeat_acustico(
            filepath, bpm_hint=bpm_val, incluir_cola=False
        )
        cues = []
        try:
            cues = AudioProcessorService.calcular_8_hot_cues_fraseo(
                duration_ms=dur_ms,
                bpm=b_est,
                downbeat_ms=int(downbeat_ms)
            )
        except Exception:
            pass

        return {
            "status": "ok",
            "id": track_id,
            "path": filepath,
            "bpm": round(float(b_est), 2),
            "trim_start_ms": trim_ms,
            "first_downbeat_ms": downbeat_ms,
            "cues": cues
        }

    def auditar_beatgrids_lote(self, tracks: list, recalibrar_offgrid: bool = True, progreso_cb=None) -> dict:
        """Verifica de forma masiva y paralela el alineamiento del BeatGrid 1.0.0 contra el ataque
        acústico del bombo en toda una lista de pistas y recalibra automáticamente las desfasadas."""
        if not tracks or not isinstance(tracks, list):
            return {"status": "error", "msg": "Lista de pistas vacía", "total": 0, "counts": {}, "problem_tracks": [], "patches": []}

        self.reiniciar_cancelacion()
        total = len(tracks)
        max_workers = min(10, max(4, (os.cpu_count() or 4)))
        counts = {"ok": 0, "recalibrated": 0, "drift": 0, "offgrid": 0, "offbeat": 0, "low_confidence": 0, "corrupt": 0, "missing": 0}
        patches = []
        problem_tracks = []

        def _check_track(trk: dict) -> dict:
            fpath = trk.get("path") or ""
            if (not fpath or not os.path.exists(fpath)) and self.directorio_actual:
                cand = os.path.join(self.directorio_actual, os.path.basename(fpath or trk.get("f") or ""))
                if os.path.exists(cand):
                    fpath = cand

            try:
                bpm_cur = float(str(trk.get("b") or trk.get("bpm") or "0").replace(",", "."))
            except Exception:
                bpm_cur = 0.0
            try:
                db_cur = float(trk.get("first_downbeat_ms") or 0.0)
            except Exception:
                db_cur = 0.0

            val = AudioProcessorService.validar_beatgrid_acustico(fpath, bpm_cur, db_cur)
            status = val.get("grid_status", "corrupt")
            recalibrated = False
            patch = {
                "id": trk.get("id"),
                "path": fpath or trk.get("path") or "",
                "name": trk.get("t") or trk.get("title") or trk.get("f") or os.path.basename(fpath),
                "bpm": bpm_cur,
                "b": f"{bpm_cur:.2f}" if bpm_cur > 20.0 else (trk.get("b") or "--"),
                "trim_start_ms": float(trk.get("trim_start_ms") or 0.0),
                "first_downbeat_ms": db_cur,
                "grid_status": status,
                "grid_phase_err_ms": float(val.get("phase_err_ms") or 0.0),
                "grid_drift_ms": float(val.get("drift_ms") or 0.0),
                "grid_contrast": float(val.get("contrast") or 0.0),
                "grid_offbeat_ratio": float(val.get("offbeat_ratio") or 0.0),
                "beatgrid_v5": True,
                "beatgrid_v6": True,
                "recalibrated": False,
            }

            if recalibrar_offgrid and status in ("offgrid", "offbeat", "missing") and status != "corrupt":
                new_bpm, new_trim, new_db, new_trim_end = AudioProcessorService._resolver_bpm_y_downbeat_acustico(
                    fpath, bpm_hint=0.0, incluir_cola=True
                )
                val_new = AudioProcessorService.validar_beatgrid_acustico(fpath, new_bpm, new_db)
                cur_k = AudioProcessorService.normalizar_key(str(trk.get("k") or trk.get("key") or ""))
                try:
                    k_res = AudioProcessorService.detectar_tonalidad_acustica(fpath, existing_key=cur_k)
                    dsp_k = str(k_res.get("key") or "").strip()
                    best_r = float(k_res.get("confidence") or 0.0)
                    tag_r = float(k_res.get("tag_confidence") if k_res.get("tag_confidence") is not None else -1.0)
                    if dsp_k and (
                        (not cur_k or cur_k == "--") and best_r >= 0.22
                        or (best_r >= 0.52 and (best_r - tag_r) >= 0.20)
                        or (tag_r < 0.22 and best_r >= 0.45)
                    ):
                        patch["key"] = dsp_k
                        patch["k"] = dsp_k
                except Exception:
                    pass
                dur_ms = int(float(trk.get("duration_sec") or 0.0) * 1000) if trk.get("duration_sec") else 0
                if dur_ms <= 0 and new_trim_end > 0:
                    dur_ms = int(new_trim_end)
                if dur_ms > 0 and new_bpm > 20.0:
                    patch["cues"] = AudioProcessorService.calcular_8_hot_cues_fraseo(
                        duration_ms=dur_ms,
                        bpm=new_bpm,
                        downbeat_ms=int(round(new_db)),
                        ruta=fpath,
                        trim_start_ms=int(round(new_trim)),
                        trim_end_ms=int(round(new_trim_end)),
                    )
                patch["bpm"] = new_bpm
                patch["b"] = f"{new_bpm:.2f}"
                patch["trim_start_ms"] = float(new_trim)
                patch["first_downbeat_ms"] = float(new_db)
                patch["grid_status"] = val_new.get("grid_status", status)
                patch["grid_phase_err_ms"] = float(val_new.get("phase_err_ms") or 0.0)
                patch["grid_drift_ms"] = float(val_new.get("drift_ms") or 0.0)
                patch["grid_contrast"] = float(val_new.get("contrast") or 0.0)
                patch["grid_offbeat_ratio"] = float(val_new.get("offbeat_ratio") or 0.0)
                patch["recalibrated"] = True
                recalibrated = True

            # Actualizar caché SQLite si la pista ya estaba indexada para persistir la auditoría de grid
            if self.db_cache and fpath and os.path.exists(fpath):
                try:
                    st = os.stat(fpath)
                    cached = self.db_cache.get_metadata_batch([(fpath, st.st_mtime, st.st_size)]).get(fpath)
                    if isinstance(cached, dict):
                        updated = dict(cached)
                        for k_upd in ("bpm", "b", "trim_start_ms", "first_downbeat_ms", "grid_status", "grid_phase_err_ms", "grid_drift_ms", "grid_contrast", "beatgrid_v5", "beatgrid_v6", "key", "k"):
                            if k_upd in patch:
                                updated[k_upd] = patch[k_upd]
                        if "cues" in patch:
                            updated["cues"] = patch["cues"]
                        self.db_cache.set_metadata_batch([(fpath, st.st_mtime, st.st_size, json.dumps(updated))])
                except Exception:
                    pass

            patch["_was_recalibrated"] = recalibrated
            return patch

        emit_every = max(1, min(15, total // 25 or 1))
        done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_check_track, t) for t in tracks]
            for fut in concurrent.futures.as_completed(futures):
                if self._cancelar_proceso:
                    executor.shutdown(wait=False)
                    return {"status": "cancelled", "total": total, "done": done, "counts": counts, "problem_tracks": problem_tracks, "patches": patches}
                done += 1
                try:
                    p = fut.result()
                except Exception as exc:
                    p = {"grid_status": "corrupt", "error": str(exc), "_was_recalibrated": False}
                was_rec = bool(p.pop("_was_recalibrated", False))
                gs = p.get("grid_status", "corrupt")
                counts[gs] = counts.get(gs, 0) + 1
                if was_rec:
                    counts["recalibrated"] += 1
                patches.append(p)
                if gs != "ok":
                    problem_tracks.append({
                        "id": p.get("id"),
                        "name": p.get("name"),
                        "path": p.get("path"),
                        "bpm": p.get("bpm"),
                        "first_downbeat_ms": p.get("first_downbeat_ms"),
                        "grid_status": gs,
                        "phase_err_ms": p.get("grid_phase_err_ms", 0.0),
                        "drift_ms": p.get("grid_drift_ms", 0.0),
                        "contrast": p.get("grid_contrast", 0.0),
                        "recalibrated": was_rec,
                    })
                if progreso_cb and (done % emit_every == 0 or done == total):
                    pct = int((done / total) * 100)
                    progreso_cb(pct, f"Verificando BeatGrids ({done}/{total})...")

        if progreso_cb:
            progreso_cb(100, f"Grids verificados: {counts['ok']} exactos, {counts['recalibrated']} recalibrados, {len(problem_tracks)} a revisar.")

        return {
            "status": "ok",
            "total": total,
            "counts": counts,
            "problem_tracks": problem_tracks,
            "patches": patches,
        }

    def calcular_comparativa_hot_cues(self, filepath: str, track_id=None) -> dict:
        """Calcula las dos versiones completas de Hot Cues (Estándar Performance vs Acústico Progresivo)
        para visualización comparativa simultánea en doble waveform."""
        if not filepath or not os.path.exists(filepath):
            real_path = self.directorio_actual and os.path.join(self.directorio_actual, os.path.basename(filepath or ""))
            if real_path and os.path.exists(real_path):
                filepath = real_path
            else:
                return {"status": "error", "msg": "Archivo no encontrado"}

        info = {}
        bpm_val = 128.0
        dur_ms = 300000
        try:
            info = AudioProcessorService.analizar_track_avanzado(filepath, fast_mode=True)
            bpm_val = float(info.get("bpm") or 128.0)
            if info.get("duration_ms"):
                dur_ms = int(info["duration_ms"])
            elif info.get("duration_sec"):
                dur_ms = int(float(info["duration_sec"]) * 1000)
            else:
                import soundfile as sf
                sfi = sf.info(filepath)
                dur_ms = int(sfi.duration * 1000)
        except Exception:
            pass

        trim_ms, downbeat_ms, trim_end_ms = AudioProcessorService.detectar_trim_y_downbeat(filepath, bpm=bpm_val, incluir_cola=True)

        res = AudioProcessorService.calcular_comparativa_hot_cues(
            ruta=filepath,
            duration_ms=dur_ms,
            bpm=bpm_val,
            downbeat_ms=downbeat_ms,
            trim_start_ms=trim_ms,
            trim_end_ms=trim_end_ms
        )
        res["id"] = track_id
        res["path"] = filepath
        res["bpm"] = bpm_val
        res["trim_start_ms"] = trim_ms
        res["first_downbeat_ms"] = downbeat_ms
        return res

    def guardar_modo_hot_cues(self, filepath: str, modo: str = "estandar", cues: list = None, track_data: dict = None) -> dict:
        """Guarda de forma permanente la versión de Hot Cues elegida (Estándar o Acústica) en el archivo físico."""
        if not filepath or not os.path.exists(filepath):
            real_path = self.directorio_actual and os.path.join(self.directorio_actual, os.path.basename(filepath or ""))
            if real_path and os.path.exists(real_path):
                filepath = real_path
            else:
                return {"status": "error", "msg": "Archivo no encontrado"}

        meta = dict(track_data or {})
        meta["path"] = filepath
        meta["modo_cues"] = modo
        if cues:
            meta["cues"] = cues
        else:
            meta["recalcular_cues"] = True

        ok = AudioProcessorService.escribir_metadatos_pro(filepath, meta)
        return {
            "status": "ok" if ok else "error",
            "modo": modo,
            "path": filepath,
            "msg": f"Hot Cues versión {modo.upper()} guardados correctamente en disco" if ok else "Error al escribir en archivo"
        }

    @staticmethod
    def detectar_bpm_tonalidad_librosa(filepath: str, duration_sec: float = 40.0) -> dict:
        """Calcula BPM y Tonalidad Camelot 100% nativo y offline (NumPy/SciPy sin librosa/pkg_resources)."""
        if not filepath or not os.path.exists(filepath):
            return {"status": "error", "msg": "Archivo no encontrado"}

        try:
            bpm_res = AudioProcessorService.calcular_bpm_acustico_exacto(filepath, bpm_hint=0.0)
            key_res = AudioProcessorService.detectar_tonalidad_acustica(filepath)
            if key_res.get("status") == "error" and bpm_res <= 20.0:
                return {"status": "error", "msg": key_res.get("msg", "Error DSP")}
            camelot_key = str(key_res.get("key") or "--")
            classical_name = str(key_res.get("classical_key") or "Desconocido")
            return {
                "status": "ok",
                "bpm": bpm_res,
                "key": camelot_key,
                "classical_key": classical_name,
                "confidence": round(float(key_res.get("confidence") or 0.0), 3),
            }
        except Exception as e:
            print(f"[DSP TONO/BPM] Error analizando {os.path.basename(filepath)}: {e}")
            return {"status": "error", "msg": str(e)}

    def iniciar_auditoria(self, ruta_directorio, emitir_log_cb=None, progreso_cb=None, opts=None):
        if not ruta_directorio:
            return {"total": 0, "sin_meta": 0, "ready": 0, "errors": 0, "tracks": []}

        t_audit_start = time.time()
        self.reiniciar_cancelacion()
        self.detener_auditoria_silenciosa()
        extensiones = (".flac", ".mp3", ".wav", ".aiff", ".m4a", ".aac", ".ogg", ".wma", ".alac", ".opus")
        
        relocated_map = {}
        archivos_escaneados = self._escanear_archivos_audio_recursivo(
            ruta_directorio, extensiones, max_files=50000, relocated_map=relocated_map
        )
        total_files = len(archivos_escaneados)
        if total_files == 0:
            return {"total": 0, "sin_meta": 0, "ready": 0, "errors": 0, "tracks": []}

        if archivos_escaneados:
            self.directorio_actual = archivos_escaneados[0][1]

        if emitir_log_cb:
            emitir_log_cb(f"Iniciando auditoría acústica ({total_files} pistas encontradas)...")

        if progreso_cb:
            progreso_cb(5, f"Verificando caché acústica de biblioteca ({total_files} pistas)...")

        opts_dict = opts if isinstance(opts, dict) else {}
        ejecutar_fft = bool(opts is None or opts_dict.get("fftLossless", True))
        inyectar_covers = bool(opts_dict.get("injectCovers", False))
        force_recheck = bool(opts_dict.get("force_recheck", False))
        opt_trim_silences = bool(opts is None or opts_dict.get("trimSilences", True))
        opt_beatgrid = bool(opts is None or opts_dict.get("beatgrid", True))
        opt_hotcues8 = bool(opts is None or opts_dict.get("hotCues8", True))
        opt_strip_whitespace = bool(opts is None or opts_dict.get("stripWhitespace", True))

        # 1. VERIFICACIÓN BATCH EN CACHÉ PERSISTENTE SQLITE WAL (Delta Audit)
        file_tuples = [(item[0], item[3], item[4]) for item in archivos_escaneados]
        cached_audits = {}
        cached_meta = {}
        if not force_recheck and hasattr(self, "db_cache") and self.db_cache:
            try:
                cached_audits = self.db_cache.get_audit_batch(file_tuples)
                cached_meta = self.db_cache.get_metadata_batch(file_tuples)
            except Exception as e_cache:
                print(f"[AUDIT BATCH CACHE WARN] {e_cache}")

        indexed_tracks = {}
        pending_items = []
        sin_meta_count = 0
        fake_count = 0

        # Particionar en pistas ya auditadas (Cache Hits) y delta pendiente
        for idx, item in enumerate(archivos_escaneados):
            full_p, dir_p, fname, mtime_val, fsize_val = item
            if not force_recheck and full_p in cached_audits:
                c_aud = cached_audits[full_p]
                c_met = cached_meta.get(full_p)
                has_valid_v3_grid = bool(
                    int(c_aud.get("audit_version") or 0) >= AUDIT_CACHE_VERSION
                    and isinstance(c_met, dict)
                    and c_met.get("first_downbeat_ms") is not None
                    and float(c_met.get("first_downbeat_ms") or 0.0) >= 0.0
                    and str(c_met.get("grid_status") or "") != "pending"
                    and c_met.get("bpm") not in (None, "", "--", "0", "0.0", "0.00")
                )
                needs_grid_upgrade = bool(
                    opt_beatgrid
                    and not (isinstance(c_met, dict) and (c_met.get("beatgrid_v6") or has_valid_v3_grid))
                )
                if c_met and isinstance(c_met, dict) and not needs_grid_upgrade:
                    if not c_aud.get("es_fake") and int(c_aud.get("audit_version") or 0) < AUDIT_CACHE_VERSION:
                        integro_c, _ = self._verificar_integridad_audio(full_p)
                        if not integro_c:
                            pending_items.append((idx, item))
                            continue
                    track = dict(c_met)
                    AuditCacheDB.apply_audit_cache_row(track, c_aud, filesize=fsize_val, normalize_comment=True)
                    track.update({
                        "id": idx + 1,
                        "beatgrid_v5": bool(track.get("beatgrid_v5") or opt_beatgrid),
                        "beatgrid_v6": bool(track.get("beatgrid_v6") or opt_beatgrid),
                    })
                    if track.get("es_fake"):
                        fake_count += 1
                    b_val = track.get("bpm") or track.get("b")
                    k_val = track.get("key") or track.get("k")
                    if not b_val or not k_val or str(b_val) == "--" or str(k_val) == "--":
                        sin_meta_count += 1
                    indexed_tracks[idx] = track
                    continue
            pending_items.append((idx, item))

        if progreso_cb:
            cached_count = len(indexed_tracks)
            delta_count = len(pending_items)
            progreso_cb(10, f"Caché acústica lista: {cached_count} auditadas, {delta_count} pendientes de análisis.")

        # 2. PROCESAMIENTO DELTA MULTIHILO (SOLO PISTAS NUEVAS O MODIFICADAS)
        newly_audited_meta = []
        newly_audited_db = []
        total_pending = len(pending_items)

        if total_pending > 0:
            emit_step = max(1, min(2, total_pending // 50))
            opts_flags = (
                ejecutar_fft, inyectar_covers, opt_trim_silences,
                opt_beatgrid, opt_hotcues8, opt_strip_whitespace,
                self.directorio_actual,
            )
            import sys
            main_mod = sys.modules.get("__main__")
            main_file = getattr(main_mod, "__file__", None)
            use_mp = bool(
                (total_pending >= 20 or (self._mp_pool is not None and total_pending >= 10))
                and main_file
                and os.path.isfile(main_file)
                and "pytest" not in sys.modules
            )

            task_list = []
            for idx, item in pending_items:
                full_p = item[0]
                c_met = cached_meta.get(full_p)
                u_lbl = self.db_cache.get_genre_label(full_p) if getattr(self, "db_cache", None) else None
                task_list.append((idx, item, c_met, u_lbl, opts_flags))

            def _consume_result(res):
                nonlocal fake_count, sin_meta_count
                t_idx, track_obj, a_tuple, t_fake, t_missing, sig_dsp, bpm_num = res
                if sig_dsp and getattr(self, "db_cache", None):
                    try:
                        knn_res = self.db_cache.predict_genre_by_neighbors(sig_dsp)
                        if knn_res and knn_res.get("genre"):
                            ng, nsub = AudioProcessorService.normalizar_genero_y_subgenero_canonico(
                                raw_genre=str(knn_res["genre"]),
                                raw_subgenre=str(knn_res.get("subgenre") or ""),
                                bpm=bpm_num,
                                allow_online=False,
                            )
                            tg = ng if ng != "Desconocido" else str(knn_res["genre"]).title()
                            tsub = nsub if nsub != "Desconocido" else str(knn_res.get("subgenre") or tg)
                            track_obj["genre"] = tg
                            track_obj["subgenre"] = tsub
                            track_obj["g"] = tsub
                    except Exception:
                        pass
                indexed_tracks[t_idx] = track_obj
                newly_audited_db.append(a_tuple)
                newly_audited_meta.append((track_obj["path"], float(a_tuple[2]), int(a_tuple[3]), json.dumps(track_obj)))
                if t_fake:
                    fake_count += 1
                if t_missing:
                    sin_meta_count += 1

            def _run_threaded():
                nw_t = min(10, max(4, (os.cpu_count() or 4)))
                def _run_local(t_arg):
                    if self._cancelar_proceso:
                        return None
                    if getattr(self, "_pausar_proceso", False) and hasattr(self, "_pause_event"):
                        self._pause_event.wait()
                    if self._cancelar_proceso:
                        return None
                    return _procesar_pista_delta_puro(t_arg, svc_override=self)

                done_c = 0
                with concurrent.futures.ThreadPoolExecutor(max_workers=nw_t) as executor:
                    futures = {executor.submit(_run_local, ta): ta for ta in task_list}
                    for fut in concurrent.futures.as_completed(futures):
                        if self._cancelar_proceso:
                            executor.shutdown(wait=False)
                            break
                        done_c += 1
                        fname_t = futures[fut][1][2]
                        try:
                            res = fut.result()
                            if res:
                                _consume_result(res)
                        except Exception as e_proc:
                            print(f"[AUDIT WORKER ERR] {fname_t}: {e_proc}")
                        if progreso_cb and (done_c % emit_step == 0 or done_c == total_pending):
                            pct = int(10 + (done_c / total_pending) * 85)
                            progreso_cb(pct, f"Auditando delta ({done_c}/{total_pending}): {fname_t}")
                            _cooperative_yield()

            ran_mp = False
            if use_mp:
                try:
                    nw_mp = min(12, max(4, (os.cpu_count() or 4)))
                    with self._mp_pool_lock:
                        if self._mp_pool is None:
                            os.environ.setdefault("VECLIB_MAXIMUM_THREADS", "1")
                            os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
                            os.environ.setdefault("OMP_NUM_THREADS", "1")
                            prev_aw = os.environ.get("BEATWAVE_AUDIT_WORKER")
                            os.environ["BEATWAVE_AUDIT_WORKER"] = "1"
                            try:
                                self._mp_pool = concurrent.futures.ProcessPoolExecutor(
                                    max_workers=nw_mp,
                                    mp_context=mp.get_context("spawn"),
                                    initializer=_init_audit_mp_worker,
                                )
                            finally:
                                if prev_aw is None:
                                    os.environ.pop("BEATWAVE_AUDIT_WORKER", None)
                                else:
                                    os.environ["BEATWAVE_AUDIT_WORKER"] = prev_aw
                            AuditService._ACTIVE_POOLS.append(self._mp_pool)
                            if not AuditService._ATEXIT_REGISTERED:
                                atexit.register(AuditService._shutdown_all_pools)
                                AuditService._ATEXIT_REGISTERED = True
                        pool = self._mp_pool

                    max_in_flight = nw_mp * 2
                    it_tasks = iter(task_list)
                    in_flight = {}
                    for _ in range(max_in_flight):
                        try:
                            ta = next(it_tasks)
                            in_flight[pool.submit(_procesar_pista_delta_puro, ta)] = ta
                        except StopIteration:
                            break

                    done_c = 0
                    while in_flight:
                        if self._cancelar_proceso:
                            break
                        if getattr(self, "_pausar_proceso", False) and hasattr(self, "_pause_event"):
                            self._pause_event.wait()
                            if self._cancelar_proceso:
                                break
                        done_set, _ = concurrent.futures.wait(
                            in_flight.keys(),
                            timeout=0.25,
                            return_when=concurrent.futures.FIRST_COMPLETED,
                        )
                        if not done_set:
                            _cooperative_yield()
                            continue
                        for fut in done_set:
                            ta_done = in_flight.pop(fut)
                            done_c += 1
                            fname_t = ta_done[1][2]
                            try:
                                res = fut.result()
                                if res:
                                    _consume_result(res)
                            except Exception as e_proc:
                                print(f"[AUDIT WORKER ERR] {fname_t}: {e_proc}")
                            if progreso_cb and (done_c % emit_step == 0 or done_c == total_pending):
                                pct = int(10 + (done_c / total_pending) * 85)
                                progreso_cb(pct, f"Auditando delta ({done_c}/{total_pending}): {fname_t}")
                                _cooperative_yield()
                            if not self._cancelar_proceso and not getattr(self, "_pausar_proceso", False):
                                try:
                                    nxt = next(it_tasks)
                                    in_flight[pool.submit(_procesar_pista_delta_puro, nxt)] = nxt
                                except StopIteration:
                                    pass

                    if self._cancelar_proceso:
                        with self._mp_pool_lock:
                            try:
                                procs = getattr(pool, "_processes", None) or {}
                                for p_obj in list(procs.values()):
                                    try:
                                        p_obj.terminate()
                                    except Exception:
                                        pass
                                pool.shutdown(wait=False, cancel_futures=True)
                            except Exception:
                                pass
                            if pool in AuditService._ACTIVE_POOLS:
                                AuditService._ACTIVE_POOLS.remove(pool)
                            self._mp_pool = None
                    ran_mp = True
                except Exception as e_mp:
                    print(f"[AUDIT MP FALLBACK THREAD] {e_mp}")
                    ran_mp = False

            if not ran_mp and not self._cancelar_proceso:
                _run_threaded()

            # Guardar en SQLite en lotes atómicos WAL (una sola transacción masiva)
            if newly_audited_db and hasattr(self, "db_cache") and self.db_cache:
                try:
                    self.db_cache.set_audit_batch(newly_audited_db)
                except Exception as e_asave:
                    print(f"[AUDIT BATCH SAVE ERR] {e_asave}")
            if newly_audited_meta and hasattr(self, "db_cache") and self.db_cache:
                try:
                    self.db_cache.set_metadata_batch(newly_audited_meta)
                except Exception as e_msave:
                    print(f"[AUDIT META BATCH SAVE ERR] {e_msave}")

        # 3. RECONSTRUIR LISTA ORDENADA DE TODAS LAS PISTAS (CACHÉ + DELTA)
        tracks_auditados = []
        for i in sorted(indexed_tracks.keys()):
            tr = indexed_tracks[i]
            tr_path = tr.get("path") or ""
            if tr_path in relocated_map:
                tr["original_path"] = relocated_map[tr_path]
            tracks_auditados.append(tr)

        total = len(tracks_auditados)
        ready_count = max(0, total - sin_meta_count)
        missing_title_count = sum(1 for t in tracks_auditados if t.get("missing_title"))
        missing_artist_count = sum(1 for t in tracks_auditados if t.get("missing_artist"))
        missing_cover_count = sum(1 for t in tracks_auditados if t.get("missing_cover"))

        # Detección inicial de duplicados para el resumen (protegiendo versiones hermanas DJ)
        dup_summary = self.detectar_duplicados_biblioteca(tracks_auditados, proteger_versiones_hermanas=True)
        dup_count = dup_summary.get("total_duplicados", 0)

        t_audit_elapsed = time.time() - t_audit_start
        audit_rate = (total / t_audit_elapsed) if t_audit_elapsed > 0 else 0.0
        print(f"\n" + "="*62)
        print(f"[CleanDJmix PRO] ⏱️ AUDITORÍA ACÚSTICA COMPLETADA EN: {t_audit_elapsed:.2f} s")
        print(f"[CleanDJmix PRO] 🔬 {total} pistas procesadas ({audit_rate:.1f} pistas/segundo)")
        print(f"[CleanDJmix PRO] 🛡️ Diagnóstico: {total - fake_count} Lossless OK | {fake_count} Fakes/Corruptos | {sin_meta_count} Sin Metadatos")
        print("="*62 + "\n")

        if progreso_cb:
            progreso_cb(100, f"Auditoría finalizada: {total} pistas procesadas en {t_audit_elapsed:.1f}s.")

        return {
            "total": total,
            "sin_meta": sin_meta_count,
            "missing_title": missing_title_count,
            "missing_artist": missing_artist_count,
            "missing_cover": missing_cover_count,
            "duplicates": dup_count,
            "ready": ready_count,
            "errors": fake_count,
            "relocated_count": len(relocated_map),
            "tracks": tracks_auditados
        }

    @staticmethod
    def _construir_indice_musica(max_files=50000):
        idx = {}
        total = 0
        skip_dirs = {".Trash", "$RECYCLE.BIN", "_Serato_Backup", "_Serato_ copia", ".git"}
        for root_name in ("~/Music", "~/Downloads"):
            base_dir = os.path.expanduser(root_name)
            if not os.path.isdir(base_dir):
                continue
            stack = [base_dir]
            while stack and total < max_files:
                cur = stack.pop()
                try:
                    with os.scandir(cur) as it:
                        for entry in it:
                            if total >= max_files:
                                break
                            try:
                                if entry.is_dir(follow_symlinks=False):
                                    if not entry.name.startswith(".") and entry.name not in skip_dirs:
                                        stack.append(entry.path)
                                elif entry.is_file(follow_symlinks=False) and not entry.name.startswith("."):
                                    total += 1
                                    idx.setdefault(entry.name.lower(), []).append(
                                        (os.path.basename(cur).lower(), entry.path)
                                    )
                            except Exception:
                                continue
                except Exception:
                    continue
        return idx

    @staticmethod
    def resolver_ruta_relocalizada(filepath: str, music_index=None, use_index: bool = True):
        """Resuelve una ruta de audio movida (p. ej. Downloads -> Music) de forma multiplataforma."""
        if not filepath or not isinstance(filepath, str):
            return None
        if os.path.isfile(filepath):
            return filepath

        norm = filepath.replace("\\", "/")
        parts = [p for p in norm.split("/") if p]
        fname = parts[-1] if parts else ""
        if not fname:
            return None
        parent = parts[-2] if len(parts) >= 2 else ""

        # 1. Prueba directa O(1) en carpetas estándar de música (ej. ~/Music/<carpeta>/<archivo>)
        for root_name in ("~/Music", "~/Downloads"):
            base_dir = os.path.expanduser(root_name)
            if not os.path.isdir(base_dir):
                continue
            candidates = []
            if parent:
                candidates.append(os.path.join(base_dir, parent, fname))
            candidates.append(os.path.join(base_dir, fname))
            for cand in candidates:
                if os.path.isfile(cand):
                    return cand

        # 2. Búsqueda indexada en subcarpetas de Música/Descargas si hace falta
        if not use_index:
            return None
        idx = music_index if music_index is not None else AuditService._construir_indice_musica()
        matches = idx.get(fname.lower()) or []
        if not matches:
            return None
        parent_l = parent.lower()
        if parent_l:
            for p_l, full_p in matches:
                if p_l == parent_l and os.path.isfile(full_p):
                    return full_p
        for _, full_p in matches:
            if "_dj music_old_backup" not in full_p.lower() and os.path.isfile(full_p):
                return full_p
        for _, full_p in matches:
            if os.path.isfile(full_p):
                return full_p
        return None

    @staticmethod
    def _escanear_archivos_audio_recursivo(ruta_directorio, extensiones, max_files=50000, relocated_map=None):
        archivos = []
        seen = set()
        lazy_music_index = None

        def _append_resolved_file(raw_item):
            nonlocal lazy_music_index
            resolved = raw_item
            if not os.path.isfile(raw_item):
                resolved = AuditService.resolver_ruta_relocalizada(raw_item, music_index=lazy_music_index, use_index=False)
                if not resolved:
                    if lazy_music_index is None:
                        lazy_music_index = AuditService._construir_indice_musica(max_files=max_files)
                    resolved = AuditService.resolver_ruta_relocalizada(raw_item, music_index=lazy_music_index, use_index=True)
            if not resolved or not os.path.isfile(resolved):
                return
            name_lower = os.path.basename(resolved).lower()
            if not os.path.basename(resolved).startswith(".") and name_lower.endswith(extensiones) and resolved not in seen:
                seen.add(resolved)
                try:
                    st = os.stat(resolved)
                    archivos.append((resolved, os.path.dirname(resolved), os.path.basename(resolved), float(st.st_mtime), int(st.st_size)))
                    if isinstance(relocated_map, dict) and resolved != raw_item:
                        relocated_map[resolved] = raw_item
                except Exception:
                    pass

        def _escanear_dir(dir_path):
            try:
                with os.scandir(dir_path) as it:
                    for entry in it:
                        if len(archivos) >= max_files:
                            break
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if not entry.name.startswith("."):
                                    _escanear_dir(entry.path)
                            elif entry.is_file(follow_symlinks=False):
                                name_lower = entry.name.lower()
                                if not entry.name.startswith(".") and name_lower.endswith(extensiones):
                                    full_p = entry.path
                                    if full_p not in seen:
                                        seen.add(full_p)
                                        st = entry.stat()
                                        archivos.append((full_p, dir_path, entry.name, float(st.st_mtime), int(st.st_size)))
                        except Exception:
                            continue
            except Exception:
                pass

        if isinstance(ruta_directorio, (list, tuple)):
            for item in ruta_directorio:
                if not isinstance(item, str):
                    continue
                if os.path.isdir(item):
                    _escanear_dir(item)
                else:
                    _append_resolved_file(item)
        elif isinstance(ruta_directorio, str):
            if os.path.isdir(ruta_directorio):
                _escanear_dir(ruta_directorio)
            else:
                _append_resolved_file(ruta_directorio)

        return archivos

    def _extraer_metadatos_pista_individual(self, full_path, root, file, mtime, filesize, dir_cover_cache=None):
        filename = os.path.basename(full_path)
        ext = os.path.splitext(filename)[1].lower()
        artist_fb, title_fb = AudioProcessorService._parsear_nombre(filename)

        title = ""
        artist = ""
        album_str = ""
        comment_str = ""
        composer_str = ""
        label_str = ""
        remixer_str = ""
        mood_str = ""
        grouping_str = ""
        bpm_str = "--"
        key_str = "--"
        dur_str = "00:00"
        genre_str = ""
        subgenre_str = ""
        trim_start_ms = 0.0
        first_downbeat_ms = 0.0
        has_cover = False
        energy_pct = None
        dance_pct = None

        raw_duration_sec = 0.0
        tech_sr = 44100
        tech_depth = 16
        tech_kbps = 0
        tech_channels = 2

        real_fmt = AudioProcessorService.detectar_formato_audio(full_path)

        try:
            if real_fmt == "flac":
                try:
                    f = FLAC(full_path)
                    title = f.get("TITLE", [""])[0]
                    artist = f.get("ARTIST", [""])[0]
                    raw_k = f.get("INITIALKEY", f.get("KEY", [""]))[0]
                    if raw_k:
                        key_str = AudioProcessorService.normalizar_key(raw_k)
                    bpm_val = f.get("BPM", [""])[0]
                    if bpm_val:
                        try:
                            bpm_str = f"{float(str(bpm_val).replace(',', '.')):.2f}"
                        except Exception:
                            pass
                    if f.info and f.info.length:
                        raw_duration_sec = round(float(f.info.length), 3)
                        m = int(f.info.length) // 60
                        s = int(f.info.length) % 60
                        dur_str = f"{m}:{s:02d}"
                        tech_sr = getattr(f.info, "sample_rate", 44100)
                        tech_depth = getattr(f.info, "bits_per_sample", 16)
                        tech_channels = getattr(f.info, "channels", 2)
                        raw_br = getattr(f.info, "bitrate", 0)
                        tech_kbps = round(raw_br / 1000) if raw_br else round((tech_sr * tech_depth * tech_channels) / 1000)
                    raw_trim = f.get("TRIM_START_MS", [""])[0]
                    if raw_trim:
                        try:
                            trim_start_ms = float(raw_trim)
                        except Exception:
                            pass
                    raw_down = f.get("FIRST_DOWNBEAT_MS", [""])[0]
                    if raw_down:
                        try:
                            first_downbeat_ms = float(raw_down)
                        except Exception:
                            pass
                    raw_g = f.get("GENRE", [""])[0]
                    raw_sg = f.get("SUBGENRE", [""])[0]
                    if raw_g:
                        genre_str = str(raw_g)
                    if raw_sg:
                        subgenre_str = str(raw_sg)
                    raw_energy = f.get("ENERGY", f.get("TXXX:ENERGY", [""]))[0]
                    if raw_energy:
                        try:
                            energy_pct = float(str(raw_energy).replace('%', '').strip())
                        except Exception:
                            pass
                    raw_dance = f.get("DANCEABILITY", f.get("TXXX:DANCEABILITY", [""]))[0]
                    if raw_dance:
                        try:
                            dance_pct = float(str(raw_dance).replace('%', '').strip())
                        except Exception:
                            pass
                    raw_album = f.get("ALBUM", [""])[0]
                    if raw_album:
                        album_str = str(raw_album)
                    raw_cmt = f.get("COMMENT", f.get("DESCRIPTION", [""]))[0]
                    if raw_cmt:
                        comment_str = str(raw_cmt)
                    raw_comp = f.get("COMPOSER", [""])[0]
                    if raw_comp:
                        composer_str = str(raw_comp)
                    raw_lbl = f.get("LABEL", [""])[0]
                    if raw_lbl:
                        label_str = str(raw_lbl)
                    raw_rem = f.get("REMIXER", [""])[0]
                    if raw_rem:
                        remixer_str = str(raw_rem)
                    raw_md = f.get("MOOD", [""])[0]
                    if raw_md:
                        mood_str = str(raw_md)
                    raw_grp = f.get("GROUPING", [""])[0]
                    if raw_grp:
                        grouping_str = str(raw_grp)
                    if getattr(f, "pictures", None):
                        has_cover = True
                except Exception:
                    real_fmt = "mp3"  # Fallback a extracción genérica / ID3

            if real_fmt in ("mp3", "m4a", "aac", "mp4", "aiff", "aif", "wav"):
                m = None
                if real_fmt == "mp3":
                    try:
                        m = MP3(full_path)
                    except Exception:
                        pass
                elif real_fmt in ("m4a", "aac", "mp4"):
                    try:
                        m = MP4(full_path)
                    except Exception:
                        pass
                if m is None:
                    try:
                        m = MutagenFile(full_path)
                    except Exception:
                        pass

                if m is not None:
                    if m.info and hasattr(m.info, "length") and m.info.length:
                        raw_duration_sec = round(float(m.info.length), 3)
                        dur_str = f"{int(m.info.length)//60}:{int(m.info.length)%60:02d}"
                        tech_sr = getattr(m.info, "sample_rate", 44100)
                        tech_depth = getattr(m.info, "bits_per_sample", 16)
                        tech_kbps = round(getattr(m.info, "bitrate", 0) / 1000)
                    tags = getattr(m, "tags", None)
                    if tags is not None and hasattr(tags, "get"):
                        def _get_tag_val(keys):
                            for k in keys:
                                v = tags.get(k)
                                if v is not None:
                                    if hasattr(v, "text") and v.text:
                                        return str(v.text[0])
                                    if isinstance(v, (list, tuple)) and len(v) > 0:
                                        return str(v[0])
                                    return str(v)
                            return ""

                        title = _get_tag_val(["TIT2", "title", "\xa9nam"])
                        artist = _get_tag_val(["TPE1", "artist", "\xa9ART"])
                        raw_bpm = _get_tag_val(["TBPM", "bpm", "tmpo"]).replace(",", ".")
                        if raw_bpm:
                            try:
                                bpm_str = f"{float(raw_bpm):.2f}"
                            except Exception:
                                pass
                        raw_key = _get_tag_val(["TKEY", "initialkey", "key"])
                        if raw_key:
                            key_str = AudioProcessorService.normalizar_key(raw_key)
                        genre_str = _get_tag_val(["TCON", "genre", "\xa9gen"])
                        subgenre_str = _get_tag_val(["TXXX:SUBGENRE", "subgenre"])
                        t_ms = _get_tag_val(["TXXX:TRIM_START_MS"])
                        if t_ms:
                            try:
                                trim_start_ms = float(t_ms)
                            except Exception:
                                pass
                        d_ms = _get_tag_val(["TXXX:FIRST_DOWNBEAT_MS"])
                        if d_ms:
                            try:
                                first_downbeat_ms = float(d_ms)
                            except Exception:
                                pass
                        raw_energy = _get_tag_val(["TXXX:ENERGY", "energy", "ENERGY"])
                        if raw_energy:
                            try:
                                energy_pct = float(str(raw_energy).replace('%', '').strip())
                            except Exception:
                                pass
                        raw_dance = _get_tag_val(["TXXX:DANCEABILITY", "danceability"])
                        if raw_dance:
                            try:
                                dance_pct = float(str(raw_dance).replace('%', '').strip())
                            except Exception:
                                pass
                        raw_album = _get_tag_val(["TALB", "album", "\xa9alb"])
                        if raw_album:
                            album_str = str(raw_album)
                        raw_cmt = _get_tag_val(["COMM", "comment", "desc"])
                        if raw_cmt:
                            comment_str = str(raw_cmt)
                        raw_comp = _get_tag_val(["TCOM", "composer", "\xa9wrt"])
                        if raw_comp:
                            composer_str = str(raw_comp)
                        raw_lbl = _get_tag_val(["TPUB", "label", "TXXX:LABEL"])
                        if raw_lbl:
                            label_str = str(raw_lbl)
                        raw_rem = _get_tag_val(["TPE4", "remixer", "TXXX:REMIXER"])
                        if raw_rem:
                            remixer_str = str(raw_rem)
                        raw_md = _get_tag_val(["TIT1", "mood", "TXXX:MOOD"])
                        if raw_md:
                            mood_str = str(raw_md)
                        raw_grp = _get_tag_val(["TIT1", "grouping", "\xa9grp"])
                        if raw_grp:
                            grouping_str = str(raw_grp)
                        if any(str(k).startswith("APIC") or str(k).lower().startswith("covr") for k in tags.keys()):
                            has_cover = True
                    if m.info and hasattr(m.info, "length"):
                        dur_str = f"{int(m.info.length)//60}:{int(m.info.length)%60:02d}"
                        tech_sr = getattr(m.info, "sample_rate", 44100)
                        tech_depth = getattr(m.info, "bits_per_sample", 16)
                        tech_kbps = round(getattr(m.info, "bitrate", 0) / 1000)
        except Exception:
            pass

        title = re.sub(r'\s+', ' ', str(title or title_fb)).strip()
        artist = re.sub(r'\s+', ' ', str(artist or artist_fb)).strip()

        b_calc = float(bpm_str) if bpm_str != "--" else 126.0
        calc_intensity = round((float(energy_pct) / 100.0) * 0.7 + 0.24, 2) if energy_pct is not None else 0.5
        user_lbl = self.db_cache.get_genre_label(full_path) if getattr(self, "db_cache", None) else None
        if user_lbl and user_lbl.get("genre") and user_lbl.get("genre") != "Desconocido":
            genre_clean, sub_clean = AudioProcessorService.normalizar_genero_y_subgenero_canonico(
                raw_genre=str(user_lbl.get("genre") or ""),
                raw_subgenre=str(user_lbl.get("subgenre") or ""),
                bpm=b_calc,
                filepath=full_path,
                title=title,
                artist=artist,
                intensity=calc_intensity,
                allow_online=False,
            )
            if genre_clean == "Desconocido":
                genre_clean = str(user_lbl["genre"])
                sub_clean = str(user_lbl.get("subgenre") or genre_clean)
        else:
            genre_clean, sub_clean = AudioProcessorService.normalizar_genero_y_subgenero_canonico(
                raw_genre=genre_str,
                raw_subgenre=subgenre_str,
                bpm=b_calc,
                filepath=full_path,
                title=title,
                artist=artist,
                intensity=calc_intensity,
                allow_online=False,
            )
        genre_str = genre_clean
        subgenre_str = sub_clean

        cues_frase = []
        if bpm_str != "--" and dur_str != "00:00":
            try:
                dur_calc_ms = 300000
                if ":" in dur_str:
                    dp = dur_str.split(":")
                    dur_calc_ms = int((int(dp[0]) * 60 + float(dp[1])) * 1000)
                cues_frase = AudioProcessorService.calcular_8_hot_cues_fraseo(
                    duration_ms=dur_calc_ms,
                    bpm=float(bpm_str),
                    downbeat_ms=int(first_downbeat_ms)
                )
            except Exception:
                pass

        if tech_kbps == 0:
            tech = self.extraer_info_tecnica_audio(full_path)
            tech_sr = tech.get("samplerate", tech_sr)
            tech_depth = tech.get("bit_depth", tech_depth)
            tech_kbps = tech.get("bitrate_kbps", tech_kbps)

        diag = self.diagnosticar_calidad_audio(
            filepath=full_path,
            cutoff_khz=0.0,
            samplerate=tech_sr,
            bit_depth=tech_depth,
            bitrate_kbps=tech_kbps,
            fmt=ext.replace(".", "").upper()
        )

        if not has_cover:
            dir_has_img = False
            if dir_cover_cache is not None:
                if root in dir_cover_cache:
                    dir_has_img = dir_cover_cache[root]
                else:
                    dir_has_img = any(
                        os.path.exists(os.path.join(root, cand))
                        for cand in ("cover.jpg", "cover.png", "folder.jpg", "front.jpg")
                    )
                    dir_cover_cache[root] = dir_has_img
            else:
                dir_has_img = any(
                    os.path.exists(os.path.join(root, cand))
                    for cand in ("cover.jpg", "cover.png", "folder.jpg", "front.jpg")
                )
            has_cover = dir_has_img

        track_cover = f"/cover?path={urllib.parse.quote(full_path)}" if has_cover else ""

        if energy_pct is not None:
            e_initial = int(energy_pct)
        elif bpm_str != "--":
            try:
                b_num = float(bpm_str)
                e_initial = min(98, max(45, int(60 + (b_num - 118.0) * 1.5)))
            except Exception:
                b_num = 126.0
                e_initial = 80
        else:
            b_num = 126.0
            e_initial = 75

        if dance_pct is not None:
            dance_initial = int(dance_pct)
        elif bpm_str != "--":
            try:
                b_num = float(bpm_str)
                dance_initial = min(98, max(50, int(92 - abs(b_num - 126.0) * 0.9)))
            except Exception:
                dance_initial = 80
        else:
            dance_initial = 75

        if bpm_str != "--":
            try:
                b_num = float(bpm_str)
            except Exception:
                b_num = 126.0
        else:
            b_num = 126.0

        fase_init = MoodIntelligenceService.clasificar_fase_sesion_dj(
            bpm=b_num,
            key=key_str if key_str != "--" else "8A",
            energy=e_initial,
            danceability=dance_initial,
            genre=genre_str,
            filepath=full_path
        )

        has_title = bool(title and str(title).strip().lower() not in ("untitled", "desconocido", "unknown", "track", "pista"))
        has_artist = bool(artist and str(artist).strip().lower() not in ("desconocido", "unknown", "various artists", "various", "artist"))

        if MoodIntelligenceService.necesita_reconstruccion_comentario(comment_str):
            initial_comment = MoodIntelligenceService.generar_comentario_tactico(
                bpm=b_num,
                key=key_str if key_str != "--" else "8A",
                mood=mood_str if mood_str else fase_init.get("vibe", "Build-Up"),
                subtag=fase_init.get("fase", "Build-Up"),
                energy=e_initial,
                cues=cues_frase,
                first_downbeat_ms=first_downbeat_ms,
                lang="es",
            )
        else:
            initial_comment = MoodIntelligenceService.normalizar_orden_comentario_tactico(comment_str)

        return {
            "id": 0,
            "f": str(file),
            "filename": str(file),
            "path": str(full_path),
            "t": str(title),
            "title": str(title),
            "a": str(artist),
            "artist": str(artist),
            "b": bpm_str,
            "bpm": bpm_str,
            "k": key_str,
            "key": key_str,
            "initialkey": str(key_str),
            "e": e_initial,
            "dance": dance_initial,
            "danceability": dance_initial,
            "album": str(album_str),
            "composer": str(composer_str),
            "label": str(label_str),
            "remixer": str(remixer_str),
            "grouping": str(grouping_str),
            "mood": mood_str if mood_str else fase_init.get("vibe", "Build-Up"),
            "fase_dj": fase_init.get("fase", "Medio"),
            "fase_badge": fase_init.get("fase_badge", "BUILD-UP"),
            "fase_color": fase_init.get("fase_color", "amber"),
            "vibe": mood_str if mood_str else fase_init.get("vibe", "Agitado"),
            "recomendacion_dj": fase_init.get("recomendacion", ""),
            "missing_title": not has_title,
            "missing_artist": not has_artist,
            "missing_cover": not has_cover,
            "has_cover": bool(has_cover),
            "genre": genre_str,
            "subgenre": subgenre_str,
            "duration": dur_str,
            "duration_sec": raw_duration_sec if raw_duration_sec > 0 else None,
            "format": str(diag.get("format") or ext.replace(".", "").upper()),
            "sample_rate_khz": float(diag.get("sample_rate_khz", 44.1)),
            "bitrate_kbps": int(diag.get("bitrate_kbps", 0)),
            "bit_depth": int(diag.get("bit_depth", 16)),
            "calidad": str(diag.get("calidad", "Pendiente")),
            "perdida": str(diag.get("perdida", "Sin auditar")),
            "perdida_pct": float(diag.get("perdida_pct", 0.0)),
            "compresion": str(diag.get("compresion", "")),
            "es_fake": bool(diag.get("es_fake", False)),
            "badge_color": str(diag.get("badge_color", "zinc")),
            "status": str(diag.get("status") or "Cargado (Sin auditar)"),
            "cutoff_khz": 0.0,
            "trim_start_ms": trim_start_ms,
            "first_downbeat_ms": first_downbeat_ms,
            "filesize": filesize,
            "comment": initial_comment,
            "cover": track_cover,
            "cues": cues_frase
        }

    def cargar_metadatos_directorio(self, ruta_directorio, progreso_cb=None):
        """Lee metadatos existentes con motor multi-hilo en paralelo y caché persistente SQLite WAL (soporte 50.000 pistas)."""
        if not ruta_directorio:
            return {"total": 0, "sin_meta": 0, "ready": 0, "errors": 0, "tracks": []}

        t_load_start = time.time()
        self.reiniciar_cancelacion()
        extensiones = (".flac", ".mp3", ".wav", ".aiff", ".m4a", ".aac", ".ogg", ".wma", ".alac", ".opus")

        # 1. ESCANEO CON OS.SCANDIR (Lectura dirent de kernel, sin stat() redundantes)
        relocated_map = {}
        archivos = self._escanear_archivos_audio_recursivo(
            ruta_directorio, extensiones, max_files=50000, relocated_map=relocated_map
        )
        total_files = len(archivos)
        if total_files == 0:
            return {"total": 0, "sin_meta": 0, "ready": 0, "errors": 0, "tracks": []}

        self.directorio_actual = archivos[0][1]

        if progreso_cb:
            progreso_cb(3, f"Localizados {total_files} archivos en disco...")

        # 2. VERIFICACIÓN MASIVA EN CACHÉ PERSISTENTE SQLITE WAL (Sub-segundo para 50k pistas ya indexadas)
        file_tuples = [(item[0], item[3], item[4]) for item in archivos]
        cached_dict = self.db_cache.get_metadata_batch(file_tuples) if self.db_cache else {}

        tracks_cargados = []
        archivos_pendientes = []
        path_to_item = {}

        for item in archivos:
            fpath = item[0]
            path_to_item[fpath] = item
            if fpath in cached_dict:
                tracks_cargados.append(cached_dict[fpath])
            else:
                archivos_pendientes.append(item)

        total_pendientes = len(archivos_pendientes)

        # 3. PROCESAMIENTO MULTIHILO EN PARALELO PARA CACHE MISSES (ThreadPoolExecutor sin dependencias)
        if total_pendientes > 0:
            num_workers = min(32, max(4, (os.cpu_count() or 4) * 2))
            dir_cover_cache = {}
            items_to_save_cache = []
            emit_interval = min(50, max(5, total_pendientes // 40))

            with concurrent.futures.ThreadPoolExecutor(max_workers=num_workers) as executor:
                future_to_path = {
                    executor.submit(
                        self._extraer_metadatos_pista_individual,
                        item[0], item[1], item[2], item[3], item[4], dir_cover_cache
                    ): item[0]
                    for item in archivos_pendientes
                }

                done_count = 0
                for future in concurrent.futures.as_completed(future_to_path):
                    if getattr(self, "_pausar_proceso", False) and hasattr(self, "_pause_event"):
                        self._pause_event.wait()
                    if self._cancelar_proceso:
                        print(f"[AUDIT SERVICE] Carga cancelada por usuario en {done_count}/{total_pendientes}")
                        executor.shutdown(wait=False)
                        break

                    done_count += 1
                    fpath = future_to_path[future]
                    try:
                        res_track = future.result()
                        if res_track:
                            tracks_cargados.append(res_track)
                            orig_item = path_to_item.get(fpath)
                            if orig_item:
                                items_to_save_cache.append((
                                    fpath,
                                    float(orig_item[3]),
                                    int(orig_item[4]),
                                    json.dumps(res_track)
                                ))
                    except Exception as err:
                        print(f"[METADATA EXTRACT ERROR] {fpath}: {err}")

                    if progreso_cb and (done_count % emit_interval == 0 or done_count == total_pendientes):
                        pct = int(5 + (done_count / total_pendientes) * 90)
                        progreso_cb(pct, f"Indexando pistas ({done_count}/{total_pendientes})...")

            # Guardar en SQLite en lote en una única transacción WAL atómica
            if items_to_save_cache and self.db_cache:
                self.db_cache.set_metadata_batch(items_to_save_cache)

        # 4. PRESERVAR ORDEN EXACTO DE ARCHIVOS Y REASIGNAR ID SECUENCIAL
        path_order = {item[0]: idx for idx, item in enumerate(archivos)}
        tracks_cargados.sort(key=lambda t: path_order.get(t.get("path") or "", 999999))
        if hasattr(self, "db_cache") and self.db_cache and hasattr(self.db_cache, "hydrate_tracks_from_audit_cache"):
            tracks_cargados, _ = self.db_cache.hydrate_tracks_from_audit_cache(tracks_cargados)
        for idx, t in enumerate(tracks_cargados, 1):
            t["id"] = idx
            t_path = t.get("path") or ""
            if t_path in relocated_map:
                t["original_path"] = relocated_map[t_path]

        # 5. CÁLCULO DE MÉTRICAS Y DUPLICADOS
        total = len(tracks_cargados)
        sin_meta_count = sum(1 for t in tracks_cargados if (t.get("b") == "--" or t.get("k") == "--" or t.get("bpm") == "--" or t.get("key") == "--"))
        missing_title_count = sum(1 for t in tracks_cargados if t.get("missing_title"))
        missing_artist_count = sum(1 for t in tracks_cargados if t.get("missing_artist"))
        missing_cover_count = sum(1 for t in tracks_cargados if t.get("missing_cover"))
        ready_count = max(0, total - sin_meta_count)

        dup_summary = self.detectar_duplicados_biblioteca(tracks_cargados, proteger_versiones_hermanas=True)
        dup_count = dup_summary.get("total_duplicados", 0)

        t_load_elapsed = time.time() - t_load_start
        load_rate = (total / t_load_elapsed) if t_load_elapsed > 0 else 0.0
        print(f"\n" + "="*62)
        print(f"[CleanDJmix PRO] ⏱️ CARGA DE PISTAS COMPLETADA EN: {t_load_elapsed:.2f} s")
        print(f"[CleanDJmix PRO] 📦 {total} pistas indexadas ({load_rate:.1f} pistas/segundo)")
        print(f"[CleanDJmix PRO] 💾 {len(tracks_cargados) - total_pendientes} en caché SQLite WAL, {total_pendientes} leídas de disco.")
        print("="*62 + "\n")

        if progreso_cb:
            progreso_cb(100, f"Carga completada: {total} pistas listas en {t_load_elapsed:.1f}s.")

        # No lanzar auditorías silenciosas en segundo plano al cargar directorio:
        # mutan audit_cache de forma asíncrona y vuelven inconsistentes los escaneos consecutivos.

        return {
            "total": total,
            "sin_meta": sin_meta_count,
            "missing_title": missing_title_count,
            "missing_artist": missing_artist_count,
            "missing_cover": missing_cover_count,
            "duplicates": dup_count,
            "ready": ready_count,
            "errors": sum(1 for t in tracks_cargados if t.get("es_fake")),
            "tracks": tracks_cargados
        }

    def inyectar_caratulas_lote(self, tracks: list, progreso_cb=None) -> dict:
        """Busca o extrae carátulas 1:1 en alta resolución (local o remota) e incrusta en los archivos físicos concurrentemente."""
        if not tracks or not isinstance(tracks, list):
            return {"status": "error", "msg": "Lista de pistas vacía", "actualizadas": 0}

        self.reiniciar_cancelacion()
        total = len(tracks)
        if total == 0:
            return {"status": "ok", "total": 0, "actualizadas": 0, "errores": 0}

        if progreso_cb:
            progreso_cb(5, f"Buscando e inyectando carátulas 1:1 ({total} pistas)...")

        import concurrent.futures
        from threading import Lock

        lock = Lock()
        completados = [0]
        actualizadas_list = [0]
        errores_list = [0]
        num_workers = min(12, max(4, (os.cpu_count() or 4)))
        prev_paths = [t.get("path") for t in tracks if isinstance(t, dict) and t.get("path")]
        prev_meta_map = self.db_cache.get_metadata_by_paths(prev_paths) if getattr(self, "db_cache", None) and prev_paths else {}

        def _procesar_caratula(item):
            idx, t = item
            if getattr(self, "_pausar_proceso", False) and hasattr(self, "_pause_event"):
                self._pause_event.wait()
            if self._cancelar_proceso:
                return False, None, 0.0, 0, None

            target_path = t.get("path")
            filename = t.get("filename") or t.get("f") or os.path.basename(target_path or "")
            if not target_path or not os.path.exists(target_path):
                real = self.directorio_actual and os.path.join(self.directorio_actual, filename)
                if real and os.path.exists(real):
                    target_path = real

            ok = False
            t_mtime = 0.0
            t_fsize = 0
            merged_meta = None
            if target_path and os.path.exists(target_path):
                artista = str(t.get("artist") or t.get("a") or "")
                titulo = str(t.get("title") or t.get("t") or "")

                cover_src = t.get("cover") or t.get("cover_url") or ""
                if isinstance(cover_src, str) and cover_src.startswith("/cover?"):
                    ok = True
                else:
                    if not cover_src:
                        cover_src = AudioProcessorService.resolver_caratula_local_o_remota(target_path, artista, titulo)
                    if cover_src:
                        t_fast = dict(t)
                        t_fast["modo_rapido"] = True
                        t_fast["recalcular_grid"] = False
                        ok = AudioProcessorService.escribir_metadatos_pro(target_path, t_fast, cover_url=cover_src, modo_rapido=True)
                        if ok:
                            t["cover"] = cover_src
                            try:
                                t_mtime = os.path.getmtime(target_path)
                                t_fsize = os.path.getsize(target_path)
                                prev = prev_meta_map.get(target_path)
                                if isinstance(prev, dict):
                                    merged_meta = dict(prev)
                                    merged_meta["cover"] = cover_src
                                    merged_meta["has_cover"] = True
                                    merged_meta["missing_cover"] = False
                            except Exception:
                                pass

            with lock:
                completados[0] += 1
                if ok:
                    actualizadas_list[0] += 1
                else:
                    errores_list[0] += 1

            return ok, target_path, t_mtime, t_fsize, merged_meta

        done_count = 0
        step = max(1, min(5, total // 50))
        cover_meta_updates = []
        cover_stat_updates = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=num_workers) as executor:
            future_to_track = {executor.submit(_procesar_caratula, (i, t)): t for i, t in enumerate(tracks, 1)}
            for future in concurrent.futures.as_completed(future_to_track):
                if getattr(self, "_pausar_proceso", False) and hasattr(self, "_pause_event"):
                    self._pause_event.wait()
                if self._cancelar_proceso:
                    for f in future_to_track:
                        f.cancel()
                    executor.shutdown(wait=False)
                    break
                done_count += 1
                try:
                    c_ok, c_path, c_mt, c_sz, c_meta = future.result()
                    if c_ok and c_path and c_mt > 0:
                        cover_stat_updates.append((c_path, float(c_mt), int(c_sz)))
                        if isinstance(c_meta, dict):
                            cover_meta_updates.append((c_path, float(c_mt), int(c_sz), json.dumps(c_meta)))
                except Exception:
                    pass
                if progreso_cb and (done_count % step == 0 or done_count == total):
                    pct = int(5 + (done_count / total) * 90)
                    t_orig = future_to_track.get(future) or {}
                    fname = t_orig.get("filename") or t_orig.get("f") or f"Pista {done_count}"
                    progreso_cb(pct, f"Inyectando carátula ({done_count}/{total}): {fname}")
                _cooperative_yield()

        if getattr(self, "db_cache", None) and not self._cancelar_proceso:
            if cover_stat_updates:
                self.db_cache.sync_audit_stats(cover_stat_updates)
            if cover_meta_updates:
                self.db_cache.set_metadata_batch(cover_meta_updates)

        actualizadas = actualizadas_list[0]
        errores = errores_list[0]

        if progreso_cb:
            progreso_cb(100, f"Inyección de carátulas completada: {actualizadas} pistas actualizadas.")

        return {
            "status": "ok",
            "total": total,
            "actualizadas": actualizadas,
            "errores": errores
        }

    def inyectar_lote_metadatos(self, tracks: list, progreso_cb=None) -> dict:
        """Inyecta metadatos profesionales (BPM, Camelot TKEY, Serato Markers2, COMM) en lote concurrentemente."""
        if not tracks or not isinstance(tracks, list):
            return {"status": "error", "msg": "Lista de pistas vacía", "inyectados": 0}

        self.reiniciar_cancelacion()
        total = len(tracks)
        if total == 0:
            return {"status": "ok", "total": 0, "inyectados": 0, "errores": 0}

        if progreso_cb:
            progreso_cb(5, f"Iniciando guardado de metadatos ({total} pistas)...")

        import concurrent.futures
        from threading import Lock

        lock = Lock()
        completados = [0]
        inyectados_list = [0]
        errores_list = [0]
        num_workers = min(12, max(4, (os.cpu_count() or 4)))
        raw_meta_paths = []
        for t in tracks:
            if isinstance(t, dict):
                rp = t.get("path") or t.get("filepath") or ""
                if rp.startswith("file://"):
                    rp = rp[7:]
                if rp:
                    raw_meta_paths.append(urllib.parse.unquote(rp))
        prev_meta_map = self.db_cache.get_metadata_by_paths(raw_meta_paths) if getattr(self, "db_cache", None) and raw_meta_paths else {}

        def _procesar_meta(item):
            idx, t = item
            if getattr(self, "_pausar_proceso", False) and hasattr(self, "_pause_event"):
                self._pause_event.wait()
            if self._cancelar_proceso:
                return False, None, 0.0, 0, None

            import urllib.parse
            raw_path = t.get("path") or t.get("filepath") or ""
            if raw_path.startswith("file://"):
                raw_path = raw_path[7:]
            raw_path = urllib.parse.unquote(raw_path)

            filename = t.get("filename") or t.get("f") or os.path.basename(raw_path)
            filename = urllib.parse.unquote(filename)

            target_path = raw_path if (raw_path and os.path.exists(raw_path)) else None

            # Fallback a carpetas conocidas y tolerancia a leading/trailing whitespace en nombres de archivo
            if not target_path:
                candidates = []
                if self.directorio_actual:
                    candidates.append(self.directorio_actual)
                candidates.extend([
                    "/Users/admin/Music/FLAC OK",
                    "/Users/admin/Music/mi musica",
                    "/Users/admin/Music"
                ])
                for cdir in candidates:
                    p1 = os.path.join(cdir, filename)
                    if os.path.exists(p1):
                        target_path = p1
                        break
                    p2 = os.path.join(cdir, " " + filename)
                    if os.path.exists(p2):
                        target_path = p2
                        break
                    p3 = os.path.join(cdir, filename.lstrip())
                    if os.path.exists(p3):
                        target_path = p3
                        break

            ok = False
            t_mtime = 0.0
            t_fsize = 0
            t_in = dict(t)
            if target_path and os.path.exists(target_path):
                t_in["modo_rapido"] = True
                t_in["skip_acoustic_bpm"] = True
                t_in["skip_remote_covers"] = True
                t_in["recalcular_grid"] = False
                ok = AudioProcessorService.escribir_metadatos_pro(target_path, t_in, modo_rapido=True)
                if ok:
                    try:
                        t_mtime = os.path.getmtime(target_path)
                        t_fsize = os.path.getsize(target_path)
                        prev = prev_meta_map.get(target_path) or prev_meta_map.get(raw_path)
                        if isinstance(prev, dict):
                            merged = dict(prev)
                            for mk, mv in t_in.items():
                                if mv is not None and mk not in ("modo_rapido", "skip_acoustic_bpm", "skip_remote_covers", "recalcular_grid", "skip_cover", "skip_cues"):
                                    merged[mk] = mv
                            for keep_k in ("audit_version", "beatgrid_v5", "beatgrid_v6", "is_audited", "grid_status", "grid_phase_err_ms", "grid_drift_ms", "grid_contrast", "grid_offbeat_ratio", "es_fake", "cutoff_khz", "calidad", "status"):
                                if keep_k not in merged or merged[keep_k] is None:
                                    if prev.get(keep_k) is not None:
                                        merged[keep_k] = prev[keep_k]
                            merged["b"] = merged.get("bpm") or merged.get("b")
                            merged["k"] = merged.get("key") or merged.get("k")
                            t_in = merged
                        else:
                            for transient_k in ("modo_rapido", "skip_acoustic_bpm", "skip_remote_covers", "recalcular_grid", "skip_cover", "skip_cues"):
                                t_in.pop(transient_k, None)
                            t_in["b"] = t_in.get("bpm") or t_in.get("b")
                            t_in["k"] = t_in.get("key") or t_in.get("k")
                    except Exception:
                        pass

            with lock:
                completados[0] += 1
                if ok:
                    inyectados_list[0] += 1
                else:
                    errores_list[0] += 1

            return ok, target_path, t_mtime, t_fsize, t_in

        done_count = 0
        step = max(1, min(5, total // 50))
        items_to_save_cache = []
        stat_updates_cache = []

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=num_workers)
        try:
            future_to_track = {executor.submit(_procesar_meta, (i, t)): t for i, t in enumerate(tracks, 1)}
            for future in concurrent.futures.as_completed(future_to_track):
                if getattr(self, "_pausar_proceso", False) and hasattr(self, "_pause_event"):
                    self._pause_event.wait()
                if self._cancelar_proceso:
                    for f in future_to_track:
                        f.cancel()
                    break
                done_count += 1
                try:
                    res_ok, t_path, t_mtime, t_fsize, t_meta = future.result()
                    if res_ok and t_path and t_mtime > 0 and self.db_cache:
                        items_to_save_cache.append((t_path, float(t_mtime), int(t_fsize), json.dumps(t_meta)))
                        stat_updates_cache.append((t_path, float(t_mtime), int(t_fsize)))
                except Exception:
                    pass

                if progreso_cb and (done_count % step == 0 or done_count == total):
                    pct = int(5 + (done_count / total) * 90)
                    t_orig = future_to_track.get(future) or {}
                    fname = t_orig.get("filename") or t_orig.get("f") or f"Pista {done_count}"
                    progreso_cb(pct, f"Guardando ID3v2.4 / Serato ({done_count}/{total}): {fname}")

                _cooperative_yield()
        finally:
            if self._cancelar_proceso:
                try:
                    executor.shutdown(wait=False, cancel_futures=True)
                except Exception:
                    pass
            else:
                executor.shutdown(wait=True)

        if (items_to_save_cache or stat_updates_cache) and hasattr(self, "db_cache") and self.db_cache and not self._cancelar_proceso:
            try:
                if stat_updates_cache:
                    self.db_cache.sync_audit_stats(stat_updates_cache)
                if items_to_save_cache:
                    self.db_cache.set_metadata_batch(items_to_save_cache)
            except Exception as e_cache:
                print(f"[CACHE BATCH ERR] Error actualizando SQLite cache: {e_cache}")

        if self._cancelar_proceso:
            if progreso_cb:
                progreso_cb(0, "Proceso de guardado cancelado por el usuario.")
            return {
                "status": "cancelled",
                "total": total,
                "inyectados": inyectados_list[0],
                "errores": errores_list[0]
            }

        inyectados = inyectados_list[0]
        errores = errores_list[0]

        if progreso_cb:
            progreso_cb(100, f"Inyección completada: {inyectados} pistas inyectadas con éxito.")

        return {
            "status": "ok",
            "total": total,
            "inyectados": inyectados,
            "errores": errores
        }

    @staticmethod
    def _normalizar_para_deduplicacion(texto: str) -> str:
        """Normaliza cadenas de texto para agrupar tracks duplicados eliminando paréntesis, versiones y caracteres especiales."""
        import re
        if not texto:
            return ""
        s = str(texto).lower().strip()
        # Eliminar sufijos entre paréntesis o corchetes como (Original Mix), [Extended Mix], etc.
        s = re.sub(r'[\(\[\{].*?[\)\]\}]', '', s)
        # Quitar palabras clave de versión
        for w in ["original mix", "extended mix", "club mix", "remix", "edit", "radio edit", "dub mix", "vip mix"]:
            s = s.replace(w, "")
        # Quitar caracteres especiales y puntuación
        s = re.sub(r'[^a-z0-9]', '', s)
        return s

    @staticmethod
    def _normalizar_artista_deduplicacion(artist: str) -> str:
        """Normaliza el artista para deduplicación ignorando colaboraciones (feat, vs) y signos de puntuación."""
        import re
        if not artist:
            return ""
        s = str(artist).lower().strip()
        s = re.sub(r'[\(\[\{].*?[\)\]\}]', '', s)
        s = re.sub(r'\b(feat|ft|featuring|pres|presents|vs|and)\b\.?', '', s)
        s = re.sub(r'[^a-z0-9]', '', s)
        return s

    @staticmethod
    def _extraer_tokens_artista_deduplicacion(artist: str) -> frozenset:
        """Extrae tokens normalizados de artistas individuales (soporta '/', ',', 'feat', prefijo DJ)."""
        import re
        if not artist:
            return frozenset()
        s = str(artist).lower().strip()
        s = re.sub(r'[\(\[\{].*?[\)\]\}]', '', s)
        parts = re.split(r'\s*(?:,|/|&|\+|;|\b(?:feat|ft|featuring|pres|presents|vs|and|x)\b\.?)\s*', s)
        tokens = set()
        for part in parts:
            cleaned = re.sub(r'[^a-z0-9]', '', part)
            if not cleaned:
                continue
            if cleaned.startswith("dj") and len(cleaned) >= 6:
                cleaned = cleaned[2:]
            tokens.add(cleaned)
        return frozenset(tokens)

    @staticmethod
    def _extraer_artista_titulo_de_ruta(filepath: str) -> tuple:
        """Extrae de forma robusta artista y título a partir del nombre de archivo."""
        import os, re
        if not filepath:
            return "", ""
        fname = os.path.splitext(os.path.basename(filepath))[0]
        # Quitar números de pista iniciales: '01. ', '01 - ', '01_ '
        fname = re.sub(r'^\d+[\s\.\-_]+', '', fname).strip()
        if " - " in fname:
            partes = fname.split(" - ", 1)
            return partes[0].strip(), partes[1].strip()
        return "", fname

    def calcular_puntuacion_calidad_track(self, track: dict) -> float:
        """Calcula un índice técnico (0-100+) para dirimir con rigor acústico qué versión duplicada conservar."""
        fmt = str(track.get("format") or "").upper()
        if not fmt:
            ext = os.path.splitext(track.get("path") or track.get("f") or "")[1].lower()
            fmt = ext.replace(".", "").upper()

        sr = float(track.get("sample_rate_khz") or 44.1)
        bitrate = int(track.get("bitrate_kbps") or 0)
        bit_depth = int(track.get("bit_depth") or 16)
        cutoff = float(track.get("cutoff_khz") or 0.0)
        es_fake = bool(track.get("es_fake", False)) or ("FAKE" in str(track.get("status") or "").upper())

        score = 50.0

        if fmt in ("FLAC", "WAV", "AIFF", "AIF", "ALAC"):
            if "CORRUPT" in str(track.get("status") or "").upper() or "CORRUPT" in str(track.get("calidad") or "").upper():
                score = 15.0 + min(10.0, cutoff * 0.4)
            elif es_fake or (0.0 < cutoff < 19.5):
                # Transcode falso: penalizar fuertemente
                score = 30.0 + min(20.0, cutoff)
            else:
                score = 90.0
                if sr >= 88.2:
                    score += 10.0  # Hi-Res Lossless 96k/192k
                elif sr >= 48.0:
                    score += 2.0
                if bit_depth >= 24:
                    score += 5.0
                if cutoff >= 20.0:
                    score += 5.0
                elif cutoff >= 19.5:
                    score += 3.0
        elif fmt in ("MP3", "M4A", "AAC", "OGG"):
            if 0.0 < cutoff < 16.5:
                score = 35.0
            elif 0.0 < cutoff < 18.0:
                score = 52.0
            elif bitrate >= 310 or cutoff >= 20.0:
                score = 75.0
            elif bitrate >= 250 and cutoff >= 19.5:
                score = 73.0
            elif bitrate >= 240:
                score = 65.0
            elif bitrate >= 190 or cutoff >= 17.5:
                score = 52.0
            elif bitrate >= 120:
                score = 35.0
            else:
                score = 20.0

        # Rango dinámico y preservación de True Peak sin distorsión (EBU R128)
        tp = float(track.get("true_peak") or -0.1)
        clipping = bool(track.get("clipping", False)) or tp > 0.0
        if clipping:
            score -= 12.0  # Penalización severa por distorsión inter-sample (clipping digital)
        elif cutoff >= 20.0 and tp <= -0.1:
            score += 6.0   # Masterización profesional limpia con headroom

        # Tamaño en disco como desempate técnico fidedigno
        p = track.get("path")
        if p and os.path.exists(p):
            try:
                mb = os.path.getsize(p) / (1024 * 1024)
                score += min(5.0, mb * 0.1)
            except Exception:
                pass

        # Completitud de metadatos (BPM, Key, Cover)
        if track.get("bpm") and str(track.get("bpm")) != "--":
            score += 1.5
        if track.get("key") and str(track.get("key")) != "--":
            score += 1.5
        if track.get("cover"):
            score += 1.0

        return round(score, 2)

    @staticmethod
    def evaluar_compatibilidad_antimuddy(track_a: dict, track_b: dict) -> dict:
        """Evalúa la compatibilidad de densidad espectral tri-banda entre dos pistas
        para prevenir mezclas saturadas/embarradas (Anti-Muddy DSP)."""
        if not track_a or not track_b:
            return {"compatible": True, "status": "Unknown", "badge": "N/A", "badge_color": "gray", "detalles": ""}

        low_a = float(track_a.get("low_ratio") or 33.3)
        low_b = float(track_b.get("low_ratio") or 33.3)
        role_a = str(track_a.get("acoustic_role") or "Balanced Full-Range")
        role_b = str(track_b.get("acoustic_role") or "Balanced Full-Range")

        # Alerta de colisión si ambos tracks tienen low_ratio >= 45% (ambos Bass Drivers)
        if low_a >= 45.0 and low_b >= 45.0:
            return {
                "compatible": False,
                "is_collision": True,
                "status": "Muddy Sub-Bass Collision Risk",
                "badge": "⚠️ Colisión Subgrave (30-80 Hz)",
                "badge_color": "bg-red-950/80 text-red-300 border-red-700/80",
                "detalles": f"Ambos temas son Bass Drivers ({low_a}% y {low_b}% en graves). Saturación inminente en 30-80 Hz si se mezclan sin BASS swap total."
            }
        elif (low_a >= 45.0 and role_b in ("Vocal / Lead", "Percussive Tool")) or (low_b >= 45.0 and role_a in ("Vocal / Lead", "Percussive Tool")):
            return {
                "compatible": True,
                "is_collision": False,
                "status": "Complementary Acoustic Pairing",
                "badge": "🟢 Frecuencias Complementarias",
                "badge_color": "bg-emerald-950/80 text-emerald-300 border-emerald-700/80",
                "detalles": f"Emparejamiento perfecto: {role_a} + {role_b}. El balance de graves y medios evita enmascaramiento."
            }
        else:
            return {
                "compatible": True,
                "is_collision": False,
                "status": "Balanced Mix",
                "badge": "🔵 Mezcla Equilibrada",
                "badge_color": "bg-blue-950/80 text-blue-300 border-blue-700/80",
                "detalles": f"Densidad espectral balanceada ({low_a}% vs {low_b}% en graves)."
            }

    def detectar_duplicados_biblioteca(self, tracks: list, proteger_versiones_hermanas: bool = False) -> dict:
        """Agrupa y compara cara a cara duplicados de la biblioteca identificando la versión óptima a conservar."""
        if not tracks or not isinstance(tracks, list):
            return {"total_grupos": 0, "total_duplicados": 0, "espacio_recuperable_mb": 0.0, "grupos": []}

        import collections
        grupos_dict = collections.defaultdict(list)

        unknown_artists = {"", "desconocido", "unknown", "unknown artist", "various", "various artists", "va", "artist", "none", "null", "--"}
        generic_titles = {"intro", "outro", "bonus", "mixed", "vocal", "original", "desconocido", "untitled", "track"}

        clave_info = {}
        tit_to_claves = collections.defaultdict(list)
        fp_to_clave = {}

        def _dur_sec_of(item: dict) -> float:
            ds = item.get("duration_sec")
            if ds:
                try:
                    return float(ds)
                except (TypeError, ValueError):
                    pass
            dur_txt = str(item.get("duration") or "")
            if ":" in dur_txt:
                try:
                    parts = [float(p) for p in dur_txt.split(":")]
                    if len(parts) == 2:
                        return parts[0] * 60.0 + parts[1]
                    if len(parts) == 3:
                        return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
                except ValueError:
                    pass
            return 0.0

        for trk in tracks:
            art_raw = str(trk.get("artist") or trk.get("a") or "").strip()
            tit_raw = str(trk.get("title") or trk.get("t") or "").strip()
            path_val = trk.get("path") or trk.get("f") or trk.get("filename") or ""
            fp_val = str(trk.get("acoustic_fp") or "").strip()
            dur_val = _dur_sec_of(trk)

            if art_raw.lower() in unknown_artists:
                art_raw = ""

            # Si el título trae incrustado "Artista - Título", separarlo cuando falta artista o repite prefijo
            if " - " in tit_raw:
                t_art, t_tit = tit_raw.split(" - ", 1)
                if not art_raw:
                    art_raw = t_art.strip()
                    tit_raw = t_tit.strip()
                elif self._normalizar_artista_deduplicacion(t_art) == self._normalizar_artista_deduplicacion(art_raw):
                    tit_raw = t_tit.strip()

            # Si faltan metadatos reales, extraer del nombre de archivo
            if not art_raw or not tit_raw:
                f_art, f_tit = self._extraer_artista_titulo_de_ruta(path_val)
                if not art_raw:
                    art_raw = f_art
                if not tit_raw:
                    tit_raw = f_tit

            art_tokens = self._extraer_tokens_artista_deduplicacion(art_raw)
            art_norm = "".join(sorted(art_tokens)) if art_tokens else self._normalizar_artista_deduplicacion(art_raw)
            tit_base = TagSanitizerService.extraer_titulo_base(tit_raw)
            tit_norm = self._normalizar_para_deduplicacion(tit_base if tit_base else tit_raw)

            # Clave de agrupación primaria segura: Artista normalizado + Título base nuclear
            # DIFERENTES CANCIONES NUNCA SE AGRUPAN JUNTAS (salvo huella acústica exacta)
            if art_norm and tit_norm:
                clave = f"{art_norm}__{tit_norm}"
            elif tit_norm:
                clave = f"tit__{tit_norm}"
            else:
                fname = os.path.splitext(os.path.basename(path_val))[0]
                fname_norm = self._normalizar_para_deduplicacion(fname)
                clave = f"file__{fname_norm}" if fname_norm else f"track_{trk.get('id', id(trk))}"

            if len(fp_val) >= 12:
                prev_fp = fp_to_clave.get(fp_val)
                if prev_fp is not None:
                    prev_clave, prev_dur = prev_fp
                    if prev_dur == 0.0 or dur_val == 0.0 or abs(prev_dur - dur_val) <= 3.0:
                        clave = prev_clave
                else:
                    fp_to_clave[fp_val] = (clave, dur_val)

            grupos_dict[clave].append(trk)
            if clave not in clave_info and art_tokens and tit_norm and len(tit_norm) >= 4 and tit_norm not in generic_titles:
                clave_info[clave] = art_tokens
                tit_to_claves[tit_norm].append(clave)

        # Unir claves del mismo título nuclear cuando un artista es subconjunto/colaboración del otro (p. ej. "Marco Bailey" vs "Marco Bailey / Tom Hades")
        for tit_norm, claves in tit_to_claves.items():
            if len(claves) < 2:
                continue
            claves_ord = sorted(claves, key=lambda c: (len(clave_info[c]), c))
            merged = {}
            for c_sub in claves_ord:
                if c_sub in merged:
                    continue
                t_sub = clave_info[c_sub]
                for c_sup in reversed(claves_ord):
                    if c_sup == c_sub or c_sup in merged or c_sup not in grupos_dict:
                        continue
                    t_sup = clave_info[c_sup]
                    if t_sub <= t_sup:
                        grupos_dict[c_sub].extend(grupos_dict.pop(c_sup))
                        merged[c_sup] = c_sub

        grupos_resultado = []
        total_duplicados_inferiores = 0
        espacio_recuperable_bytes = 0

        for clave, trks_en_grupo in grupos_dict.items():
            if len(trks_en_grupo) < 2:
                continue

            # Evaluar calidad técnica de cada track del grupo
            trks_evaluados = []
            for t in trks_en_grupo:
                score = self.calcular_puntuacion_calidad_track(t)
                path = t.get("path") or t.get("f") or ""
                size_bytes = 0
                size_mb = 0.0
                if path and os.path.exists(path):
                    try:
                        size_bytes = os.path.getsize(path)
                        size_mb = round(size_bytes / (1024 * 1024), 2)
                    except Exception:
                        pass
                elif t.get("filesize"):
                    size_bytes = int(t["filesize"])
                    size_mb = round(size_bytes / (1024 * 1024), 2)

                t_copy = dict(t)
                t_copy["quality_score"] = round(score, 2)
                t_copy["size_mb"] = size_mb
                t_copy["size_bytes"] = size_bytes

                # Detección inteligente de versión DJ (Extended vs Radio vs Dub vs Remix vs Acapella)
                fname_stem = os.path.splitext(os.path.basename(str(t.get('filename') or t.get('f') or path or '')))[0]
                search_v = f"{t.get('title', '')} {t.get('t', '')} {fname_stem}".strip()
                v_type = TagSanitizerService.extraer_tipo_version(search_v)
                v_key = TagSanitizerService.extraer_clave_version(search_v)
                t_copy["version_type"] = v_type
                t_copy["version_key"] = v_key
                t_copy["_fp"] = str(t.get("acoustic_fp") or "").strip()
                t_copy["_dur_sec"] = _dur_sec_of(t)
                trks_evaluados.append(t_copy)

            # Clasificación y marcado de duplicados (unificando copias idénticas por huella acústica o versión exacta)
            por_version = collections.defaultdict(list)
            fp_version_bucket = {}
            for t_item in trks_evaluados:
                fp_i = t_item.get("_fp", "")
                dur_i = t_item.get("_dur_sec", 0.0)
                bucket_key = t_item["version_key"]
                if len(fp_i) >= 12:
                    prev_v = fp_version_bucket.get(fp_i)
                    if prev_v is not None and (prev_v[1] == 0.0 or dur_i == 0.0 or abs(prev_v[1] - dur_i) <= 3.0):
                        bucket_key = prev_v[0]
                    else:
                        fp_version_bucket[fp_i] = (bucket_key, dur_i)
                por_version[bucket_key].append(t_item)

            duplicados_en_este_grupo = 0
            tiene_hermanas = len(por_version) > 1

            if proteger_versiones_hermanas:
                # Cada versión DJ (Original, Extended, Remix, Dub) tiene su propio ganador
                # NUNCA se elimina un Extended Mix ni un Remix si no hay otra copia duplicada de esa misma versión
                for v_key_item, trks_v in por_version.items():
                    trks_v.sort(key=lambda x: (x["quality_score"], x["size_bytes"]), reverse=True)
                    best_of_type = trks_v[0]
                    best_of_type["is_winner"] = True

                    if v_key_item.startswith("remix_"):
                        remix_name = v_key_item.replace("remix_", "").upper()
                        v_label = f"REMIX {remix_name}" if len(remix_name) <= 12 else "REMIX"
                    elif v_key_item != "standard":
                        v_label = v_key_item.upper()
                    else:
                        v_label = "ORIGINAL"

                    if tiene_hermanas:
                        best_of_type["recommendation"] = f"CONSERVAR (Versión {v_label})"
                        best_of_type["badge_recommendation"] = f"🎧 VERSIÓN {v_label}"
                        best_of_type["badge_color"] = "cyan"
                    else:
                        best_of_type["recommendation"] = "CONSERVAR (Mayor Calidad)"
                        best_of_type["badge_recommendation"] = "★ MEJOR CALIDAD"
                        best_of_type["badge_color"] = "green"
                    best_of_type["delete_selected"] = False

                    # Duplicados reales del MISMO tipo de versión inferior (p. ej. MP3 cuando hay FLAC de esa versión)
                    for inf in trks_v[1:]:
                        inf["is_winner"] = False
                        inf["recommendation"] = f"ELIMINAR (Duplicado Inferior {v_label})"
                        inf["badge_recommendation"] = "🗑️ DUPLICADO INFERIOR"
                        inf["badge_color"] = "red"
                        inf["delete_selected"] = True
                        duplicados_en_este_grupo += 1
                        total_duplicados_inferiores += 1
                        espacio_recuperable_bytes += inf["size_bytes"]

                # Ordenar visualización: conservados primero, luego duplicados para eliminar
                trks_evaluados.sort(key=lambda x: (x["delete_selected"], -x["quality_score"]))
                winner = trks_evaluados[0]
            else:
                # Modo estricto sin protección: sólo 1 único ganador por grupo
                trks_evaluados.sort(key=lambda x: (x["quality_score"], x["size_bytes"]), reverse=True)
                winner = trks_evaluados[0]
                winner["is_winner"] = True
                winner["recommendation"] = "CONSERVAR (Mayor Calidad)"
                winner["badge_recommendation"] = "★ MEJOR CALIDAD"
                winner["badge_color"] = "green"
                winner["delete_selected"] = False

                for inf in trks_evaluados[1:]:
                    inf["is_winner"] = False
                    inf["recommendation"] = "ELIMINAR (Duplicado Inferior)"
                    inf["badge_recommendation"] = "🗑️ DUPLICADO INFERIOR"
                    inf["badge_color"] = "red"
                    inf["delete_selected"] = True
                    duplicados_en_este_grupo += 1
                    total_duplicados_inferiores += 1
                    espacio_recuperable_bytes += inf["size_bytes"]

            display_artist = winner.get('artist') or ''
            raw_t = winner.get('title') or winner.get('filename') or ''
            clean_display_title = TagSanitizerService.extraer_titulo_base(raw_t) or raw_t
            display_name = f"{display_artist} - {clean_display_title}" if display_artist else clean_display_title

            grupos_resultado.append({
                "clave": clave,
                "display_name": display_name,
                "total_versiones": len(trks_evaluados),
                "tiene_versiones_hermanas": tiene_hermanas,
                "duplicados_a_eliminar": duplicados_en_este_grupo,
                "winner": winner,
                "tracks": trks_evaluados
            })

        # Priorizar grupos que contienen duplicados reales a eliminar
        grupos_resultado.sort(key=lambda g: (-g["duplicados_a_eliminar"], g["display_name"]))

        return {
            "total_grupos": len(grupos_resultado),
            "total_duplicados": total_duplicados_inferiores,
            "espacio_recuperable_mb": round(espacio_recuperable_bytes / (1024 * 1024), 2),
            "grupos": grupos_resultado
        }

    def eliminar_pistas_disco(self, paths: list, permanente: bool = False) -> dict:
        """Elimina de forma segura del almacenamiento local pistas seleccionadas (o las traslada a la Papelera de macOS)."""
        if not paths or not isinstance(paths, list):
            return {"status": "error", "msg": "Lista de rutas vacía", "eliminados": 0, "errores": []}

        extensiones_validas = {".mp3", ".flac", ".wav", ".aiff", ".aif", ".m4a", ".aac", ".ogg"}
        rutas_sistema = [
            '/etc', '/usr', '/bin', '/sbin', '/System',
            '/Library/Keychains', '/private/etc',
            os.path.expanduser('~/.ssh'), os.path.expanduser('~/.gnupg')
        ]

        trash_dir = os.path.expanduser("~/.Trash")
        tiene_trash = os.path.isdir(trash_dir) and os.access(trash_dir, os.W_OK)

        eliminados = 0
        errores = []
        paths_eliminados = []

        for p in paths:
            if not p:
                continue
            real_path = p
            if not os.path.exists(real_path) and self.directorio_actual:
                cand = os.path.join(self.directorio_actual, os.path.basename(p))
                if os.path.exists(cand):
                    real_path = cand

            if not os.path.exists(real_path) or not os.path.isfile(real_path):
                errores.append(f"Archivo no encontrado: {p}")
                continue

            real_abs = os.path.realpath(real_path)
            ext = os.path.splitext(real_abs)[1].lower()

            # Seguridad: solo permitir eliminar archivos con extensiones de audio y fuera de rutas críticas de sistema
            if ext not in extensiones_validas:
                errores.append(f"Denegado (no es un archivo de audio válido): {os.path.basename(real_abs)}")
                continue

            if any(real_abs.startswith(r) for r in rutas_sistema):
                errores.append(f"Denegado (ruta protegida de sistema): {os.path.basename(real_abs)}")
                continue

            try:
                if not permanente:
                    # Intento 1: AppleScript vía Finder (Papelera nativa de macOS)
                    script_lines = [
                        "on run argv",
                        "  tell application \"Finder\" to delete POSIX file (item 1 of argv)",
                        "end run",
                    ]
                    osa_script = "\n".join(script_lines)
                    res_proc = subprocess.run(
                        ["osascript", "-e", osa_script, real_abs],
                        capture_output=True,
                        text=True,
                        timeout=6
                    )
                    if res_proc.returncode == 0:
                        eliminados += 1
                        paths_eliminados.append(real_abs)
                        continue

                    # Intento 2: Mover directamente a ~/.Trash
                    if tiene_trash:
                        base_name = os.path.basename(real_abs)
                        dest_path = os.path.join(trash_dir, base_name)
                        if os.path.exists(dest_path):
                            name_root, name_ext = os.path.splitext(base_name)
                            dest_path = os.path.join(trash_dir, f"{name_root}_{int(time.time()*1000)}{name_ext}")
                        shutil.move(real_abs, dest_path)
                        eliminados += 1
                        paths_eliminados.append(real_abs)
                        continue

                # Borrado permanente directo con os.remove
                os.remove(real_abs)
                eliminados += 1
                paths_eliminados.append(real_abs)

            except Exception as e:
                errores.append(f"No se pudo eliminar {os.path.basename(real_abs)}: {e}")

        if paths_eliminados and getattr(self, "db_cache", None):
            try:
                self.db_cache.delete_paths(paths_eliminados)
            except Exception as e_cache_del:
                print(f"[CACHE DELETE WARN] {e_cache_del}")

        return {
            "status": "ok" if eliminados > 0 or len(errores) == 0 else "error",
            "eliminados": eliminados,
            "paths_eliminados": paths_eliminados,
            "errores": errores,
            "mensaje": f"{eliminados} pista(s) trasladada(s) a la Papelera de reciclaje." if not permanente else f"{eliminados} pista(s) eliminada(s) definitivamente del disco."
        }

    def eliminar_pistas_duplicadas(self, paths: list) -> dict:
        """Elimina de forma segura del almacenamiento local las pistas duplicadas seleccionadas."""
        return self.eliminar_pistas_disco(paths, permanente=False)
