"""Unit tests for TypeSafe JEV image preparation, multipart client, zoom refinement, and smart_flow."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2
from PIL import Image as PILImage

from human_computer_use import smart_flow
from human_computer_use.config import Settings
from human_computer_use.jev_client import (
    JevClient,
    SiteMemoryStore,
    map_normalized_box_to_pixels,
    prepare_pil_for_jev,
)
from human_computer_use.logger import TelemetryLogger


def _make_test_settings(tmp_path: Path) -> Settings:
    (tmp_path / ".env").write_text("TYPESAFE_API_KEY=ts_test_dummy_key_12345\n", encoding="utf-8")
    return Settings(
        project_root=tmp_path,
        log_dir=tmp_path / "logs",
        log_level="INFO",
        server_log_max_bytes=1024 * 1024,
        action_log_max_bytes=1024 * 1024,
        log_backup_count=1,
        redact_text=False,
        save_error_screenshots=False,
        max_error_screenshots=5,
        default_speed_factor=2.6,
        default_jitter=0.3,
        typesafe_base_url="https://api.typesafe.ai",
        typesafe_model="jev-1.14.0",
        jev_min_visible_prob=0.55,
        jev_min_box_confidence=0.60,
        jev_refine_below_confidence=0.78,
        jev_safety_halt_prob=0.72,
        jev_timeout_sec=5.0,
    )


def test_prepare_pil_enforces_280_to_1568_limits_and_maps_coordinates() -> None:
    # 1) Large 2560x1600 desktop downscales so longest side == 1568 (1568x980)
    big = PILImage.new("RGB", (2560, 1600), (80, 120, 160))
    prep_big = prepare_pil_for_jev(big)
    assert prep_big.sent_width == 1568
    assert prep_big.sent_height == 980
    assert prep_big.active_width == 1568

    mapped_big = map_normalized_box_to_pixels(
        {"left": 0.25, "top": 0.50, "right": 0.75, "bottom": 0.60},
        prep_big,
        origin_x=0,
        origin_y=0,
        region_w=2560,
        region_h=1600,
        desktop_w=2560,
        desktop_h=1600,
    )
    assert mapped_big["center"] == {"x": 1280, "y": 880}

    # 2) Tiny 140x100 crop pads to 280x280 and undoes padding accurately
    tiny = PILImage.new("RGB", (140, 100), (200, 100, 50))
    prep_tiny = prepare_pil_for_jev(tiny)
    assert prep_tiny.sent_width == 280
    assert prep_tiny.sent_height == 280
    assert prep_tiny.active_width == 140
    assert prep_tiny.active_height == 100

    # A box spanning the active 140x100 area occupies [0..0.5] x [0..100/280] in the 280x280 padded image
    mapped_tiny = map_normalized_box_to_pixels(
        {"left": 0.0, "top": 0.0, "right": 0.5, "bottom": 100 / 280},
        prep_tiny,
        origin_x=1000,
        origin_y=500,
        region_w=140,
        region_h=100,
        desktop_w=2560,
        desktop_h=1600,
    )
    assert mapped_tiny["center"] == {"x": 1070, "y": 550}


def test_jev_client_multipart_and_auto_zoom_refinement(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("HCU_TYPESAFE_API_KEY", raising=False)
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)
    calls: list[dict[str, Any]] = []

    def _mock_handler(request: httpx2.Request) -> httpx2.Response:
        assert request.headers.get("Authorization") == "Bearer ts_test_dummy_key_12345"
        assert request.headers.get("TypeSafe-Danger-Zone-Images") == "true"
        raw_body = request.read().decode("utf-8", errors="ignore")
        calls.append({"len": len(raw_body), "has_zoom": "zoom_box" in raw_body})

        if "zoom_box" not in raw_body:
            # Pass 1: visible_prob=0.95, moderate confidence=0.64 (< 0.78 -> triggers zoom crop!)
            return httpx2.Response(
                200,
                json={
                    "model": "jev-1.14.0",
                    "usage": {"input_tokens": 520, "output_tokens": 30},
                    "answers": {
                        "t0_vis": {"type": "noul", "noul": 0.96},
                        "t0_box": {
                            "type": "box",
                            "box": {"left": 0.40, "top": 0.30, "right": 0.60, "bottom": 0.40},
                            "confidence": 0.64,
                        },
                        "__safety_wall": {"type": "noul", "noul": 0.01},
                    },
                },
            )
        # Pass 2: high-confidence refined box inside crop
        return httpx2.Response(
            200,
            json={
                "model": "jev-1.14.0",
                "usage": {"input_tokens": 310, "output_tokens": 18},
                "answers": {
                    "zoom_box": {
                        "type": "box",
                        "box": {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55},
                        "confidence": 0.93,
                    }
                },
            },
        )

    transport = httpx2.MockTransport(_mock_handler)
    client = JevClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=transport),
    )

    frame = PILImage.new("RGB", (2560, 1600), (40, 40, 40))
    res = client.inspect_desktop_frame(
        frame,
        targets=[{"id": "upload_btn", "description": "上传视频按钮"}],
    )

    assert len(calls) == 2
    assert calls[0]["has_zoom"] is False
    assert calls[1]["has_zoom"] is True
    t_info = res["targets"]["upload_btn"]
    assert t_info["actionable"] is True
    assert t_info["refined_zoom"] is True
    assert t_info["confidence"] == 0.93


def test_smart_flow_batches_same_screen_fields_and_saves_site_memory(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)
    mem = SiteMemoryStore(settings.site_memory_path)
    api_calls = 0

    def _mock_handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal api_calls
        api_calls += 1
        return httpx2.Response(
            200,
            json={
                "model": "jev-1.14.0",
                "usage": {"input_tokens": 600, "output_tokens": 40},
                "answers": {
                    "t0_vis": {"type": "noul", "noul": 0.98},
                    "t0_box": {
                        "type": "box",
                        "box": {"left": 0.20, "top": 0.20, "right": 0.50, "bottom": 0.25},
                        "confidence": 0.91,
                    },
                    "t1_vis": {"type": "noul", "noul": 0.97},
                    "t1_box": {
                        "type": "box",
                        "box": {"left": 0.20, "top": 0.30, "right": 0.60, "bottom": 0.45},
                        "confidence": 0.89,
                    },
                    "__safety_wall": {"type": "noul", "noul": 0.02},
                },
            },
        )

    jev = JevClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=httpx2.MockTransport(_mock_handler)),
    )

    clicked_coords: list[tuple[int, int]] = []
    typed_payloads: list[str] = []
    added_tags: list[list[str]] = []

    monkeypatch.setattr(
        smart_flow,
        "xlib_glide",
        lambda x, y, speed_factor=2.6: (
            clicked_coords.append((x, y))
            or {"from": {"x": 100, "y": 100}, "to": {"x": x, "y": y}, "duration_ms": 12}
        ),
    )
    monkeypatch.setattr(smart_flow, "xlib_button_click", lambda button="left", clicks=1: None)
    monkeypatch.setattr(
        smart_flow,
        "type_text_impl",
        lambda text, method="paste", clear_first=True, press_enter=False: (
            typed_payloads.append(text) or {"ok": True, "length": len(text)}
        ),
    )
    monkeypatch.setattr(
        smart_flow,
        "add_hashtags_impl",
        lambda tags, confirm_key="Return", wait_ms=420: (
            added_tags.append(tags) or {"ok": True, "added": [f"#{t}" for t in tags]}
        ),
    )

    steps = [
        {
            "action": "locate_and_fill",
            "target": "作品标题输入框",
            "target_id": "title_input",
            "text": "Debian Linux 拟人自动化测试",
        },
        {
            "action": "locate_and_fill",
            "target": "作品正文描述输入框",
            "target_id": "desc_input",
            "text": "全程零 CDP 物理轨迹演示",
            "hashtags": ["Linux", "自动化"],
        },
    ]

    res = smart_flow.execute_smart_flow(
        steps,
        site="xiaohongshu",
        jev_client=jev,
        site_memory=mem,
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600), (255, 255, 255)),
    )

    assert res["ok"] is True
    assert res["completed_steps"] == 2
    # Both form fields were located in ONE single JEV screenshot request!
    assert api_calls == 1
    assert len(clicked_coords) == 2
    assert typed_payloads == ["Debian Linux 拟人自动化测试", "全程零 CDP 物理轨迹演示"]
    assert added_tags == [["Linux", "自动化"]]
    assert mem.lookup("xiaohongshu", "title_input", 2560, 1600) is not None


def test_smart_flow_guards_final_publish_and_captcha_walls(tmp_path: Path) -> None:
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)

    # 1) Final publish button must be blocked when allow_final_submit=False
    pub_res = smart_flow.execute_smart_flow(
        [{"action": "locate_and_click", "target": "红色立即发布按钮"}],
        allow_final_submit=False,
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )
    assert pub_res["ok"] is False
    assert pub_res["halted_reason"] == "final_submit_guarded"

    # 2) CAPTCHA / slider wall detected by JEV immediately halts with 0 clicks
    def _captcha_handler(_req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "model": "jev-1.14.0",
                "answers": {
                    "t0_vis": {"type": "noul", "noul": 0.50},
                    "t0_box": {
                        "type": "box",
                        "box": {"left": 0.1, "top": 0.1, "right": 0.2, "bottom": 0.2},
                        "confidence": 0.50,
                    },
                    "__safety_wall": {"type": "noul", "noul": 0.94},
                },
            },
        )

    jev_cap = JevClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=httpx2.MockTransport(_captcha_handler)),
    )
    cap_res = smart_flow.execute_smart_flow(
        [{"action": "locate_and_click", "target": "上传视频按钮"}],
        jev_client=jev_cap,
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )
    assert cap_res["ok"] is False
    assert cap_res["halted_reason"] == "safety_verification_required"


def test_autonomous_goal_loop_navigates_multiple_steps_without_llm_roundtrip(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)
    step_counter = 0

    def _autopilot_handler(req: httpx2.Request) -> httpx2.Response:
        nonlocal step_counter
        raw = req.read().decode("utf-8", errors="ignore")
        if '"decision"' not in raw:
            # Step 0 optional locate_and_click: element absent
            return httpx2.Response(
                200,
                json={
                    "model": "jev-1.14.0",
                    "answers": {
                        "t0_vis": {"type": "noul", "noul": 0.02},
                        "t0_box": {
                            "type": "box",
                            "box": {"left": 0.1, "top": 0.1, "right": 0.2, "bottom": 0.2},
                            "confidence": 0.1,
                        },
                        "__safety_wall": {"type": "noul", "noul": 0.01},
                    },
                },
            )
        step_counter += 1
        if step_counter == 1:
            # Sub-step 1: JEV chooses to click "内容分析" menu item
            return httpx2.Response(
                200,
                json={
                    "model": "jev-1.14.0",
                    "answers": {
                        "__safety_wall": {"type": "noul", "noul": 0.01},
                        "decision": {
                            "type": "choice",
                            "choice": "click_next_ui",
                            "confidence": 0.92,
                        },
                        "next_ui_box": {
                            "type": "box",
                            "box": {"left": 0.03, "top": 0.45, "right": 0.09, "bottom": 0.50},
                            "confidence": 0.88,
                        },
                        "popup_close_box": {
                            "type": "box",
                            "box": {"left": 0.5, "top": 0.5, "right": 0.6, "bottom": 0.6},
                            "confidence": 0.1,
                        },
                        "confirm_box": {
                            "type": "box",
                            "box": {"left": 0.5, "top": 0.5, "right": 0.6, "bottom": 0.6},
                            "confidence": 0.1,
                        },
                    },
                },
            )
        # Sub-step 2: JEV sees data table is now open and declares goal_complete
        return httpx2.Response(
            200,
            json={
                "model": "jev-1.14.0",
                "answers": {
                    "__safety_wall": {"type": "noul", "noul": 0.01},
                    "decision": {
                        "type": "choice",
                        "choice": "goal_complete",
                        "confidence": 0.98,
                    },
                    "next_ui_box": {
                        "type": "box",
                        "box": {"left": 0.1, "top": 0.1, "right": 0.2, "bottom": 0.2},
                        "confidence": 0.2,
                    },
                    "popup_close_box": {
                        "type": "box",
                        "box": {"left": 0.1, "top": 0.1, "right": 0.2, "bottom": 0.2},
                        "confidence": 0.1,
                    },
                    "confirm_box": {
                        "type": "box",
                        "box": {"left": 0.1, "top": 0.1, "right": 0.2, "bottom": 0.2},
                        "confidence": 0.1,
                    },
                },
            },
        )

    jev = JevClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=httpx2.MockTransport(_autopilot_handler)),
    )

    clicks: list[tuple[int, int]] = []
    monkeypatch.setattr(smart_flow, "list_windows_data", lambda: {"active_window_id": 1, "windows": []})
    monkeypatch.setattr(
        smart_flow,
        "xlib_glide",
        lambda x, y, speed_factor=2.6: (
            clicks.append((x, y))
            or {"from": {"x": 500, "y": 500}, "to": {"x": x, "y": y}, "duration_ms": 15}
        ),
    )
    monkeypatch.setattr(smart_flow, "xlib_button_click", lambda button="left", clicks=1: None)

    flow_res = smart_flow.execute_smart_flow(
        [
            {"action": "locate_and_click", "target": "不存在的可选按钮", "optional": True},
            {
                "action": "autonomous_goal",
                "goal": "进入内容分析数据列表页",
                "max_steps": 5,
                "settle_ms": 250,
            },
        ],
        jev_client=jev,
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )

    assert flow_res["ok"] is True
    assert flow_res["completed_steps"] == 2
    assert flow_res["results"][0].get("optional_skipped") is True
    assert flow_res["results"][1]["status"] == "goal_complete"
    assert len(clicks) == 1


def test_space_confirmed_hashtags_guarantee_strict_single_space_and_no_newlines(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify WeChat Channels (`site='channels'` / `confirm_key='space'`) produces strictly ONE space
    between adjacent `#hashtags` (and between preceding title text and `#tag1`), with ZERO newlines
    and ZERO double spaces across all input variations.
    """
    from human_computer_use import desktop_ops, screen_dom

    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)

    els, rows_txt = screen_dom.group_elements_into_rows(
        [
            {"text": "添加描述", "box": {"left": 1250, "top": 660, "right": 1850, "bottom": 760}},
        ]
    )
    snap = screen_dom.ScreenMapSnapshot(
        snapshot_id="dom-channels-tags",
        created_mono=1.0,
        desktop_width=2560,
        desktop_height=1600,
        ocr_ms=10,
        elements=els,
        rows_text=rows_txt,
    )
    monkeypatch.setattr(screen_dom, "LAST_SCREEN_MAP", snap)
    monkeypatch.setattr(
        smart_flow,
        "xlib_glide",
        lambda x, y, speed_factor=2.6: {"from": {"x": 10, "y": 10}, "to": {"x": x, "y": y}, "duration_ms": 5},
    )
    monkeypatch.setattr(smart_flow, "xlib_button_click", lambda button="left", clicks=1: None)
    # Speed up micro-sleeps in unit test
    monkeypatch.setattr(desktop_ops.time, "sleep", lambda _s: None)
    monkeypatch.setattr(smart_flow.time, "sleep", lambda _s: None)

    editor_buf: list[str] = []

    def _fake_paste(txt: str) -> None:
        editor_buf.append(txt)

    def _fake_key(key: str) -> str:
        k = key.lower()
        if k == "ctrl+a":
            return "xtest_staggered"
        if k == "backspace":
            editor_buf.clear()
            return "xtest_staggered"
        if k == "space":
            editor_buf.append(" ")
            return "xtest_staggered"
        if k == "return":
            editor_buf.append("\n")
            return "xtest_staggered"
        return "xtest_staggered"

    monkeypatch.setattr(desktop_ops, "paste_clipboard_text", _fake_paste)
    monkeypatch.setattr(desktop_ops, "send_human_key", _fake_key)
    monkeypatch.setattr(smart_flow, "send_human_key", _fake_key)

    # Case 1: fill_element on site="channels" with NO trailing space in title + messy compound tags
    res1 = smart_flow.execute_smart_flow(
        [
            {
                "action": "fill_element",
                "id": 1,
                "text": "测试全绿就敢上线",
                "hashtags": [" #AI编程 ", "#大模型", "#程序员 #人工智能", "涨知识", "AI", "科普"],
            }
        ],
        site="channels",
        telemetry=tlog,
    )
    assert res1["ok"] is True
    rendered1 = "".join(editor_buf)
    assert rendered1 == "测试全绿就敢上线 #AI编程 #大模型 #程序员 #人工智能 #涨知识 #AI #科普 "
    assert "\n" not in rendered1
    assert "  " not in rendered1

    # Case 2: fill_element on site="channels" with MULTIPLE trailing spaces in title ("   ")
    res2 = smart_flow.execute_smart_flow(
        [
            {
                "action": "fill_element",
                "id": 1,
                "text": "测试全绿就敢上线   ",
                "hashtags": ["AI编程", "大模型", "科普"],
            }
        ],
        site="channels",
        telemetry=tlog,
    )
    assert res2["ok"] is True
    rendered2 = "".join(editor_buf)
    assert rendered2 == "测试全绿就敢上线 #AI编程 #大模型 #科普 "
    assert "  " not in rendered2

    # Case 3: Separate `type_text` -> `wait` -> `add_hashtags` steps on site="channels"
    res3 = smart_flow.execute_smart_flow(
        [
            {"action": "type_text", "clear_first": True, "text": "单句标题无空格"},
            {"action": "wait", "ms": 50},
            {"action": "add_hashtags", "tags": ["#AI编程", "#涨知识", "#科普"]},
        ],
        site="channels",
        telemetry=tlog,
    )
    assert res3["ok"] is True
    rendered3 = "".join(editor_buf)
    assert rendered3 == "单句标题无空格 #AI编程 #涨知识 #科普 "
    assert "  " not in rendered3 and "\n" not in rendered3

    # Case 4: Bilibili tag pills (`site="bilibili"`, `prefix_hash=False`) -> no `#`, no trailing spaces
    editor_buf.clear()
    res4 = smart_flow.execute_smart_flow(
        [
            {
                "action": "add_hashtags",
                "prefix_hash": False,
                "tags": ["人工智能", "涨知识", "AI", "科普"],
            }
        ],
        site="bilibili",
        telemetry=tlog,
    )
    assert res4["ok"] is True
    assert "".join(editor_buf) == "人工智能\n涨知识\nAI\n科普\n"


