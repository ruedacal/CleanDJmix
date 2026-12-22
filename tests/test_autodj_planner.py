"""
Pruebas unitarias del planificador de AutoDj: perfiles, Camelot, BPM,
normalización de registros, selección, secuenciación armónica y cues.
"""

import pytest

from services.autodj.models import SessionTrack
from services.autodj.planner import (
    build_session_cues,
    filter_tracks_by_genre,
    normalize_record,
    select_tracks,
    sequence_tracks,
)
from services.autodj.profiles import (
    CAMELOT_WHEEL,
    GENRE_LABELS,
    GENRE_PROFILES,
    INITIAL_GENRES,
    DJGenre,
    camelot_score,
    normalize_bpm_to_genre,
    normalize_camelot,
)

TECHNO = GENRE_PROFILES[DJGenre.TECHNO]
POP_ROCK = GENRE_PROFILES[DJGenre.POP_ROCK]


def _track(
    n: int,
    bpm: float | None = None,
    camelot: str | None = None,
    duration: float = 240.0,
) -> SessionTrack:
    return SessionTrack(
        path=f"/musica/pista_{n}.mp3",
        name=f"Track {n}",
        duration_sec=duration,
        bpm=bpm,
        camelot=camelot,
    )


def test_profiles_cover_all_genres_and_initial_set():
    assert len(DJGenre) == 11
    assert len(INITIAL_GENRES) == 8
    assert set(INITIAL_GENRES) <= set(DJGenre)
    assert set(GENRE_LABELS) == set(DJGenre)
    assert set(GENRE_PROFILES) == set(DJGenre)


@pytest.mark.parametrize("genre", list(DJGenre))
def test_profile_default_bpm_is_inside_its_range(genre):
    profile = GENRE_PROFILES[genre]
    assert profile.bpm_min <= profile.default_bpm <= profile.bpm_max
    assert profile.max_tempo_stretch_pct > 0


@pytest.mark.parametrize(
    ("bpm", "expected"),
    [
        (128.0, 128.0),
        (64.0, 128.0),
        (268.0, 134.0),
        (40.0, None),
        (None, None),
        (0.0, None),
        (-5.0, None),
        (float("nan"), None),
        (float("inf"), None),
    ],
)
def test_normalize_bpm_to_genre(bpm, expected):
    assert normalize_bpm_to_genre(bpm, TECHNO) == expected


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("8A", "8A", 1.0),
        ("8A", "9A", 0.92),
        ("12A", "1A", 0.92),
        ("8A", "8B", 0.88),
        ("8A", "10A", 0.72),
        ("8A", "11B", pytest.approx(0.31)),
        ("1A", "7A", 0.20),
        ("8A", None, 0.65),
        ("8A", "13A", 0.65),
    ],
)
def test_camelot_score(a, b, expected):
    assert camelot_score(a, b) == expected


def test_camelot_wheel_has_24_keys():
    assert len(CAMELOT_WHEEL) == 24


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(" 8a ", "8A"), ("13A", None), ("", None), (None, None)],
)
def test_normalize_camelot(raw, expected):
    assert normalize_camelot(raw) == expected


def test_sequence_empty_and_single_track():
    assert sequence_tracks([], TECHNO) == []
    only = _track(1, bpm=130.0, camelot="8A")
    assert sequence_tracks([only], TECHNO) == [only]


def test_sequence_is_a_permutation_and_keeps_unknown_bpm_tracks():
    tracks = [
        _track(1, bpm=None, camelot=None),
        _track(2, bpm=140.0, camelot="9A"),
        _track(3, bpm=130.0, camelot="8A"),
        _track(4, bpm=None, camelot="8A"),
    ]
    ordered = sequence_tracks(tracks, TECHNO)
    assert sorted(t.path for t in ordered) == sorted(t.path for t in tracks)


def test_sequence_starts_with_known_bpm_closest_to_profile_default():
    unknown = _track(1, bpm=None)
    far = _track(2, bpm=140.0)
    closest = _track(3, bpm=130.0)
    ordered = sequence_tracks([unknown, far, closest], TECHNO)
    assert ordered[0].path == closest.path


def test_sequence_ties_keep_input_order():
    tracks = [_track(n, bpm=128.0, camelot="8A") for n in range(1, 4)]
    ordered = sequence_tracks(tracks, TECHNO)
    assert [t.path for t in ordered] == [t.path for t in tracks]


def test_master_bpm_is_median_of_known_genre_bpms():
    tracks = [_track(1, bpm=128.0), _track(2, bpm=130.0), _track(3, bpm=140.0)]
    plan = build_session_cues(tracks, TECHNO)
    assert plan.master_bpm == 130.0
    assert plan.master_bpm_is_default is False


