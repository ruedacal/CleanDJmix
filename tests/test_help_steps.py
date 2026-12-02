import pytest

from services.copilot.help_steps import build_help_steps, countdown_to_next_block


def _deck(title="a", bpm=128.0, camelot="8A", playing=False, elapsed=0.0, remaining=180.0, cue=0.0):
    return {
        "title": title,
        "bpm": bpm,
        "camelot": camelot,
        "is_playing": playing,
        "elapsed_sec": elapsed,
        "remaining_sec": remaining,
        "cue_sec": cue,
    }


def _states(steps):
    return {s["id"]: s["state"] for s in steps}


def _step(steps, step_id):
    return next(s for s in steps if s["id"] == step_id)


def test_no_help_without_second_loaded_deck():
    assert build_help_steps({1: _deck(playing=True), 2: {}}, {}) == []


def test_no_help_when_nothing_plays():
    assert build_help_steps({1: _deck(), 2: _deck(bpm=130.0)}, {}) == []


def test_no_help_for_empty_deck():
    empty = {"title": "", "bpm": 0.0, "is_playing": False}
    assert build_help_steps({1: _deck(playing=True), 2: empty}, {}) == []


def test_deck_2_playing_makes_deck_1_incoming():
    steps = build_help_steps({1: _deck(), 2: _deck(playing=True)}, {})
    assert _step(steps, "eq_in")["target"] == "Deck 1 EQ y volumen"
    assert _step(steps, "outgoing")["target"] == "Deck 2 saliente"


def test_eq_step_lists_every_control_still_missing():
    mixer = {"deck_1": {"gain": 0.5, "filter": 0.0, "low": 1.0, "mid": 0.5, "high": 0.5, "volume": 0.0}}
    steps = build_help_steps({1: _deck(), 2: _deck(playing=True)}, mixer)
    message = _step(steps, "eq_in")["message"]
    assert "Falta:" in message and "GAIN" in message.split("Falta:")[0]
    assert "HPF" in message.split("Falta:")[1] and "LOW" in message.split("Falta:")[1]
    assert _step(steps, "eq_in")["state"] == "en_curso"


def test_bpm_and_key_states():
    steps = build_help_steps({1: _deck(playing=True), 2: _deck(bpm=128.3, camelot="9A")}, {})
    states = _states(steps)
    assert states["bpm"] == "aplicado"
    assert states["key"] == "aplicado"


def test_incompatible_key_is_pending():
    steps = build_help_steps({1: _deck(playing=True), 2: _deck(camelot="3B")}, {})
    assert _states(steps)["key"] == "pendiente"


def test_bpm_far_apart_is_pending():
    steps = build_help_steps({1: _deck(playing=True), 2: _deck(bpm=140.0)}, {})
    assert _states(steps)["bpm"] == "pendiente"


def test_both_playing_outgoing_is_the_one_with_less_remaining():
    decks = {
        1: _deck(playing=True, remaining=30.0),
        2: _deck(playing=True, remaining=200.0),
    }
    steps = build_help_steps(decks, {})
    assert _step(steps, "outgoing")["target"] == "Deck 1 saliente"


def test_countdown_from_track_start_is_eight_bars():
    seconds, bar = countdown_to_next_block({"bpm": 120.0, "elapsed_sec": 0.0})
    assert seconds == pytest.approx(16.0)
    assert bar == 9


def test_countdown_mid_block():
    seconds, _ = countdown_to_next_block({"bpm": 120.0, "elapsed_sec": 6.0})
    assert seconds == pytest.approx(10.0)


def test_countdown_with_negative_position():
    seconds, _ = countdown_to_next_block({"bpm": 120.0, "elapsed_sec": -2.0})
    assert seconds == pytest.approx(2.0)


def test_countdown_step_appears_when_incoming_is_loaded():
    steps = build_help_steps({1: _deck(bpm=120.0, playing=True, elapsed=6.0), 2: _deck(bpm=120.0, cue=12.0)}, {})
    assert "10 s" in _step(steps, "countdown")["message"]
    assert "CUE 1 (0:12)" in _step(steps, "cue")["message"]
