"""Servicio de recomendación en vivo para sesiones de DJ (sin llamadas externas).

Detecta si hay una sesión o deck en reproducción (Copilot / Serato / Pro DJ Link /
OS2L / AutoDJ / Deck interno de la app), resuelve la pista actual con su tiempo
restante y clasifica las 10 mejores pistas candidatas locales indicando dónde
ubicarlas en la mezcla según el comentario táctico DJ.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Tuple

from services.copilot.dsp_cleanroom import DSPCleanRoomEngine
from services.copilot.engine import CAMELOT_PALETTE, copilot_engine
from services.mood_intelligence_service import MoodIntelligenceService

SAVED_LIBRARY_PATH = "data/saved_library.json"
AUDIT_CACHE_DB_PATH = "data/audit_cache.db"
SERATO_MASTER_DB_PATH = os.path.expanduser("~/Library/Application Support/Serato/Library/master.sqlite")
DEFAULT_RECOMMENDATION_LIMIT = 10
MAX_RECOMMENDATION_LIMIT = 20
DEFAULT_SESSION_DURATION_MIN = 120

_UNKNOWN_TOKENS = frozenset({"", "--", "unknown", "none", "null", "n/a", "nan", "desconocido", "sin genero", "sin género"})
_CAMELOT_RE = re.compile(r"^(1[0-2]|[1-9])([AB])$", re.IGNORECASE)
_DURATION_RE = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2})$")
_UBICACION_RE = re.compile(
    r"(?:Ubicaci[oó]n\s*DJ|Set\s*Role)\s*:\s*(.+?)(?=(?:\.\s*|[\s•|]+)(?:Estructura|Structure)\s*:|\.\s*$|\n|$)",
    re.IGNORECASE | re.DOTALL,
)
_ESTRUCTURA_PREFIX_RE = re.compile(
    r"(?:Estructura|Structure)\s*:\s*(.+?)(?=(?:\.\s*|[\s•|]+)(?:Ubicaci[oó]n\s*DJ|Set\s*Role)\s*:|\.\s*$|\n|$)",
    re.IGNORECASE,
)
_MUSICAL_KEY_HINT_RE = re.compile(r"^[A-G][#b♯♭]?(?:\s*(?:m|min|minor|maj|major|dur|moll))?$", re.IGNORECASE)
_IGNORED_PLACEHOLDER_TITLES = frozenset({"test title", "-- esperando pista --", "-- standby --"})


def _clean_str(value: Any, max_len: int = 300) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in _UNKNOWN_TOKENS:
        return ""
    return text[:max_len]


def _first_str(record: Dict[str, Any], *keys: str, max_len: int = 300) -> str:
    for key in keys:
        val = _clean_str(record.get(key), max_len=max_len)
        if val:
            return val
    return ""


def _parse_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None
    text = str(value).strip().replace(",", ".")
    if not text or text.lower() in _UNKNOWN_TOKENS:
        return None
    try:
        num = float(text)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def _clean_bpm(value: Any) -> float:
    num = _parse_float(value)
    if num is None or not (40.0 <= num <= 240.0):
        return 0.0
    return round(num, 2)


def _clean_percent(value: Any, *, zero_is_missing: bool = False) -> Optional[int]:
    num = _parse_float(value)
    if num is None:
        return None
    if 0.0 < num <= 1.0:
        num = num * 100.0
    clamped = int(round(max(0.0, min(100.0, num))))
    if zero_is_missing and clamped <= 0:
        return None
    return clamped


def classify_session_phase(
    elapsed_sec: Optional[float] = None,
    duration_min: Optional[int] = None,
) -> Dict[str, Any]:
    """Clasifica el momento de la sesión (Inicio, Mitad, Explosión, Cierre) y su energía objetivo."""
    safe_dur_min = max(10, min(600, int(duration_min or DEFAULT_SESSION_DURATION_MIN)))
    safe_elapsed = max(0.0, float(elapsed_sec or 0.0))
    ratio = min(1.0, safe_elapsed / float(safe_dur_min * 60))
    pct = round(ratio * 100.0, 1)

    if ratio < 0.22:
        return {
            "phase": "inicio",
            "label": "Inicio",
            "subtitle": "Warm-Up / Apertura de pista",
            "progress_pct": pct,
            "target_energy_min": 48,
            "target_energy_max": 74,
            "target_energy_mid": 64,
            "fit_label": "Ideal Inicio",
            "keywords": ("warm", "groove", "deep", "melodic", "suave", "hipn", "organ"),
            "avoid_keywords": ("a tope", "peak", "explos", "hard", "schranz"),
            "elapsed_sec": round(safe_elapsed, 1),
            "duration_min": safe_dur_min,
        }
    if ratio < 0.55:
        return {
            "phase": "mitad",
            "label": "Mitad",
            "subtitle": "Desarrollo / Subida progresiva",
            "progress_pct": pct,
            "target_energy_min": 66,
            "target_energy_max": 85,
            "target_energy_mid": 76,
            "fit_label": "Ideal Mitad",
            "keywords": ("build", "desarrollo", "progres", "agitad", "groov", "ritm", "subid"),
            "avoid_keywords": ("cierre", "closing"),
            "elapsed_sec": round(safe_elapsed, 1),
            "duration_min": safe_dur_min,
        }
    if ratio < 0.84:
        return {
            "phase": "explosion",
            "label": "Explosión",
            "subtitle": "Hora punta / Máximo impacto",
            "progress_pct": pct,
            "target_energy_min": 80,
            "target_energy_max": 100,
            "target_energy_mid": 91,
            "fit_label": "Bomba Explosión",
            "keywords": ("climax", "clímax", "peak", "eufor", "cañ", "tope", "fiesta", "temazo", "punta", "drop"),
            "avoid_keywords": ("warm", "cierre", "closing"),
            "elapsed_sec": round(safe_elapsed, 1),
            "duration_min": safe_dur_min,
        }
    return {
        "phase": "cierre",
        "label": "Cierre",
        "subtitle": "Desenlace / Closing emocional",
        "progress_pct": pct,
        "target_energy_min": 55,
        "target_energy_max": 79,
        "target_energy_mid": 68,
        "fit_label": "Ideal Cierre",
        "keywords": ("cierre", "closing", "melanc", "melod", "epico", "épico", "after", "classic", "deep"),
        "avoid_keywords": (),
        "elapsed_sec": round(safe_elapsed, 1),
        "duration_min": safe_dur_min,
    }


def _normalize_camelot(raw_key: Any) -> str:
    text = _clean_str(raw_key, max_len=32)
    if not text:
        return ""
    match = _CAMELOT_RE.match(text)
    if match:
        return f"{match.group(1)}{match.group(2).upper()}"
    if _MUSICAL_KEY_HINT_RE.match(text):
        converted = DSPCleanRoomEngine.to_camelot(text)
        if converted and _CAMELOT_RE.match(converted):
            return converted.upper()
    return ""


def _duration_to_sec(value: Any) -> float:
    num = _parse_float(value)
    if num is not None:
        return round(num, 2) if 0.0 < num <= 36000.0 else 0.0
    if not isinstance(value, str):
        return 0.0
    text = value.strip()
    match = _DURATION_RE.match(text)
    if not match:
        return 0.0
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    if seconds >= 60 or (hours > 0 and minutes >= 60):
        return 0.0
    total = float(hours * 3600 + minutes * 60 + seconds)
    return total if 0.0 < total <= 36000.0 else 0.0


def _format_mm_ss(seconds: float) -> str:
    if not seconds or seconds <= 0:
        return "0:00"
    total = int(round(max(0.0, seconds)))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def _norm_path_key(path: str) -> str:
    if not path:
        return ""
    return unicodedata.normalize("NFC", path).strip().lower()


def _stem_title(path: str) -> str:
    if not path:
        return ""
    leaf = re.split(r"[\\/]", path)[-1]
    stem = leaf.rsplit(".", 1)[0].strip()
    return stem[:200]


def _root_genre(genre: str) -> str:
    if not genre:
        return ""
    g = genre.strip().lower()
    for sep in ("/", "-", "|", ">"):
        if sep in g:
            g = g.split(sep, 1)[0].strip()
    return g


def _build_cover_url(record: Dict[str, Any], path: str) -> str:
    for key in ("cover", "cover_url", "artwork", "artwork_url"):
        val = record.get(key)
        if isinstance(val, str):
            trimmed = val.strip()
            if trimmed.startswith(("data:", "http://", "https://", "/")):
                return trimmed
    if path and not path.startswith("blob:"):
        return f"/cover?path={urllib.parse.quote(path, safe='')}&thumb=96"
    return ""


def extract_dj_placement(
    record: Dict[str, Any],
    mood_info: Optional[Dict[str, Any]] = None,
    cues: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Extrae la parte del comentario DJ que indica dónde situar la pista en la sesión."""
    raw_comment = _first_str(record, "comment", "tactical_comment", "comments", max_len=600)
    explicit_rec = _first_str(record, "recomendacion_dj", max_len=240)
    cue_hint = ""
    if cues and isinstance(cues, list):
        first_cue = cues[0] if isinstance(cues[0], dict) else None
        if first_cue:
            cue_name = _clean_str(first_cue.get("name"), max_len=40)
            cue_time = _clean_str(first_cue.get("time"), max_len=16)
            if cue_name and cue_time:
                cue_hint = f"{cue_name} ({cue_time})"

    if raw_comment:
        ubi_match = _UBICACION_RE.search(raw_comment)
        if ubi_match:
            placement = ubi_match.group(1).strip().rstrip(".")
            est_match = _ESTRUCTURA_PREFIX_RE.search(raw_comment)
            if est_match:
                est_clean = est_match.group(1).strip()
                # Compactar estructura dejando el cue de entrada/drop + ubicación exacta
                parts = [p.strip() for p in est_clean.split("->") if p.strip()]
                short_struct = " -> ".join(parts[:2]) if len(parts) >= 2 else est_clean
                return f"{placement} ({short_struct})"
            return placement

        # Formato legado "[132 BPM | 8A | CAÑA] Intro 32b • Drop contundente..."
        if "]" in raw_comment and raw_comment.lstrip().startswith("["):
            tail = raw_comment.split("]", 1)[1].strip(" •-|")
            if tail:
                return f"{explicit_rec} · {tail}" if explicit_rec else tail

        if explicit_rec:
            return explicit_rec
        return f"{raw_comment[:125]}…" if len(raw_comment) > 125 else raw_comment

    if explicit_rec:
        return f"{explicit_rec} ({cue_hint})" if cue_hint else explicit_rec

    if mood_info:
        rec = _clean_str(mood_info.get("recomendacion"), max_len=180)
        badge = _clean_str(mood_info.get("fase_badge"), max_len=30)
        if rec:
            prefix = f"[{badge}] " if badge else ""
            suffix = f" · {cue_hint}" if cue_hint else ""
            return f"{prefix}{rec}{suffix}"

    return "Transición progresiva en Intro 16-32b sobre Outro del tema actual"