def test_master_bpm_override_wins_and_is_not_default():
    plan = build_session_cues([_track(1, bpm=128.0)], TECHNO, master_bpm_override=126.0)
    assert plan.master_bpm == 126.0
    assert plan.master_bpm_is_default is False


def test_master_bpm_falls_back_to_profile_default_when_nothing_known():
    plan = build_session_cues([_track(1), _track(2)], TECHNO)
    assert plan.master_bpm == TECHNO.default_bpm
    assert plan.master_bpm_is_default is True


def test_empty_session_has_no_cues_and_zero_length():
    plan = build_session_cues([], TECHNO)
    assert plan.cues == []
    assert plan.total_est_sec == 0.0


def test_tempo_adjust_is_zero_when_source_matches_master():
    plan = build_session_cues([_track(1, bpm=128.0)], TECHNO, master_bpm_override=128.0)
    cue = plan.cues[0]
    assert cue.tempo_adjust_pct == 0.0
    assert cue.tempo_ratio == 1.0


def test_tempo_adjust_is_clipped_to_profile_limit():
    plan = build_session_cues([_track(1, bpm=128.0)], TECHNO, master_bpm_override=100.0)
    cue = plan.cues[0]
    assert cue.tempo_adjust_pct == -TECHNO.max_tempo_stretch_pct
    assert cue.tempo_ratio == pytest.approx(1.0 - TECHNO.max_tempo_stretch_pct / 100.0)


def test_unknown_source_bpm_gets_no_fabricated_stretch():
    plan = build_session_cues([_track(1, bpm=None), _track(2, bpm=128.0)], TECHNO, master_bpm_override=128.0)
    unknown = plan.cues[0]
    assert unknown.genre_bpm is None
    assert unknown.tempo_adjust_pct is None
    assert unknown.tempo_ratio is None
    assert unknown.synced_bpm == 128.0


def test_techno_cue_values_at_128_bpm():
    tracks = [_track(1, bpm=128.0, duration=300.0), _track(2, bpm=128.0, duration=200.0)]
    plan = build_session_cues(tracks, TECHNO, master_bpm_override=128.0)
    first, second = plan.cues
    assert first.cue_in_sec == 0.0
    assert first.cue_out_sec == 300.0
    assert first.transition_start_sec == 270.0
    assert first.transition_duration_sec == 30.0
    assert first.eq_low_swap_sec == 285.0
    assert second.cue_in_sec == 30.0
    assert second.cue_out_sec == 180.0
    assert second.transition_start_sec == 150.0


def test_positions_are_one_based_and_harmonic_last_is_none():
    tracks = [_track(1, bpm=128.0, camelot="8A"), _track(2, bpm=128.0, camelot="9A")]
    plan = build_session_cues(tracks, TECHNO)
    assert [c.position for c in plan.cues] == [1, 2]
    assert plan.cues[0].harmonic_to_next == 0.92
    assert plan.cues[-1].harmonic_to_next is None


def test_harmonic_to_next_is_none_when_key_unknown():
    tracks = [_track(1, bpm=128.0, camelot="8A"), _track(2, bpm=128.0, camelot=None)]
    plan = build_session_cues(tracks, TECHNO)
    assert plan.cues[0].harmonic_to_next is None


def test_profile_without_low_cut_swap_has_no_eq_swap():
    tracks = [_track(1, bpm=120.0, duration=240.0), _track(2, bpm=120.0, duration=240.0)]
    plan = build_session_cues(tracks, POP_ROCK)
    assert all(c.eq_low_swap_sec is None for c in plan.cues)
    assert all(c.filter_type == POP_ROCK.filter_type for c in plan.cues)
    assert all(c.crossfade_curve == POP_ROCK.crossfade_curve for c in plan.cues)


@pytest.mark.parametrize("genre", list(INITIAL_GENRES))
def test_cue_invariants_hold_for_every_initial_genre(genre):
    durations = [30.0, 60.0, 180.0, 420.0]
    bpms = [90.0, 124.0, 128.0, 140.0, None]
    tracks = [
        _track(i + 1, bpm=bpms[i % len(bpms)], camelot="8A", duration=durations[i % len(durations)])
        for i in range(10)
    ]
    plan = build_session_cues(tracks, GENRE_PROFILES[genre])
    assert plan.total_est_sec > 0
    eps = 1e-6
    for cue in plan.cues:
        assert 0.0 <= cue.cue_in_sec < cue.cue_out_sec <= cue.duration_sec + eps
        assert cue.cue_in_sec <= cue.transition_start_sec <= cue.cue_out_sec + eps
        assert cue.transition_duration_sec >= 0.0
        assert cue.transition_start_sec + cue.transition_duration_sec <= cue.cue_out_sec + eps
        if cue.eq_low_swap_sec is not None:
            assert cue.transition_start_sec <= cue.eq_low_swap_sec <= cue.cue_out_sec + eps