def test_borderline_jev_confidence_rescued_when_highly_visible(
    tmp_path: Path, monkeypatch
) -> None:
    """A hover-style cover box with `visible_prob=0.89` and `confidence=0.59` (vs 0.60 threshold)
    must succeed instead of aborting the flow over a 0.01 margin.
    """
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)

    def _borderline_handler(_req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "model": "jev-1.14.0",
                "answers": {
                    "t0_vis": {"type": "noul", "noul": 0.89},
                    "t0_box": {
                        "type": "box",
                        "box": {"left": 0.40, "top": 0.55, "right": 0.48, "bottom": 0.65},
                        "confidence": 0.59,
                    },
                    "zoom_box": {
                        "type": "box",
                        "box": {"left": 0.42, "top": 0.42, "right": 0.58, "bottom": 0.58},
                        "confidence": 0.59,
                    },
                    "__safety_wall": {"type": "noul", "noul": 0.01},
                },
            },
        )

    jev = JevClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=httpx2.MockTransport(_borderline_handler)),
    )
    hovered: list[tuple[int, int]] = []
    monkeypatch.setattr(
        smart_flow,
        "xlib_glide",
        lambda x, y, speed_factor=2.6: (
            hovered.append((x, y))
            or {"from": {"x": 100, "y": 100}, "to": {"x": x, "y": y}, "duration_ms": 8}
        ),
    )
    monkeypatch.setattr(smart_flow.time, "sleep", lambda _s: None)

    res = smart_flow.execute_smart_flow(
        [
            {
                "action": "locate_and_hover",
                "target": "封面设置右侧的设置封面缩略图框",
                "hover_ms": 200,
                "refresh_map": False,
            }
        ],
        site="kuaishou",
        jev_client=jev,
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )
    assert res["ok"] is True
    assert len(hovered) == 1
