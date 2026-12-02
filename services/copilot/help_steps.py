"""
Pasos de ayuda "aprende a pinchar" para Copilot.

Los roles se deducen de qué deck suena: el que suena es el saliente y el otro,
cargado, el entrante. Si suenan los dos, sale el de menos tiempo restante.
Sin dos pistas cargadas y al menos una sonando no hay ayuda.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

PENDIENTE = "pendiente"
EN_CURSO = "en_curso"
APLICADO = "aplicado"

BEATS_PER_BAR = 4
BAR_BLOCK = 8
PHRASE_BARS = 32

_CAMELOT_RE = re.compile(r"^\s*(\d{1,2})\s*([AB])\s*$", re.IGNORECASE)


def _camelot_compatible(a: str, b: str) -> Optional[bool]:
    ma, mb = _CAMELOT_RE.match(a or ""), _CAMELOT_RE.match(b or "")
    if not ma or not mb:
        return None
    na, la = int(ma.group(1)), ma.group(2).upper()
    nb, lb = int(mb.group(1)), mb.group(2).upper()
    if na == nb:
        return True
    if la == lb and (abs(na - nb) in (1, 11)):
        return True
    return False


def _bpm_state(bpm_out: float, bpm_in: float) -> tuple[str, str]:
    if bpm_out <= 0 or bpm_in <= 0:
        return PENDIENTE, "Espera a que ambos decks tengan BPM."
    diff = abs(bpm_in - bpm_out) / bpm_out
    diff_pct = round(diff * 100, 1)
    if diff <= 0.005:
        return APLICADO, f"BPM alineados (diferencia {diff_pct}%). Buen trabajo."
    if diff <= 0.06:
        return EN_CURSO, f"Diferencia de BPM {diff_pct}%. Ajusta el pitch hasta ±0.5%."
    return PENDIENTE, f"Diferencia de BPM {diff_pct}%. Supera el ±6%: no mezcles sin key-lock."


def _level(mixer_deck: Dict[str, Any], key: str) -> Optional[float]:
    value = mixer_deck.get(key)
    return float(value) if isinstance(value, (int, float)) else None


def _fmt_time(sec: float) -> str:
    total = max(0, int(round(sec)))
    return f"{total // 60}:{total % 60:02d}"


def _is_loaded(deck: Optional[Dict[str, Any]]) -> bool:
    return bool(deck and deck.get("title") and deck.get("bpm"))


def select_roles(decks: Dict[int, Dict[str, Any]]) -> Optional[Tuple[int, int]]:
    loaded = [i for i in (1, 2) if _is_loaded(decks.get(i))]
    if len(loaded) < 2:
        return None
    playing = [i for i in loaded if decks[i].get("is_playing")]
    if not playing:
        return None
    if len(playing) == 2:
        out = min(playing, key=lambda i: float(decks[i].get("remaining_sec") or 0.0))
    else:
        out = playing[0]
    return out, (2 if out == 1 else 1)


def countdown_to_next_block(deck_out: Dict[str, Any]) -> Tuple[float, int]:
    """Segundos hasta el siguiente bloque de 8 compases del saliente y su compás de frase."""
    bpm = float(deck_out.get("bpm") or 0.0)
    bar_sec = BEATS_PER_BAR * 60.0 / bpm
    bars = float(deck_out.get("elapsed_sec") or 0.0) / bar_sec
    next_block = (math.floor(bars / BAR_BLOCK) + 1) * BAR_BLOCK
    seconds = (next_block - bars) * bar_sec
    bar_in_phrase = int(next_block % PHRASE_BARS) + 1
    return seconds, bar_in_phrase


def build_help_steps(decks: Dict[int, Dict[str, Any]], mixer: Dict[str, Any]) -> List[Dict[str, Any]]:
    roles = select_roles(decks)
    if roles is None:
        return []
    out_id, in_id = roles
    deck_out, deck_in = decks[out_id], decks[in_id]
    mixer = mixer or {}
    m_out = mixer.get(f"deck_{out_id}") or {}
    m_in = mixer.get(f"deck_{in_id}") or {}
    in_playing = bool(deck_in.get("is_playing"))
    bpm_out = float(deck_out.get("bpm") or 0.0)
    bpm_in = float(deck_in.get("bpm") or 0.0)
    steps: List[Dict[str, Any]] = []

    def add(step_id: str, control: str, target: str, state: str, message: str) -> None:
        steps.append({"id": step_id, "control": control, "target": target, "state": state, "message": message})

    st, msg = _bpm_state(bpm_out, bpm_in)
    add("bpm", "pitch", f"Deck {in_id} pitch", st, msg)

    camelot_out, camelot_in = deck_out.get("camelot", ""), deck_in.get("camelot", "")
    compat = _camelot_compatible(camelot_out, camelot_in)
    if compat is None:
        st, msg = PENDIENTE, "Sin tonalidad Camelot en una de las pistas."
    elif compat:
        st, msg = APLICADO, f"Tonalidades compatibles ({camelot_out} → {camelot_in})."
    else:
        st, msg = PENDIENTE, f"Tonalidades chocan ({camelot_out} → {camelot_in}). Busca una vecina en la rueda."
    add("key", "key", "Tonalidad", st, msg)

    seconds, bar = countdown_to_next_block(deck_out)
    if in_playing:
        st, msg = APLICADO, "El entrante ya suena."
    elif seconds <= 2 * (BEATS_PER_BAR * 60.0 / bpm_out):
        st, msg = EN_CURSO, f"Arranca el entrante en {seconds:.0f} s: cuando el saliente llegue al compás {bar}."
    else:
        st, msg = PENDIENTE, f"Cuenta atrás: {seconds:.0f} s. Arranca el entrante cuando el saliente llegue al compás {bar}."
    add("countdown", "countdown", "Cuenta atrás", st, msg)

    cue_in = float(deck_in.get("cue_sec") or 0.0)
    if in_playing:
        st, msg = APLICADO, "Entrante sonando desde su punto de entrada."
    else:
        st, msg = PENDIENTE, f"Carga el entrante en CUE 1 ({_fmt_time(cue_in)}) y pulsa play en el compás 1 de la frase."
    add("cue", "cue", f"Deck {in_id} CUE 1", st, msg)

    checks = [
        ("gain", _level(m_in, "gain") is not None and 0.45 <= _level(m_in, "gain") <= 0.55,
         f"GAIN igualado al deck {out_id}"),
        ("hpf", (_level(m_in, "filter") or 0.0) >= 0.62,
         "HPF activo (filtro a la izquierda)"),
        ("low", (_level(m_in, "low") if _level(m_in, "low") is not None else 1.0) <= 0.30,
         "LOW a 0"),
        ("mid", (_level(m_in, "mid") or 0.0) >= 0.5,
         "MID a tope o a mitad"),
        ("high", (_level(m_in, "high") or 0.0) >= 0.5,
         "HIGH a tope o a mitad"),
        ("volume", in_playing and (_level(m_in, "volume") or 0.0) >= 0.5,
         "VOLUMEN del entrante subido al inicio de la frase"),
    ]
    done = [label for _, ok, label in checks if ok]
    todo = [label for _, ok, label in checks if not ok]
    if not todo:
        st, msg = APLICADO, f"Entrante listo: {', '.join(done)}."
    elif done:
        st, msg = EN_CURSO, f"Hecho: {', '.join(done)}. Falta: {', '.join(todo)}."
    else:
        st, msg = PENDIENTE, f"Entrante (deck {in_id}): {', '.join(todo)}."
    add("eq_in", "eq", f"Deck {in_id} EQ y volumen", st, msg)

    low_out = _level(m_out, "low")
    vol_out = _level(m_out, "volume")
    if low_out is not None and low_out <= 0.30 and vol_out is not None and vol_out <= 0.5:
        st, msg = APLICADO, "Saliente sin graves y en retirada."
    elif low_out is not None and low_out <= 0.30:
        st, msg = EN_CURSO, f"LOW del saliente ya cortado. Baja ahora su volumen (deck {out_id})."
    else:
        st, msg = PENDIENTE, f"Baja LOW del saliente (deck {out_id}) a 0 y después su volumen mientras entra el entrante."
    add("outgoing", "outgoing", f"Deck {out_id} saliente", st, msg)

    cross = mixer.get("crossfader")
    if isinstance(cross, (int, float)) and in_playing and cross >= 0.5:
        st, msg = APLICADO, "Fader cruzado hacia el entrante. Transición completada."
    elif in_playing:
        st, msg = EN_CURSO, "Cruza el fader hacia el entrante en frases de 8 o 16 compases."
    else:
        st, msg = PENDIENTE, "Cruza el fader cuando el entrante ya suene."
    add("crossfader", "crossfader", "Fader", st, msg)

    return steps