def test_normalize_record_folder_shape():
    rec = {
        "file_path": "/Users/admin/Music/acid_line.flac",
        "title": "Acid Line",
        "artist": "DJ Test",
        "bpm": "125.00",
        "key": "8a",
        "duration": "5:38",
    }
    track = normalize_record(rec)
    assert track is not None
    assert track.path == "/Users/admin/Music/acid_line.flac"
    assert track.name == "Acid Line"
    assert track.artist == "DJ Test"
    assert track.bpm == 125.0
    assert track.camelot == "8A"
    assert track.duration_sec == 338.0


def test_normalize_record_collection_with_nulls_is_discarded():
    rec = {
        "path": "/Users/admin/Music/incomplete.flac",
        "title": "Test Title",
        "artist": "Test Artist",
        "b": None,
        "k": None,
        "initialkey": None,
        "duration": None,
        "t": None,
        "a": None,
        "f": None,
    }
    assert normalize_record(rec) is None


def test_normalize_record_unknown_tokens_and_edge_cases():
    track = normalize_record({
        "path": r"C:\Musica\Track.mp3",
        "bpm": "300",
        "initialkey": "--",
        "duration": "1:02:03",
    })
    assert track is not None
    assert track.name == "Track"
    assert track.bpm is None
    assert track.camelot is None
    assert track.duration_sec == 3723.0

    for invalid_key in ("13A", "Am"):
        t_bad_key = normalize_record({
            "path": "/m/a.mp3",
            "duration": "3:00",
            "camelot": invalid_key,
        })
        assert t_bad_key is not None
        assert t_bad_key.camelot is None

    assert normalize_record({"path": "/m/a.mp3", "duration": "00:00"}) is None
    assert normalize_record({"path": "/m/a.mp3", "duration": "no-time"}) is None
    assert normalize_record({"duration": "3:00"}) is None


def test_select_tracks_dedupes_ranks_by_tier_distance_and_truncates():
    tracks = [
        SessionTrack(path="/m/unknown.mp3", name="Unknown", duration_sec=200.0, bpm=None),
        SessionTrack(path="/m/halftime.mp3", name="Half", duration_sec=200.0, bpm=67.0),
        SessionTrack(path="/m/far.mp3", name="Far", duration_sec=200.0, bpm=140.0),
        SessionTrack(path="/m/exact.mp3", name="Exact", duration_sec=200.0, bpm=134.0),
        SessionTrack(path="/m/exact.mp3", name="Exact Dup", duration_sec=210.0, bpm=130.0),
    ]
    selected = select_tracks(tracks, TECHNO, target_count=3)
    assert [t.path for t in selected] == [
        "/m/exact.mp3",
        "/m/far.mp3",
        "/m/halftime.mp3",
    ]
    assert selected[0].name == "Exact"


def test_normalize_record_extracts_and_cleans_genre_tags():
    t1 = normalize_record({
        "path": "/m/tech.flac",
        "duration": "4:00",
        "genre": "Tech House",
        "subgenre": "Minimal Tech House",
        "e": 78,
        "dance": 91,
        "cover": "/cover?path=/m/tech.flac",
    })
    t2 = normalize_record({
        "path": "/m/unk.flac",
        "duration": "4:00",
        "genre": "Desconocido",
        "subgenre": "--",
        "energy": 0.72,
    })
    assert t1 is not None and t1.genre == "Tech House" and t1.subgenre == "Minimal Tech House"
    assert t1.energy == 78 and t1.danceability == 91 and t1.cover == "/cover?path=/m/tech.flac"
    assert t1.intensity == 82 and t1.valence == 45 and t1.format == "FLAC"
    assert t2 is not None and t2.genre is None and t2.subgenre is None
    assert t2.energy == 72 and t2.danceability is None and t2.intensity == 72 and t2.valence == 45