class RecommenderService:
    """Agregador y motor de ranking en tiempo real para el popup Recomendador."""

    def __init__(
        self,
        saved_library_path: str = SAVED_LIBRARY_PATH,
        audit_db_path: str = AUDIT_CACHE_DB_PATH,
        serato_db_path: str = SERATO_MASTER_DB_PATH,
    ) -> None:
        self.saved_library_path = saved_library_path
        self.audit_db_path = audit_db_path
        self.serato_db_path = serato_db_path
        self._lock = threading.Lock()
        self._lib_mtime: float = -1.0
        self._lib_active_id: str = ""
        self._lib_tracks: List[Dict[str, Any]] = []
        self._db_mtime: float = -1.0
        self._db_size: int = -1
        self._db_by_path: Dict[str, Dict[str, Any]] = {}
        self._db_tracks: List[Dict[str, Any]] = []

    def _read_serato_live_meta(self) -> Dict[str, Any]:
        """Lee estado vivo en solo lectura desde Serato master.sqlite (played, start_time, session_id)."""
        if not self.serato_db_path or not os.path.isfile(self.serato_db_path):
            return {"active": None, "by_deck": {}, "session_started_at": None}
        try:
            with sqlite3.connect(f"file:{self.serato_db_path}?mode=ro", uri=True, timeout=0.6) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    """
                    SELECT id, deck, name, file_name, artist, portable_id, bpm, key, genre,
                           length_sec, length_ms, start_time, end_time, played, session_id
                    FROM history_entry
                    WHERE end_time = -1 OR end_time IS NULL
                    ORDER BY played DESC, start_time DESC, id DESC
                    LIMIT 6
                    """
                ).fetchall()
                by_deck: Dict[int, Dict[str, Any]] = {}
                active: Optional[Dict[str, Any]] = None
                session_id = None
                for row in rows:
                    item = dict(row)
                    if session_id is None and item.get("session_id") is not None:
                        session_id = item.get("session_id")
                    if active is None:
                        active = item
                    try:
                        d_num = int(item.get("deck") or 0)
                    except (TypeError, ValueError):
                        d_num = 0
                    if d_num in (1, 2, 3, 4) and d_num not in by_deck:
                        by_deck[d_num] = item

                session_started_at: Optional[float] = None
                if session_id is not None:
                    min_row = conn.execute(
                        "SELECT MIN(start_time) FROM history_entry WHERE session_id = ? AND start_time > 0",
                        (session_id,),
                    ).fetchone()
                    if min_row and min_row[0]:
                        session_started_at = float(min_row[0])
                return {
                    "active": active,
                    "by_deck": by_deck,
                    "session_started_at": session_started_at,
                }
        except Exception:
            return {"active": None, "by_deck": {}, "session_started_at": None}

    def _load_audit_cache(self) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
        if not self.audit_db_path or not os.path.isfile(self.audit_db_path):
            return {}, []
        try:
            st = os.stat(self.audit_db_path)
        except OSError:
            return {}, []

        with self._lock:
            if st.st_mtime == self._db_mtime and st.st_size == self._db_size and self._db_by_path:
                return self._db_by_path, self._db_tracks

        by_path: Dict[str, Dict[str, Any]] = {}
        rows_list: List[Dict[str, Any]] = []
        try:
            with sqlite3.connect(self.audit_db_path, timeout=2.0) as conn:
                cur = conn.cursor()
                cur.execute("SELECT filepath, track_json FROM metadata_cache LIMIT 4000")
                for fp, tj in cur.fetchall():
                    if not fp or not tj:
                        continue
                    try:
                        parsed = json.loads(tj)
                    except Exception:
                        continue
                    if not isinstance(parsed, dict):
                        continue
                    parsed.setdefault("path", fp)
                    by_path[_norm_path_key(fp)] = parsed
                    rows_list.append(parsed)
        except Exception:
            return self._db_by_path, self._db_tracks

        with self._lock:
            self._db_mtime = st.st_mtime
            self._db_size = st.st_size
            self._db_by_path = by_path
            self._db_tracks = rows_list
        return by_path, rows_list

    def _load_saved_libraries(self) -> List[Dict[str, Any]]:
        if not self.saved_library_path or not os.path.isfile(self.saved_library_path):
            return []
        try:
            st = os.stat(self.saved_library_path)
        except OSError:
            return []

        with self._lock:
            if st.st_mtime == self._lib_mtime and self._lib_tracks:
                return self._lib_tracks

        try:
            with open(self.saved_library_path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
        except Exception:
            return []

        libs = payload.get("libraries") if isinstance(payload, dict) else None
        if not isinstance(libs, list):
            return []

        active_id = str(payload.get("active_id") or "")
        ordered_libs = sorted(libs, key=lambda lb: 0 if str(lb.get("id") or "") == active_id else 1)
        merged: List[Dict[str, Any]] = []
        for lib in ordered_libs:
            if not isinstance(lib, dict):
                continue
            lib_name = _clean_str(lib.get("name"), max_len=120)
            tracks = lib.get("tracks")
            if not isinstance(tracks, list):
                continue
            for item in tracks:
                if isinstance(item, dict):
                    copy_item = dict(item)
                    if lib_name and not copy_item.get("library_name"):
                        copy_item["library_name"] = lib_name
                    merged.append(copy_item)

        with self._lock:
            self._lib_mtime = st.st_mtime
            self._lib_active_id = active_id
            self._lib_tracks = merged
        return merged

    def normalize_track(
        self,
        raw: Dict[str, Any],
        audit_by_path: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Normaliza metadatos de cualquier origen (Serato, Colección, Auditoría, AutoDJ)."""
        if not isinstance(raw, dict):
            return None

        path = _first_str(raw, "path", "filepath", "f", "file_path", "location", "portable_id", max_len=1000)
        cached = audit_by_path.get(_norm_path_key(path)) if (path and audit_by_path) else None

        # Unificar dando prioridad al diccionario entrante pero rellenando huecos desde audit_cache
        merged: Dict[str, Any] = {}
        if cached:
            merged.update(cached)
        for k, v in raw.items():
            if v is not None and str(v).strip().lower() not in _UNKNOWN_TOKENS:
                merged[k] = v

        title = _first_str(merged, "title", "t", "name", max_len=240)
        if title.lower() in _IGNORED_PLACEHOLDER_TITLES:
            return None
        if not title and path:
            title = _stem_title(path)
        if not title:
            return None

        artist = _first_str(merged, "artist", "a", max_len=240) or "Desconocido"
        bpm = _clean_bpm(merged.get("effective_bpm") or merged.get("bpm") or merged.get("b"))
        raw_bpm = _clean_bpm(merged.get("bpm") or merged.get("b")) or bpm
        camelot = _normalize_camelot(
            _first_str(merged, "camelot", "key", "k", "initialkey", "key_name", "raw_key", max_len=32)
        )
        duration_sec = _duration_to_sec(merged.get("duration_sec") or merged.get("duration"))
        genre = _first_str(merged, "genre", "g", max_len=80)
        subgenre = _first_str(merged, "subgenre", max_len=80)

        energy = _clean_percent(merged.get("energy"), zero_is_missing=True)
        if energy is None:
            energy = _clean_percent(merged.get("e"), zero_is_missing=True)
        if energy is None:
            energy = int(min(96, max(52, round(58 + ((bpm or 124.0) - 95.0) * 0.65))))

        danceability = _clean_percent(merged.get("danceability"), zero_is_missing=True)
        if danceability is None:
            danceability = _clean_percent(merged.get("dance"), zero_is_missing=True)
        if danceability is None:
            danceability = int(min(94, max(56, round(66 + ((bpm or 122.0) - 100.0) * 0.35))))

        mood_info = MoodIntelligenceService.clasificar_fase_sesion_dj(
            bpm=bpm or 125.0,
            key=camelot or "8A",
            energy=energy,
            danceability=danceability,
            genre=subgenre or genre,
            filepath=path,
        )
        mood = _first_str(merged, "mood", "vibe", max_len=60) or _clean_str(mood_info.get("vibe"), max_len=60) or "Groove"
        cues = merged.get("cues") if isinstance(merged.get("cues"), list) else (merged.get("hot_cues") if isinstance(merged.get("hot_cues"), list) else [])
        dj_placement = extract_dj_placement(merged, mood_info=mood_info, cues=cues)

        return {
            "id": merged.get("id") or path or f"{title}|{artist}",
            "path": path,
            "filepath": path,
            "title": title,
            "artist": artist,
            "bpm": raw_bpm,
            "effective_bpm": bpm or raw_bpm,
            "camelot": camelot or "--",
            "camelot_color": CAMELOT_PALETTE.get(camelot, "#71717a"),
            "energy": energy,
            "danceability": danceability,
            "mood": mood,
            "genre": genre,
            "subgenre": subgenre,
            "duration_sec": duration_sec,
            "duration": _format_mm_ss(duration_sec) if duration_sec > 0 else (_clean_str(merged.get("duration"), 16) or "--:--"),
            "cover": _build_cover_url(merged, path),
            "comment": _first_str(merged, "comment", "tactical_comment", "comments", max_len=400),
            "dj_placement": dj_placement,
            "fase_badge": _clean_str(merged.get("fase_badge") or mood_info.get("fase_badge"), 40),
            "library_name": _clean_str(merged.get("library_name"), 120),
            "cues": cues[:8] if isinstance(cues, list) else [],
        }

    def detect_live_state(
        self,
        copilot_state: Optional[Dict[str, Any]] = None,
        client_current: Optional[Dict[str, Any]] = None,
        engine_instance: Any = None,
    ) -> Dict[str, Any]:
        """Determina si el usuario está pinchando y normaliza la pista activa + tiempo restante."""
        audit_by_path, _ = self._load_audit_cache()

        # 1) Si el cliente envía reproducción activa explícita (AutoDJ o Deck de Cabina interno)
        if isinstance(client_current, dict) and client_current.get("is_playing"):
            raw_cur = dict(client_current)
            norm = self.normalize_track(raw_cur, audit_by_path=audit_by_path)
            if norm:
                dur = _duration_to_sec(raw_cur.get("duration_sec") or norm["duration_sec"] or raw_cur.get("duration"))
                elapsed = max(0.0, _parse_float(raw_cur.get("elapsed_sec")) or 0.0)
                if dur > 0:
                    elapsed = min(dur, elapsed)
                    remaining = max(0.0, dur - elapsed)
                    progress = elapsed / dur
                else:
                    remaining = max(0.0, _parse_float(raw_cur.get("remaining_sec")) or 0.0)
                    progress = max(0.0, min(1.0, _parse_float(raw_cur.get("play_progress")) or 0.0))
                norm["duration_sec"] = dur
                norm["duration"] = _format_mm_ss(dur) if dur > 0 else norm["duration"]
                norm["elapsed_sec"] = round(elapsed, 2)
                norm["remaining_sec"] = round(remaining, 2)
                norm["play_progress"] = round(progress, 4)
                norm["deck_phase"] = _clean_str(raw_cur.get("deck_phase"), 40)
                return {
                    "is_djing": True,
                    "source": (_clean_str(raw_cur.get("source"), 32) or "APP_DECK").upper(),
                    "current_track": norm,
                }

        # 2) Inspeccionar estado vivo del motor Copilot (MIDI, ProDJLink, OS2L, Serato)
        engine = engine_instance or copilot_engine
        if copilot_state is None and engine is not None:
            copilot_state = engine.get_live_state()

        if isinstance(copilot_state, dict):
            decks_map = copilot_state.get("decks") or {}
            master_id = int(copilot_state.get("master_deck") or 1)
            ordered_ids = [master_id] + [i for i in (1, 2, 3, 4) if i != master_id]

            # 2a) Cualquier deck reproduciendo activamente (is_playing == True)
            for did in ordered_ids:
                deck = decks_map.get(did) or copilot_state.get(f"deck_{did}")
                if not isinstance(deck, dict) or not deck.get("is_playing"):
                    continue
                if not _clean_str(deck.get("title"), 240):
                    continue
                norm = self.normalize_track(deck, audit_by_path=audit_by_path)
                if not norm:
                    continue
                dur = float(deck.get("duration_sec") or norm["duration_sec"] or 0.0)
                elapsed = max(0.0, float(deck.get("elapsed_sec") or 0.0))
                remaining = max(0.0, float(deck.get("remaining_sec") if deck.get("remaining_sec") is not None else max(0.0, dur - elapsed)))
                progress = float(deck.get("play_progress") or ((elapsed / dur) if dur > 0 else 0.0))
                norm["duration_sec"] = round(dur, 2)
                norm["duration"] = _format_mm_ss(dur) if dur > 0 else norm["duration"]
                norm["elapsed_sec"] = round(elapsed, 2)
                norm["remaining_sec"] = round(remaining, 2)
                norm["play_progress"] = round(max(0.0, min(1.0, progress)), 4)
                norm["deck_num"] = did
                src = _clean_str(copilot_state.get("source"), 40) or _clean_str(copilot_state.get("platform_mode"), 40) or "COPILOT"
                return {
                    "is_djing": True,
                    "source": src.upper(),
                    "current_track": norm,
                }

            # 2b) Serato DJ Pro abierto en Mac con historial vivo sin terminar (carga en deck real)
            if (
                copilot_state.get("platform_mode") == "serato"
                and bool(copilot_state.get("is_app_open"))
            ):
                serato_meta = self._read_serato_live_meta()
                meta_active = serato_meta.get("active")
                meta_by_deck = serato_meta.get("by_deck") or {}
                session_started_at = serato_meta.get("session_started_at")

                candidate_deck_ids: List[int] = []
                if isinstance(meta_active, dict):
                    try:
                        act_deck = int(meta_active.get("deck") or 0)
                        if act_deck in (1, 2, 3, 4):
                            candidate_deck_ids.append(act_deck)
                    except (TypeError, ValueError):
                        pass
                for did in ordered_ids:
                    if did not in candidate_deck_ids:
                        candidate_deck_ids.append(did)

                # Si la BD de Serato ya registró un cambio más reciente que CopilotEngine, usar el registro vivo directo
                now_wall = time.time()
                for did in candidate_deck_ids:
                    deck_obj = engine.state.decks.get(did) if (engine is not None and hasattr(engine, "state")) else None
                    deck_dict = decks_map.get(did) or copilot_state.get(f"deck_{did}")
                    sql_row = meta_by_deck.get(did) or (meta_active if isinstance(meta_active, dict) and str(meta_active.get("deck") or "") == str(did) else None)

                    source_dict: Optional[Dict[str, Any]] = None
                    if isinstance(sql_row, dict) and (sql_row.get("portable_id") or sql_row.get("name")):
                        p_id = str(sql_row.get("portable_id") or "").strip()
                        sql_path = ("/" + p_id.lstrip("/")) if p_id else ""
                        if isinstance(deck_dict, dict) and deck_obj is not None and getattr(deck_obj, "_serato_entry_id", None) == sql_row.get("id"):
                            source_dict = dict(deck_dict)
                        else:
                            l_ms = _parse_float(sql_row.get("length_ms"))
                            l_sec = _parse_float(sql_row.get("length_sec"))
                            dur_sql = (l_ms / 1000.0) if (l_ms and l_ms > 0) else (l_sec or 0.0)
                            source_dict = {
                                "title": sql_row.get("name") or _stem_title(sql_row.get("file_name") or sql_path),
                                "artist": sql_row.get("artist") or "Desconocido",
                                "bpm": sql_row.get("bpm"),
                                "key": sql_row.get("key"),
                                "genre": sql_row.get("genre"),
                                "filepath": sql_path,
                                "duration_sec": dur_sql,
                                "elapsed_sec": 0.0,
                            }
                    elif (
                        deck_obj is not None
                        and getattr(deck_obj, "_serato_entry_id", None) is not None
                        and _clean_str(getattr(deck_obj, "title", ""), 240)
                        and isinstance(deck_dict, dict)
                    ):
                        source_dict = dict(deck_dict)

                    if not source_dict:
                        continue
                    norm = self.normalize_track(source_dict, audit_by_path=audit_by_path)
                    if not norm:
                        continue

                    dur = float(source_dict.get("duration_sec") or norm["duration_sec"] or 0.0)
                    elapsed = max(0.0, float(source_dict.get("elapsed_sec") or 0.0))
                    is_live_clock = False
                    if isinstance(sql_row, dict) and sql_row.get("start_time") and (int(sql_row.get("played") or 0) == 1 or elapsed <= 0.5):
                        start_ts = float(sql_row["start_time"])
                        if elapsed <= 0.5 and int(sql_row.get("played") or 0) == 1:
                            elapsed = max(0.0, now_wall - start_ts)
                            if dur > 0:
                                elapsed = min(dur, elapsed)
                        is_live_clock = int(sql_row.get("played") or 0) == 1
                    remaining = max(0.0, dur - elapsed) if dur > 0 else max(0.0, float(source_dict.get("remaining_sec") or 0.0))
                    norm["duration_sec"] = round(dur, 2)
                    norm["duration"] = _format_mm_ss(dur) if dur > 0 else norm["duration"]
                    norm["elapsed_sec"] = round(elapsed, 2)
                    norm["remaining_sec"] = round(remaining, 2)
                    norm["play_progress"] = round(max(0.0, min(1.0, (elapsed / dur) if dur > 0 else 0.0)), 4)
                    norm["deck_num"] = did
                    norm["is_live_clock"] = is_live_clock
                    return {
                        "is_djing": True,
                        "source": "SERATO_LIVE",
                        "current_track": norm,
                        "serato_session_started_at": session_started_at,
                    }

        return {"is_djing": False, "source": "IDLE", "current_track": None, "serato_session_started_at": None}

    def collect_candidates(
        self,
        client_candidates: Optional[Iterable[Dict[str, Any]]] = None,
        engine_instance: Any = None,
    ) -> List[Dict[str, Any]]:
        """Agrega candidatos locales deduplicados por ruta desde colección, carpeta abierta y caché."""
        audit_by_path, db_tracks = self._load_audit_cache()
        engine = engine_instance or copilot_engine
        raw_sources: List[Dict[str, Any]] = []

        if client_candidates:
            for item in client_candidates:
                if isinstance(item, dict):
                    raw_sources.append(item)

        if engine is not None and isinstance(getattr(engine, "loaded_library_tracks", None), list):
            for item in engine.loaded_library_tracks:
                if isinstance(item, dict):
                    raw_sources.append(item)

        raw_sources.extend(self._load_saved_libraries())
        if len(raw_sources) < 80:
            raw_sources.extend(db_tracks)

        seen_paths: set[str] = set()
        seen_names: set[Tuple[str, str]] = set()
        normalized_list: List[Dict[str, Any]] = []

        for raw in raw_sources:
            norm = self.normalize_track(raw, audit_by_path=audit_by_path)
            if not norm:
                continue
            pkey = _norm_path_key(norm["path"])
            nkey = (norm["title"].lower(), norm["artist"].lower())
            if pkey:
                if pkey in seen_paths:
                    continue
                seen_paths.add(pkey)
            else:
                if nkey in seen_names:
                    continue
                seen_names.add(nkey)
            normalized_list.append(norm)

        return normalized_list

    @staticmethod
    def _score_candidate(
        current: Dict[str, Any],
        candidate: Dict[str, Any],
        session_phase_info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cur_bpm = float(current.get("effective_bpm") or current.get("bpm") or 0.0)
        cand_bpm = float(candidate.get("bpm") or 0.0)
        cur_key = _normalize_camelot(current.get("camelot"))
        cand_key = _normalize_camelot(candidate.get("camelot"))

        # 1. Armonía Camelot
        if cur_key and cand_key:
            harm = DSPCleanRoomEngine.evaluar_compatibilidad_armonica(cur_key, cand_key)
            harmonic_score = float(harm.get("score") or 50)
            harmonic_badge = str(harm.get("relation") or "Compatible")
            is_clash = bool(harm.get("is_clash"))
        else:
            harmonic_score = 58.0
            harmonic_badge = "Sin tonalidad"
            is_clash = False

        # 2. Tempo / BPM
        bpm_diff = 999.0
        pitch_pct = 0.0
        if cur_bpm > 0 and cand_bpm > 0:
            bpm_diff = abs(cand_bpm - cur_bpm)
            pitch_pct = round(((cur_bpm - cand_bpm) / cand_bpm) * 100.0, 2)
            if bpm_diff <= 1.0:
                bpm_score = 100.0
            elif bpm_diff <= 3.0:
                bpm_score = 94.0 - (bpm_diff - 1.0) * 3.0
            elif bpm_diff <= 6.0:
                bpm_score = 88.0 - (bpm_diff - 3.0) * 4.5
            elif bpm_diff <= 12.0:
                bpm_score = 74.0 - (bpm_diff - 6.0) * 4.5
            else:
                alt_diff = min(abs(cand_bpm * 2.0 - cur_bpm), abs(cand_bpm / 2.0 - cur_bpm))
                if alt_diff <= 3.0:
                    bpm_score = 68.0 - alt_diff * 3.0
                else:
                    bpm_score = max(12.0, 46.0 - (bpm_diff - 12.0) * 1.5)
        else:
            bpm_score = 50.0
            bpm_diff = 0.0

        # 3. Coherencia de género / subgénero
        cur_gen = _root_genre(current.get("genre") or "")
        cand_gen = _root_genre(candidate.get("genre") or "")
        cur_sub = (current.get("subgenre") or "").strip().lower()
        cand_sub = (candidate.get("subgenre") or "").strip().lower()
        if cur_sub and cand_sub and cur_sub == cand_sub:
            genre_score = 100.0
        elif cur_gen and cand_gen:
            genre_score = 92.0 if (cur_gen == cand_gen or cur_gen in cand_gen or cand_gen in cur_gen) else 45.0
        else:
            genre_score = 65.0

        # 4. Adecuación al punto de la sesión (Inicio, Mitad, Explosión, Cierre) + flujo de energía
        cur_energy = float(current.get("energy") or 75)
        cand_energy = float(candidate.get("energy") or 75)
        phase_fit = ""
        if session_phase_info:
            emin = int(session_phase_info.get("target_energy_min") or 60)
            emax = int(session_phase_info.get("target_energy_max") or 90)
            emid = int(session_phase_info.get("target_energy_mid") or 75)
            if emin <= cand_energy <= emax:
                e_score = 98.0 - abs(cand_energy - emid) * 1.0
                phase_fit = str(session_phase_info.get("fit_label") or "")
            else:
                dist = (emin - cand_energy) if cand_energy < emin else (cand_energy - emax)
                e_score = max(18.0, 82.0 - dist * 2.4)

            text_blob = " ".join(
                str(candidate.get(k) or "").lower()
                for k in ("mood", "fase_badge", "dj_placement", "comment")
            )
            kw_hits = sum(1 for kw in session_phase_info.get("keywords", ()) if kw in text_blob)
            avoid_hits = sum(1 for kw in session_phase_info.get("avoid_keywords", ()) if kw in text_blob)
            kw_bonus = min(14.0, kw_hits * 7.0) - min(18.0, avoid_hits * 12.0)
            phase_score = max(10.0, min(100.0, e_score + kw_bonus))
            if not phase_fit and phase_score >= 78.0:
                phase_fit = str(session_phase_info.get("fit_label") or "")
            total = int(round(max(1.0, min(99.0, 0.32 * harmonic_score + 0.28 * bpm_score + 0.24 * phase_score + 0.16 * genre_score))))
        else:
            energy_delta = cand_energy - cur_energy
            if -6.0 <= energy_delta <= 14.0:
                energy_score = 95.0 - abs(energy_delta - 3.0) * 1.2
            else:
                energy_score = max(35.0, 82.0 - abs(energy_delta) * 1.5)
            total = int(round(max(1.0, min(99.0, 0.38 * harmonic_score + 0.34 * bpm_score + 0.16 * genre_score + 0.12 * energy_score))))

        enriched = dict(candidate)
        enriched.update(
            {
                "match_score": total,
                "harmonic_score": int(round(harmonic_score)),
                "harmonic_badge": harmonic_badge,
                "is_clash": is_clash,
                "bpm_diff": round(bpm_diff, 2),
                "pitch_pct": pitch_pct,
                "phase_fit": phase_fit,
            }
        )
        return enriched

    def recommend_tracks(
        self,
        current_track: Dict[str, Any],
        candidates: List[Dict[str, Any]],
        limit: int = DEFAULT_RECOMMENDATION_LIMIT,
        session_phase_info: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Devuelve hasta `limit` (por defecto 10) mejores pistas excluyendo la pista actual."""
        safe_limit = max(1, min(MAX_RECOMMENDATION_LIMIT, int(limit or DEFAULT_RECOMMENDATION_LIMIT)))
        cur_path_key = _norm_path_key(current_track.get("path") or "")
        cur_title = (current_track.get("title") or "").strip().lower()
        cur_artist = (current_track.get("artist") or "").strip().lower()

        scored: List[Dict[str, Any]] = []
        for cand in candidates:
            cand_path_key = _norm_path_key(cand.get("path") or "")
            cand_title = (cand.get("title") or "").strip().lower()
            cand_artist = (cand.get("artist") or "").strip().lower()
            if cur_path_key and cand_path_key and cur_path_key == cand_path_key:
                continue
            if cur_title and cand_title == cur_title and (not cur_artist or cur_artist == cand_artist):
                continue
            scored.append(self._score_candidate(current_track, cand, session_phase_info=session_phase_info))

        scored.sort(
            key=lambda item: (
                -item["match_score"],
                -item["harmonic_score"],
                item["bpm_diff"],
                (item.get("title") or "").lower(),
            )
        )
        return scored[:safe_limit]

    def build_live_payload(
        self,
        copilot_state: Optional[Dict[str, Any]] = None,
        current_track: Optional[Dict[str, Any]] = None,
        candidate_tracks: Optional[List[Dict[str, Any]]] = None,
        limit: int = DEFAULT_RECOMMENDATION_LIMIT,
        engine_instance: Any = None,
        session_elapsed_sec: Optional[float] = None,
        session_duration_min: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Construye la respuesta completa del endpoint `/api/recommender/live`."""
        live = self.detect_live_state(
            copilot_state=copilot_state,
            client_current=current_track,
            engine_instance=engine_instance,
        )
        serato_start = live.get("serato_session_started_at")
        eff_elapsed = session_elapsed_sec
        if eff_elapsed is None and serato_start:
            eff_elapsed = max(0.0, time.time() - float(serato_start))
        session_context = classify_session_phase(eff_elapsed, session_duration_min)
        session_context["serato_session_started_at"] = serato_start
        session_context["server_now"] = round(time.time(), 2)

        active = live["current_track"]
        if not live["is_djing"] or not active:
            return {
                "status": "ok",
                "is_djing": False,
                "source": "IDLE",
                "current_track": None,
                "recommendations": [],
                "total_candidates": 0,
                "session_context": session_context,
            }

        candidates = self.collect_candidates(
            client_candidates=candidate_tracks,
            engine_instance=engine_instance,
        )
        recs = self.recommend_tracks(active, candidates, limit=limit, session_phase_info=session_context)
        return {
            "status": "ok",
            "is_djing": True,
            "source": live["source"],
            "current_track": active,
            "recommendations": recs,
            "total_candidates": len(candidates),
            "session_context": session_context,
        }


recommender_service = RecommenderService()
