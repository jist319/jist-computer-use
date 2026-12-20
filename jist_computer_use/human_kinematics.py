"""Human motor kinematics & physiological timing distributions for anti-risk-control realism.

Implements five key behavioral layers:
1. Fitts's-Law + asymmetric Minimum-Jerk wrist-arc trajectory synthesis with correlated hand tremor.
2. 2D truncated-Gaussian bounding-box landing (eliminates robotic exact-center pixel hits).
3. Log-normal physiological micro-timing (aim settle, finger press dwell, visual saccade pauses,
   and hashtag wait jitter).
4. Staggered modifier-chord key timing specs (human lead-in hold, key dwell, trailing modifier release).
5. Multi-stroke inertial & damped scroll-wheel cadence (fast mid-flick + frictional tail + finger lift).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any

import numpy as np

_MODIFIER_ALIASES: dict[str, str] = {
    "ctrl": "Control_L",
    "control": "Control_L",
    "control_l": "Control_L",
    "control_r": "Control_R",
    "shift": "Shift_L",
    "shift_l": "Shift_L",
    "shift_r": "Shift_R",
    "alt": "Alt_L",
    "alt_l": "Alt_L",
    "meta": "Super_L",
    "super": "Super_L",
    "win": "Super_L",
}

_KEY_ALIASES: dict[str, str] = {
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "backspace": "BackSpace",
    "bs": "BackSpace",
    "tab": "Tab",
    "space": "space",
    "del": "Delete",
    "delete": "Delete",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pgup": "Prior",
    "pagedown": "Next",
    "pgdn": "Next",
}


def lognormal_delay_s(
    median_ms: float,
    sigma: float = 0.30,
    min_ms: float | None = None,
    max_ms: float | None = None,
    rng: random.Random | None = None,
) -> float:
    """Sample a right-skewed human physiological latency in seconds."""
    r = rng or random
    lo = min_ms if min_ms is not None else (median_ms * 0.52)
    hi = max_ms if max_ms is not None else (median_ms * 2.15)
    z = r.gauss(0.0, 1.0)
    ms = median_ms * math.exp(sigma * z)
    clamped_ms = max(lo, min(hi, ms))
    return clamped_ms / 1000.0


def aim_settle_delay_s(rng: random.Random | None = None) -> float:
    """Visual confirmation pause between cursor stopping on target and finger pressing mouse."""
    return lognormal_delay_s(52.0, sigma=0.32, min_ms=26.0, max_ms=118.0, rng=rng)


def button_dwell_delay_s(rng: random.Random | None = None) -> float:
    """Mouse button press-to-release duration (mousedown -> mouseup)."""
    return lognormal_delay_s(58.0, sigma=0.28, min_ms=34.0, max_ms=128.0, rng=rng)


def multi_click_gap_s(rng: random.Random | None = None) -> float:
    """Gap between clicks in a double/triple click."""
    return lognormal_delay_s(82.0, sigma=0.25, min_ms=48.0, max_ms=148.0, rng=rng)


def saccade_step_pause_s(rng: random.Random | None = None) -> float:
    """Natural human eye-saccade / cognitive transition pause between consecutive UI actions."""
    return lognormal_delay_s(138.0, sigma=0.34, min_ms=72.0, max_ms=295.0, rng=rng)


def hashtag_popup_wait_s(base_ms: int = 420, rng: random.Random | None = None) -> float:
    """Non-uniform human wait for hashtag autocomplete popup before hitting confirm key."""
    med = float(max(120, min(3000, base_ms)))
    return lognormal_delay_s(
        med,
        sigma=0.22,
        min_ms=max(100.0, med * 0.74),
        max_ms=min(3500.0, med * 1.46),
        rng=rng,
    )


def chord_timing_profile_s(rng: random.Random | None = None) -> dict[str, float]:
    """Return staggered human finger timings for modifier + key shortcuts (e.g. Ctrl+V)."""
    return {
        "modifier_lead_s": lognormal_delay_s(36.0, sigma=0.32, min_ms=18.0, max_ms=82.0, rng=rng),
        "key_dwell_s": lognormal_delay_s(48.0, sigma=0.28, min_ms=24.0, max_ms=96.0, rng=rng),
        "modifier_trail_s": lognormal_delay_s(25.0, sigma=0.35, min_ms=10.0, max_ms=65.0, rng=rng),
    }


def sample_box_landing_point(
    pixel_box: dict[str, int],
    desktop_w: int,
    desktop_h: int,
    rng: random.Random | None = None,
) -> dict[str, int]:
    """Sample a 2D truncated-Gaussian human click landing coordinate inside `pixel_box`.

    - Never repeatedly hits the exact geometric center pixel `(w/2, h/2)`.
    - Slightly favors left-of-center (`42%`) on wide horizontal text input bars, matching
      real human visual targeting on search/title bars.
    - Truncates strictly within the safe inner core of the box so clicks never spill outside.
    """
    r = rng or random
    left = int(pixel_box["left"])
    right = int(pixel_box["right"])
    top = int(pixel_box["top"])
    bottom = int(pixel_box["bottom"])

    bw = max(1, right - left)
    bh = max(1, bottom - top)

    # Wide horizontal input bars (e.g., address bar / title field): humans aim slightly left of center
    is_wide_input = (bw >= 460) and (bh <= 96)
    mean_x = left + bw * (0.42 if is_wide_input else 0.50)
    mean_y = top + bh * 0.50

    sigma_x = bw * 0.11
    sigma_y = bh * 0.11

    # Inner safe bounds: stay inside central ~44% of box and at least 4px inside edges when large enough
    margin_x = max(4.0, bw * 0.26) if bw >= 12 else (bw * 0.25)
    margin_y = max(3.0, bh * 0.26) if bh >= 10 else (bh * 0.25)

    min_x = left + margin_x
    max_x = right - margin_x
    if min_x > max_x:
        min_x = max_x = left + bw * 0.5

    min_y = top + margin_y
    max_y = bottom - margin_y
    if min_y > max_y:
        min_y = max_y = top + bh * 0.5

    raw_x = r.gauss(mean_x, sigma_x)
    raw_y = r.gauss(mean_y, sigma_y)

    px = round(max(min_x, min(max_x, raw_x)))
    py = round(max(min_y, min(max_y, raw_y)))

    px = max(3, min(desktop_w - 3, px))
    py = max(3, min(desktop_h - 3, py))
    return {"x": px, "y": py}


def jitter_target_point(
    x: int,
    y: int,
    desktop_w: int,
    desktop_h: int,
    sigma_px: float = 1.4,
    max_offset_px: int = 3,
    rng: random.Random | None = None,
) -> tuple[int, int]:
    """Apply subtle physiological hand micro-variance (±1~3px) to fixed point clicks."""
    if sigma_px <= 0 or max_offset_px <= 0:
        return max(3, min(desktop_w - 3, x)), max(3, min(desktop_h - 3, y))
    r = rng or random
    dx = round(max(-max_offset_px, min(max_offset_px, r.gauss(0.0, sigma_px))))
    dy = round(max(-max_offset_px, min(max_offset_px, r.gauss(0.0, sigma_px))))
    return (
        max(3, min(desktop_w - 3, x + dx)),
        max(3, min(desktop_h - 3, y + dy)),
    )


def parse_key_chord(chord: str) -> tuple[list[str], str] | None:
    """Parse an xdotool-style key or chord (e.g. 'ctrl+v', 'ctrl+shift+Tab', 'Return')
    into `(modifier_keysyms, main_keysym)`. Returns None if multi-sequence or unsupported.
    """
    cleaned = chord.strip()
    if not cleaned or " " in cleaned:
        return None

    parts = [p.strip() for p in cleaned.split("+") if p.strip()]
    if not parts:
        return None

    modifiers: list[str] = []
    for mod_raw in parts[:-1]:
        mod_sym = _MODIFIER_ALIASES.get(mod_raw.lower())
        if not mod_sym:
            return None
        if mod_sym not in modifiers:
            modifiers.append(mod_sym)

    raw_key = parts[-1]
    lower_key = raw_key.lower()
    if lower_key in _MODIFIER_ALIASES and not modifiers:
        return [], _MODIFIER_ALIASES[lower_key]

    if lower_key in _KEY_ALIASES:
        main_sym = _KEY_ALIASES[lower_key]
    elif len(raw_key) == 1 and raw_key.isalnum():
        # In X11 chords like ctrl+v / ctrl+a / ctrl+l, lowercase keysym matches physical keycode
        main_sym = raw_key.lower() if modifiers else raw_key
    else:
        main_sym = raw_key

    return modifiers, main_sym


def plan_inertial_scroll_strokes(
    total_notches: int,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """Plan realistic finger-flick scroll strokes with mid-flick acceleration & tail damping.

    Returns a list of stroke dicts:
      `{"notches": k, "inter_notch_delays_s": [...], "post_stroke_pause_s": float}`
    """
    r = rng or random
    remaining = max(1, min(60, int(total_notches)))
    strokes: list[int] = []

    while remaining > 0:
        if remaining <= 9:
            strokes.append(remaining)
            break
        flick = min(remaining, r.randint(5, 8))
        # Avoid leaving a tiny orphaned 1-notch stroke at the very end
        if remaining - flick == 1:
            flick -= 1
        strokes.append(flick)
        remaining -= flick

    plan: list[dict[str, Any]] = []
    for s_idx, k in enumerate(strokes):
        delays: list[float] = []
        for i in range(k - 1):
            if k <= 2:
                base_ms = 52.0
            else:
                # Normalized progress u in [0.0 .. 1.0]: fast in middle, slower at start & damped tail
                u = i / max(1, k - 2)
                if u < 0.25:
                    base_ms = 46.0 - 20.0 * (u / 0.25)
                elif u <= 0.65:
                    base_ms = 22.0
                else:
                    tail_u = (u - 0.65) / 0.35
                    base_ms = 24.0 + 68.0 * (tail_u**1.5)
            delays.append(
                lognormal_delay_s(
                    base_ms,
                    sigma=0.20,
                    min_ms=14.0,
                    max_ms=165.0,
                    rng=r,
                )
            )

        post_pause = (
            lognormal_delay_s(205.0, sigma=0.24, min_ms=140.0, max_ms=320.0, rng=r)
            if s_idx < len(strokes) - 1
            else 0.0
        )
        plan.append(
            {
                "notches": k,
                "inter_notch_delays_s": delays,
                "post_stroke_pause_s": post_pause,
            }
        )

    return plan


def sample_glide_speed_factor(
    base_speed: float = 1.9,
    rng: random.Random | None = None,
) -> float:
    """Sample per-glide human velocity multiplier around `base_speed` (±17% log-normal variance)."""
    r = rng or random
    base = max(0.35, float(base_speed))
    z = r.gauss(0.0, 1.0)
    sampled = base * math.exp(0.16 * z)
    return round(max(0.35, max(base * 0.72, min(base * 1.32, sampled))), 4)


def plan_micro_overshoot(
    start_xy: tuple[int, int],
    target_xy: tuple[int, int],
    desktop_w: int,
    desktop_h: int,
    *,
    probability: float = 0.22,
    min_distance_px: float = 520.0,
    rng: random.Random | None = None,
) -> dict[str, Any] | None:
    """Plan a physiological Two-Submovement micro-overshoot & pull-back for long ballistic glides."""
    r = rng or random
    sx, sy = int(start_xy[0]), int(start_xy[1])
    tx, ty = int(target_xy[0]), int(target_xy[1])
    dx = float(tx - sx)
    dy = float(ty - sy)
    dist = math.hypot(dx, dy)
    if dist < min_distance_px or probability <= 0.0 or r.random() >= probability:
        return None

    angle = math.atan2(dy, dx) + r.uniform(-0.20, 0.20)
    over_px = r.uniform(4.0, 10.0)
    ox = round(tx + math.cos(angle) * over_px)
    oy = round(ty + math.sin(angle) * over_px)
    ox = max(4, min(desktop_w - 4, ox))
    oy = max(4, min(desktop_h - 4, oy))
    if ox == tx and oy == ty:
        return None

    pause_s = lognormal_delay_s(34.0, sigma=0.22, min_ms=22.0, max_ms=54.0, rng=r)
    return {
        "overshoot_xy": (ox, oy),
        "overshoot_px": round(math.hypot(ox - tx, oy - ty), 2),
        "correction_pause_s": pause_s,
    }


def human_reading_wait_ms(
    requested_ms: int,
    *,
    jitter: bool = True,
    rng: random.Random | None = None,
) -> int:
    """De-periodicize fixed playbook `wait` intervals (`>= 400ms`) into natural human reading cadence."""
    base = max(10, min(30000, int(requested_ms)))
    if not jitter or base < 400:
        return base
    r = rng or random
    sampled_s = lognormal_delay_s(
        base * 1.03,
        sigma=0.16,
        min_ms=base * 0.84,
        max_ms=base * 1.36,
        rng=r,
    )
    out_ms = round(sampled_s * 1000.0)
    # ~10% chance of a natural "second-glance" reading pause to break periodic scraping FFT peaks
    if r.random() < 0.10:
        out_ms += r.randint(460, 1050)
    return max(10, min(35000, out_ms))


def sample_idle_breathing_drift(
    cx: int,
    cy: int,
    desktop_w: int,
    desktop_h: int,
    *,
    probability: float = 0.35,
    rng: random.Random | None = None,
) -> tuple[int, int] | None:
    """Sample a 1..3 px passive hand-rest micro-drift during multi-second reading waits."""
    r = rng or random
    if probability <= 0.0 or r.random() >= probability:
        return None
    dx = r.choice((-3, -2, -1, 1, 2, 3))
    dy = r.choice((-2, -1, 0, 1, 2))
    nx = max(4, min(desktop_w - 4, int(cx) + dx))
    ny = max(4, min(desktop_h - 4, int(cy) + dy))
    if nx == cx and ny == cy:
        return None
    return nx, ny


def keystroke_inter_char_delay_s(
    prev_ch: str,
    ch: str,
    rng: random.Random | None = None,
) -> float:
    """Sample realistic burst inter-keystroke timing (fast same-hand alnum runs, slower transitions)."""
    r = rng or random
    if prev_ch and (
        (prev_ch.islower() and ch.islower()) or (prev_ch.isdigit() and ch.isdigit())
    ):
        if prev_ch == ch:
            return lognormal_delay_s(58.0, sigma=0.22, min_ms=34.0, max_ms=98.0, rng=r)
        return lognormal_delay_s(44.0, sigma=0.30, min_ms=22.0, max_ms=92.0, rng=r)
    return lognormal_delay_s(88.0, sigma=0.28, min_ms=48.0, max_ms=162.0, rng=r)


@dataclass(frozen=True)
class HumanTrajectoryController:
    """Native biomechanical mouse trajectory synthesizer (Fitts's Law + Minimum-Jerk + OU tremor).

    Generates `(xy, dt)` arrays of shape `(num_points, 2)` and `(num_points,)` with:
    - Asymmetric minimum-jerk velocity profile (peak velocity before midpoint, smooth visual homing).
    - Natural forearm/wrist-pivot lateral arc + subtle 2nd-harmonic inflection (when `not straight`).
    - Correlated Ornstein-Uhlenbeck physiological micro-tremor tapered to zero at endpoints.
    - Non-uniform Fitts's-Law inter-point `dt` cadence ready for `XTEST` monotonic pacing.
    """

    num_points: int = 50
    jitter_amplitude: float = 0.3
    speed_factor: float = 2.6
    straight: bool = False

    def generate_trajectory(
        self,
        start_xy: tuple[float, float],
        end_xy: tuple[float, float],
        seed: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        n = max(4, int(self.num_points))
        sx, sy = float(start_xy[0]), float(start_xy[1])
        ex, ey = float(end_xy[0]), float(end_xy[1])
        dx = ex - sx
        dy = ey - sy
        dist = math.hypot(dx, dy)

        if dist < 1e-6:
            xy = np.tile(np.array([sx, sy], dtype=np.float64), (n, 1))
            dt = np.zeros(n, dtype=np.float64)
            return xy, dt

        rng = np.random.default_rng(seed)
        u = np.linspace(0.0, 1.0, n, dtype=np.float64)

        # Asymmetric minimum-jerk S-curve: faster ballistic launch, longer visual homing tail
        skew = 0.88 if self.straight else float(rng.uniform(0.76, 0.92))
        w = np.power(u, skew)
        s = (w**3) * (10.0 - 15.0 * w + 6.0 * (w**2))

        ux = dx / dist
        uy = dy / dist
        nx = -uy
        ny = ux

        base_x = sx + dx * s
        base_y = sy + dy * s

        if not self.straight:
            sign = -1.0 if float(rng.random()) < 0.5 else 1.0
            arc_ratio = float(rng.uniform(0.018, 0.066))
            arc_amp = sign * arc_ratio * min(dist, 950.0)
            harmonic2 = float(rng.uniform(-0.24, 0.24))
            lateral = arc_amp * (np.sin(np.pi * w) + harmonic2 * np.sin(2.0 * np.pi * w))
        else:
            lateral = np.zeros(n, dtype=np.float64)

        jit = max(0.0, float(self.jitter_amplitude))
        if jit > 0.0:
            tremor_scale = jit * min(3.2, 0.45 + 0.0026 * dist)
            envelope = np.power(np.sin(np.pi * w), 1.25)
            ou_lat = np.zeros(n, dtype=np.float64)
            ou_tan = np.zeros(n, dtype=np.float64)
            noise_lat = rng.normal(0.0, 1.0, size=n)
            noise_tan = rng.normal(0.0, 0.55, size=n)
            alpha = 0.72
            beta = math.sqrt(1.0 - alpha * alpha)
            for idx in range(1, n - 1):
                ou_lat[idx] = alpha * ou_lat[idx - 1] + beta * float(noise_lat[idx])
                ou_tan[idx] = alpha * ou_tan[idx - 1] + beta * float(noise_tan[idx])
            tremor_lat = ou_lat * tremor_scale * envelope
            tremor_tan = ou_tan * tremor_scale * envelope
        else:
            tremor_lat = np.zeros(n, dtype=np.float64)
            tremor_tan = np.zeros(n, dtype=np.float64)

        total_lat = lateral + tremor_lat
        px = base_x + nx * total_lat + ux * tremor_tan
        py = base_y + ny * total_lat + uy * tremor_tan
        px[0], py[0] = sx, sy
        px[-1], py[-1] = ex, ey
        xy = np.column_stack((px, py))

        # Fitts's-Law unscaled baseline duration (divided by `sampled_speed` during XTEST playback)
        base_unscaled_s = (
            0.085 + 0.052 * math.log2(1.0 + dist / 22.0) + 0.0185 * math.sqrt(dist)
        ) * float(np.exp(np.clip(rng.normal(0.0, 0.08), -0.22, 0.24)))

        weights = (1.0 + 0.34 * np.power(u[1:], 1.6)) * rng.lognormal(
            mean=0.0, sigma=0.10, size=n - 1
        )
        dt = np.zeros(n, dtype=np.float64)
        dt[1:] = base_unscaled_s * (weights / float(np.sum(weights)))
        return xy, dt

    def _generate_trajectory(
        self,
        start_xy: tuple[float, float],
        end_xy: tuple[float, float],
        seed: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        return self.generate_trajectory(start_xy, end_xy, seed=seed)