def test_club_and_quick_mix_modes_use_structural_cues_and_downbeat():
    rec = {
        "path": "/m/club.flac",
        "title": "Club Weapon",
        "bpm": "134.00",
        "duration": "6:00",
        "first_downbeat_ms": 120.0,
        "lufs": -7.5,
        "cues": [
            {"id": 1, "short_name": "Kick / Intro", "pos_ms": 120},
            {"id": 2, "short_name": "Hi-Hats In", "pos_ms": 28776},
            {"id": 5, "short_name": "Drop 1", "pos_ms": 114746},
            {"id": 6, "short_name": "Mid Break", "pos_ms": 143402},
            {"id": 7, "short_name": "Drop 2", "pos_ms": 186387},
        ],
    }
    track1 = normalize_record(rec)
    track2 = normalize_record({**rec, "path": "/m/club2.flac", "title": "Next Weapon"})
    assert track1 is not None and track2 is not None
    assert track1.first_downbeat_sec == 0.12
    assert len(track1.hot_cues) == 5

    club = build_session_cues([track1, track2], TECHNO, master_bpm_override=134.0, mix_mode="club")
    assert club.cues[0].cue_in_sec == 0.12
    assert club.cues[0].cue_out_sec == pytest.approx(186.387, abs=0.01)
    assert club.cues[0].gain_trim_db == -1.5
    assert club.cues[1].cue_in_sec == pytest.approx(28.776, abs=0.01)
    assert club.cues[1].cue_in_label == "Hi-Hats In"

    quick = build_session_cues([track1, track2], TECHNO, master_bpm_override=134.0, mix_mode="quick")
    assert quick.cues[0].cue_out_sec <= club.cues[0].cue_out_sec


def test_filter_tracks_by_genre_matches_precisely_without_cross_bleed():
    tracks = [
        SessionTrack(path="/m/1.flac", name="T1", duration_sec=240.0, genre="Techno"),
        SessionTrack(path="/m/2.flac", name="T2", duration_sec=240.0, genre="Tech House"),
        SessionTrack(path="/m/3.flac", name="T3", duration_sec=240.0, genre="Hard Techno"),
        SessionTrack(path="/m/4.flac", name="T4", duration_sec=240.0, genre="House", subgenre="Progressive House"),
        SessionTrack(path="/m/5.flac", name="T5", duration_sec=240.0, genre=None),
    ]
    techno_only = filter_tracks_by_genre(tracks, DJGenre.TECHNO)
    house_only = filter_tracks_by_genre(tracks, DJGenre.HOUSE)
    tech_house_only = filter_tracks_by_genre(tracks, DJGenre.TECH_HOUSE)
    custom_only = filter_tracks_by_genre(tracks, DJGenre.TECHNO, custom_tags=["Progressive House", "Hard Techno"])

    assert [t.path for t in techno_only] == ["/m/1.flac"]
    assert [t.path for t in house_only] == ["/m/4.flac"]
    assert [t.path for t in tech_house_only] == ["/m/2.flac"]
    assert [t.path for t in custom_only] == ["/m/3.flac", "/m/4.flac"]


def test_hot_cues_preserve_colors_bars_and_roles_or_synthesize_all_8():
    raw_rec = {
        "path": "/m/with_cues.flac",
        "title": "Con Cues",
        "bpm": "134.0",
        "duration": "6:00",
        "first_downbeat_ms": 150,
        "cues": [
            {"id": 1, "bar": 1, "short_name": "Intro", "pos_ms": 150, "color": "#ef4444"},
            {"id": 2, "bar": 17, "short_name": "Hi-Hats", "pos_ms": 28807, "color": "#f97316"},
            {"id": 5, "bar": 89, "short_name": "Drop 1", "pos_ms": 157761, "color": "#06b6d4"},
            {"id": 8, "bar": 161, "short_name": "Outro", "pos_ms": 286716},
        ],
    }
    t_with = normalize_record(raw_rec)
    t_without = normalize_record({
        "path": "/m/no_cues.flac",
        "title": "Sin Cues",
        "bpm": "134.0",
        "duration": "6:30",
        "first_downbeat_ms": 200,
    })
    assert t_with is not None and t_without is not None
    assert len(t_with.hot_cues) == 4
    assert t_with.hot_cues[0].color == "#ef4444"
    assert t_with.hot_cues[0].bar == 1
    assert t_with.hot_cues[3].color == "#ec4899"
    assert t_without.hot_cues == []

    plan = build_session_cues([t_with, t_without], TECHNO, master_bpm_override=134.0, mix_mode="club")
    first, second = plan.cues
    assert first.hot_cues[0].role == "cue_in"
    assert any(c.role == "cue_out" for c in first.hot_cues)
    assert len(second.hot_cues) == 8
    assert [c.id for c in second.hot_cues] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert all(c.color and c.color.startswith("#") for c in second.hot_cues)
    assert any(c.role == "cue_in" for c in second.hot_cues)


REGGAETON = GENRE_PROFILES[DJGenre.REGGAETON]


