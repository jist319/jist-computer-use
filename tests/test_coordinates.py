"""Unit tests for screenshot-to-desktop coordinate scaling and fail-safe edge clamping."""

from __future__ import annotations

from human_computer_use.x11_driver import CoordinateState, resolve_xy_pure


def test_auto_coordinate_scaling_from_downscaled_screenshot() -> None:
    state = CoordinateState(
        last_scale=0.5,
        last_image_w=1280,
        last_image_h=800,
        has_screenshot=True,
    )
    # (640, 400) inside 1280x800 maps to (1280, 800) on 2560x1600 desktop
    assert resolve_xy_pure(640, 400, 2560, 1600, state, "auto") == (1280, 800)


def test_auto_coordinate_treats_large_coords_as_native_desktop() -> None:
    state = CoordinateState(
        last_scale=0.5,
        last_image_w=1280,
        last_image_h=800,
        has_screenshot=True,
    )
    # Coordinates larger than 1280x800 are already native desktop coordinates
    assert resolve_xy_pure(2100, 1300, 2560, 1600, state, "auto") == (2100, 1300)


def test_explicit_desktop_and_screenshot_spaces() -> None:
    state = CoordinateState(
        last_scale=0.5,
        last_image_w=1280,
        last_image_h=800,
        has_screenshot=True,
    )
    assert resolve_xy_pure(500, 300, 2560, 1600, state, "desktop") == (500, 300)
    assert resolve_xy_pure(500, 300, 2560, 1600, state, "screenshot") == (1000, 600)


def test_edge_clamping_avoids_failsafe_corner() -> None:
    state = CoordinateState(last_scale=1.0, has_screenshot=False)
    # Must clamp to >= 3 so synthetic glides never self-trigger (<=1, <=1) fail-safe
    assert resolve_xy_pure(0, 0, 2560, 1600, state, "desktop") == (3, 3)
    assert resolve_xy_pure(9999, 9999, 2560, 1600, state, "desktop") == (2557, 1597)
