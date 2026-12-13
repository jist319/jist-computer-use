"""Unit tests for the 4 anti-risk-control human kinematics & physiological timing layers."""

from __future__ import annotations

import random

from human_computer_use.human_kinematics import (
    chord_timing_profile_s,
    hashtag_popup_wait_s,
    parse_key_chord,
    plan_inertial_scroll_strokes,
    saccade_step_pause_s,
    sample_box_landing_point,
)


def test_2d_truncated_gaussian_box_landing_never_spills_or_repeats_center() -> None:
    rng = random.Random(2026)
    button_box = {"left": 500, "top": 400, "right": 700, "bottom": 448}
    pts = [sample_box_landing_point(button_box, 2560, 1600, rng=rng) for _ in range(120)]

    # Must have rich 2D variance (not hitting exact geometric center (600, 424) every time)
    distinct_pts = {(p["x"], p["y"]) for p in pts}
    assert len(distinct_pts) >= 35

    # Every single sample must stay strictly inside the safe central region of the button
    for p in pts:
        assert 545 <= p["x"] <= 655
        assert 410 <= p["y"] <= 438

    # Wide horizontal input bar (e.g. 900x48 address/title bar) biases mean slightly left-of-center
    wide_input = {"left": 400, "top": 110, "right": 1300, "bottom": 158}
    wide_pts = [sample_box_landing_point(wide_input, 2560, 1600, rng=rng) for _ in range(150)]
    avg_x = sum(p["x"] for p in wide_pts) / len(wide_pts)
    geometric_mid_x = 850
    assert 720 <= avg_x < (geometric_mid_x - 30)


def test_parse_key_chord_and_staggered_timings() -> None:
    assert parse_key_chord("ctrl+v") == (["Control_L"], "v")
    assert parse_key_chord("ctrl+a") == (["Control_L"], "a")
    assert parse_key_chord("ctrl+shift+Tab") == (["Control_L", "Shift_L"], "Tab")
    assert parse_key_chord("Return") == ([], "Return")
    assert parse_key_chord("ctrl+1") == (["Control_L"], "1")
    assert parse_key_chord("space") == ([], "space")

    rng = random.Random(42)
    t = chord_timing_profile_s(rng=rng)
    assert 0.018 <= t["modifier_lead_s"] <= 0.082
    assert 0.024 <= t["key_dwell_s"] <= 0.096
    assert 0.010 <= t["modifier_trail_s"] <= 0.065


def test_lognormal_physiological_pauses_eliminate_flat_constants() -> None:
    rng = random.Random(99)
    tag_waits = [round(hashtag_popup_wait_s(420, rng=rng), 4) for _ in range(10)]
    assert len(set(tag_waits)) >= 8
    for w in tag_waits:
        assert 0.30 <= w <= 0.63

    saccades = [round(saccade_step_pause_s(rng=rng), 4) for _ in range(10)]
    assert len(set(saccades)) >= 8
    for s in saccades:
        assert 0.072 <= s <= 0.295


def test_inertial_scroll_damping_and_multi_stroke_splitting() -> None:
    rng = random.Random(7)
    # Single 8-notch flick: average tail delay is slower than mid-flick peak speed
    single = plan_inertial_scroll_strokes(8, rng=rng)
    assert len(single) == 1
    assert single[0]["notches"] == 8
    assert single[0]["post_stroke_pause_s"] == 0.0

    # Average over 30 runs to verify frictional tail damping > mid-flick interval
    mid_vals = []
    tail_vals = []
    for seed in range(30):
        delays = plan_inertial_scroll_strokes(8, rng=random.Random(seed))[0]["inter_notch_delays_s"]
        mid_vals.append(delays[2])
        tail_vals.append(delays[-1])
    assert (sum(tail_vals) / len(tail_vals)) > (sum(mid_vals) / len(mid_vals)) * 2.2

    # Long 18-notch scroll splits into multiple finger strokes with finger-lift pauses
    multi = plan_inertial_scroll_strokes(18, rng=rng)
    assert len(multi) >= 2
    assert sum(s["notches"] for s in multi) == 18
    assert 0.14 <= multi[0]["post_stroke_pause_s"] <= 0.32
    assert multi[-1]["post_stroke_pause_s"] == 0.0