def test_reggaeton_selects_sweet_spot_92_to_98_first():
    tracks = [
        SessionTrack(path="/m/edge.mp3", name="Edge 90", duration_sec=200.0, bpm=90.5),
        SessionTrack(path="/m/unknown.mp3", name="Unknown", duration_sec=200.0, bpm=None),
        SessionTrack(path="/m/half.mp3", name="Half 47.5", duration_sec=200.0, bpm=47.5),
        SessionTrack(path="/m/modern96.mp3", name="Modern 96", duration_sec=200.0, bpm=96.0),
        SessionTrack(path="/m/modern95.mp3", name="Modern 95", duration_sec=200.0, bpm=95.0),
    ]
    selected = select_tracks(tracks, REGGAETON, 5)
    assert [t.name for t in selected] == [
        "Modern 95",
        "Modern 96",
        "Edge 90",
        "Half 47.5",
        "Unknown",
    ]


def test_reggaeton_extended_vs_original_transitions_and_last_4_beats_swap():
    ext_track = normalize_record({
        "path": "/m/perreo_extended.flac",
        "title": "Perreo Nocturno (Extended Intro)",
        "bpm": "95.0",
        "key": "8A",
        "duration": "4:15",
    })
    orig_track = normalize_record({
        "path": "/m/hit_original.flac",
        "title": "Hit Urbano",
        "bpm": "96.0",
        "key": "9A",
        "duration": "2:55",
    })
    assert ext_track is not None and orig_track is not None

    plan = build_session_cues([ext_track, orig_track], REGGAETON, master_bpm_override=95.0, mix_mode="club")
    c_ext, c_orig = plan.cues

    # Extended: transición de 4 compases (~10.1s a 95 BPM) y swap en los últimos 4 tiempos
    assert c_ext.reggaeton_edition == "extended"
    assert c_ext.key_lock is True
    assert 9.5 <= c_ext.transition_duration_sec <= 10.6
    assert c_ext.eq_low_swap_sec == pytest.approx(c_ext.cue_out_sec - 4.0 * c_ext.source_beat_sec, abs=0.05)
    assert "Beat Útil" in c_ext.hot_cues[0].name
    assert any("Entrada Vocal" in hc.name for hc in c_ext.hot_cues)
    assert c_ext.echo_out_sec is None

    # Original corta: transición directa de 2 compases (~5.0s), Loop Base 4T + Echo Tail + Key Lock
    assert c_orig.reggaeton_edition == "original"
    assert c_orig.key_lock is True
    assert 4.5 <= c_orig.transition_duration_sec <= 5.5
    assert c_orig.eq_low_swap_sec == pytest.approx(c_orig.cue_out_sec - 4.0 * c_orig.source_beat_sec, abs=0.05)
    assert c_orig.echo_out_sec is not None and c_orig.transition_start_sec <= c_orig.echo_out_sec <= c_orig.cue_out_sec
    assert c_orig.loop_base_bars == 1
    assert c_orig.vocal_safe_hint is not None and "Key Lock" in c_orig.vocal_safe_hint


def test_reggaeton_sequence_prefers_smooth_bpm_to_protect_vocals():
    start = SessionTrack(path="/m/1.mp3", name="Start", duration_sec=200.0, bpm=95.0, camelot="8A", energy=78)
    harsh_jump = SessionTrack(path="/m/2.mp3", name="Harsh", duration_sec=200.0, bpm=101.5, camelot="8A", energy=78)
    smooth_next = SessionTrack(path="/m/3.mp3", name="Smooth", duration_sec=200.0, bpm=96.0, camelot="9A", energy=80)
    ordered = sequence_tracks([start, harsh_jump, smooth_next], REGGAETON)
    assert ordered[0].path == start.path
    assert ordered[1].path == smooth_next.path


def test_reggaeton_standard_album_track_uses_short_vocal_handoff_and_real_outro():
    standard_album = normalize_record({
        "path": "/m/album_352.mp3",
        "title": "Tema Radio Largo",
        "bpm": "96.0",
        "key": "6A",
        "duration": "3:52",
        "cues": [
            {"id": 1, "name": "Primer Golpe (Intro)", "pos_ms": 100},
            {"id": 2, "name": "Hi-Hats / Percusión", "pos_ms": 40000},
        ],
    })
    plan = build_session_cues([standard_album, standard_album], REGGAETON, master_bpm_override=96.0, mix_mode="club")
    c = plan.cues[0]
    assert c.reggaeton_edition == "original"
    assert c.loop_base_bars == 1
    assert 4.5 <= c.transition_duration_sec <= 5.5
    assert c.cue_out_sec > 150.0

