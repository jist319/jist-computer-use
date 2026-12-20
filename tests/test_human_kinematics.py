"""Unit tests for the 4 anti-risk-control human kinematics & physiological timing layers."""

from __future__ import annotations

import random

from jist_computer_use.desktop_ops import should_use_burst_keystrokes
from jist_computer_use.human_kinematics import (
    HumanTrajectoryController,
    chord_timing_profile_s,
    hashtag_popup_wait_s,
    human_reading_wait_ms,
    keystroke_inter_char_delay_s,
    parse_key_chord,
    plan_inertial_scroll_strokes,
    plan_micro_overshoot,
    saccade_step_pause_s,
    sample_box_landing_point,
    sample_glide_speed_factor,
    sample_idle_breathing_drift,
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


def test_glide_velocity_variance_micro_overshoot_and_reading_jitter() -> None:
    rng = random.Random(20261220)

    # 1) Per-glide velocity factor fluctuates naturally around 1.9 without flat constants
    speeds = [sample_glide_speed_factor(1.9, rng=rng) for _ in range(30)]
    assert len(set(speeds)) >= 25
    assert all(1.9 * 0.71 <= s <= 1.9 * 1.33 for s in speeds)

    # 2) Two-Submovement micro-overshoot: never triggers on short (<520px) glides, ~22% on long glides
    short_hits = [
        plan_micro_overshoot((400, 400), (650, 500), 2560, 1600, rng=rng) for _ in range(60)
    ]
    assert all(h is None for h in short_hits)

    long_hits = [
        plan_micro_overshoot((120, 180), (1680, 1060), 2560, 1600, rng=rng) for _ in range(200)
    ]
    triggered = [h for h in long_hits if h is not None]
    assert 24 <= len(triggered) <= 68
    for h in triggered:
        ox, oy = h["overshoot_xy"]
        assert 4 <= ox <= 2556 and 4 <= oy <= 1596
        assert 3.5 <= h["overshoot_px"] <= 11.0
        assert 0.022 <= h["correction_pause_s"] <= 0.055

    # 3) De-periodicized `wait` reading cadence & idle breathing drift
    assert human_reading_wait_ms(80, jitter=True, rng=rng) == 80
    assert human_reading_wait_ms(3000, jitter=False, rng=rng) == 3000
    reading_waits = [human_reading_wait_ms(3000, jitter=True, rng=rng) for _ in range(30)]
    assert len(set(reading_waits)) >= 24
    assert all(2500 <= w <= 5200 for w in reading_waits)

    drifts = [sample_idle_breathing_drift(900, 600, 2560, 1600, rng=rng) for _ in range(100)]
    non_none_drifts = [d for d in drifts if d is not None]
    assert 20 <= len(non_none_drifts) <= 55
    assert all(abs(d[0] - 900) <= 3 and abs(d[1] - 600) <= 2 for d in non_none_drifts)

    # 4) Short ASCII / timestamp burst typing vs CJK / long text paste routing
    assert should_use_burst_keystrokes("2026-12-21 18:05", "auto") is True
    assert should_use_burst_keystrokes("Claude Code", "auto") is True
    assert should_use_burst_keystrokes("2026-12-21 18:05", "paste") is False
    assert should_use_burst_keystrokes("中文标题自动走粘贴", "auto") is False
    assert should_use_burst_keystrokes("a" * 40, "auto") is False

    fast_bursts = [keystroke_inter_char_delay_s("e", "r", rng=rng) for _ in range(40)]
    slow_trans = [keystroke_inter_char_delay_s("1", ":", rng=rng) for _ in range(40)]
    assert (sum(slow_trans) / len(slow_trans)) > (sum(fast_bursts) / len(fast_bursts)) * 1.4


def test_native_human_trajectory_controller_arc_endpoints_and_fitts_scaling() -> None:
    ctrl = HumanTrajectoryController(num_points=45, jitter_amplitude=0.3, speed_factor=2.6, straight=False)
    xy, dt = ctrl.generate_trajectory((100.0, 120.0), (1400.0, 920.0), seed=42)

    assert xy.shape == (45, 2)
    assert dt.shape == (45,)
    assert tuple(xy[0]) == (100.0, 120.0)
    assert tuple(xy[-1]) == (1400.0, 920.0)
    assert dt[0] == 0.0
    assert all(float(d) > 0.0 for d in dt[1:])

    # Non-straight human wrist trajectory must deviate naturally from a robotic geometric chord
    dx, dy = 1300.0, 800.0
    dist = (dx * dx + dy * dy) ** 0.5
    max_perp = max(
        abs(((float(pt[0]) - 100.0) * (-dy) + (float(pt[1]) - 120.0) * dx) / dist)
        for pt in xy[1:-1]
    )
    assert 8.0 <= max_perp <= 110.0

    # Fitts's-Law duration scales monotonically from short moves to cross-screen glides
    _, dt_short = ctrl.generate_trajectory((200.0, 200.0), (260.0, 220.0), seed=11)
    _, dt_long = ctrl.generate_trajectory((100.0, 100.0), (1600.0, 1000.0), seed=11)
    assert 0.08 <= (float(dt_short.sum()) / 2.6) <= 0.22
    assert 0.30 <= (float(dt_long.sum()) / 2.6) <= 0.62
    assert float(dt_long.sum()) > float(dt_short.sum()) * 2.4
