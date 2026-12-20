"""Unit tests for Gemini Decision 2 (L1 pure-text DOM, L2 15x15 visual grid, auto-heal, and smart_flow)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2
from PIL import Image as PILImage

from human_computer_use import screen_dom, smart_flow
from human_computer_use.config import Settings
from human_computer_use.decision_client import (
    GeminiDecisionClient,
    SiteMemoryStore,
    build_grid_criteria,
    map_normalized_box_to_pixels,
    prepare_pil_for_jev,
    render_numbered_grid_jpeg,
    resolve_grid_choice_to_region,
)
from human_computer_use.logger import TelemetryLogger


def _make_test_settings(tmp_path: Path) -> Settings:
    (tmp_path / ".env").write_text("GEMINI_API_KEY=AIzaSy_test_dummy_key_12345\n", encoding="utf-8")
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
        gemini_base_url="https://generativelanguage.googleapis.com",
        gemini_decision_model="gemini-decision-2",
        decision_l1_min_confidence=0.72,
        decision_min_visible_prob=0.55,
        decision_min_confidence=0.58,
        decision_grid_size=15,
        decision_refine_pass2=True,
        decision_safety_halt_prob=0.72,
        decision_timeout_sec=5.0,
        smart_step_auto_heal_retries=2,
    )


def _make_fake_snap(items: list[dict[str, Any]]) -> screen_dom.ScreenMapSnapshot:
    els, rows_txt = screen_dom.group_elements_into_rows(items)
    return screen_dom.ScreenMapSnapshot(
        snapshot_id="dom-test",
        created_mono=1.0,
        desktop_width=2560,
        desktop_height=1600,
        ocr_ms=12,
        elements=els,
        rows_text=rows_txt,
    )


def test_prepare_pil_and_15x15_grid_subcell_centroid_mapping() -> None:
    # 1) Legacy prepare_pil_for_jev + normalized box mapping remain intact
    big = PILImage.new("RGB", (2560, 1600), (80, 120, 160))
    prep_big = prepare_pil_for_jev(big)
    assert prep_big.sent_width == 1568
    assert prep_big.sent_height == 980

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

    # 2) 15x15 visual grid criteria stays strictly within Gemini Decision 2's 255-option cap
    crit = build_grid_criteria(15, include_not_visible=True)
    assert len(crit) == 226
    assert "A1" in crit and "O15" in crit and "__not_visible__" in crit

    jpeg_bytes, gw, gh = render_numbered_grid_jpeg(big, grid_size=15, target_width=1280)
    assert gw == 1280 and gh == 800
    assert len(jpeg_bytes) > 2000

    # 3) Sub-cell 3x3 probability-weighted centroid interpolation when button straddles H8 & H9
    # Row H = index 7 (center_r = 7.5 -> y = 800); Col 8 (idx 7) & Col 9 (idx 8) equal prob -> center_c = 8.0 -> x = 1365
    boundary = resolve_grid_choice_to_region(
        "H8",
        {"H8": 0.46, "H9": 0.44},
        0.46,
        grid_size=15,
        origin_x=0,
        origin_y=0,
        region_w=2560,
        region_h=1600,
        desktop_w=2560,
        desktop_h=1600,
    )
    assert boundary is not None
    # Neighborhood mass rescues split-cell confidence (0.46 + 0.44 = 0.90)
    assert boundary["confidence"] == 0.90
    assert 1358 <= boundary["center"]["x"] <= 1372
    assert 795 <= boundary["center"]["y"] <= 805


def test_l1_pure_text_zero_image_upload_and_l2_grid_escalation_for_blank_input(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("HCU_GEMINI_API_KEY", raising=False)
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)

    snap = _make_fake_snap(
        [
            {"text": "上传笔记本", "box": {"left": 400, "top": 300, "right": 560, "bottom": 344}},
            # Static external label to the LEFT of a blank input box (blank box itself is at x=620..1100)
            {"text": "标题：", "box": {"left": 500, "top": 480, "right": 580, "bottom": 520}},
        ]
    )
    monkeypatch.setattr("human_computer_use.screen_dom.extract_screen_dom", lambda frame=None, **kw: snap)

    recorded_requests: list[dict[str, Any]] = []

    def _mock_handler(request: httpx2.Request) -> httpx2.Response:
        assert request.headers.get("x-goog-api-key") == "AIzaSy_test_dummy_key_12345"
        assert request.url.path.endswith("/v1beta/decisions")
        body = json.loads(request.read().decode("utf-8"))
        has_img = isinstance(body["input"], list) and any(
            isinstance(p, dict) and p.get("type") == "image" for p in body["input"]
        )
        recorded_requests.append({"has_img": has_img, "questions": list(body["questions"].keys()), "body": body})

        # Case 1: L1 pure-text request
        if not has_img:
            instr = body["questions"]["t0_pick"]["instructions"]
            if "`上传笔记本`" in instr:
                return httpx2.Response(
                    200,
                    json={
                        "answers": {
                            "__safety_text": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                            "__ui_state": {
                                "type": "choice",
                                "choice": "ready",
                                "confidence": 0.96,
                                "probabilities": {"ready": 0.96, "loading": 0.02, "popup_obstructing": 0.02},
                            },
                            "__popup_pick": {
                                "type": "choice",
                                "choice": "__need_vision__",
                                "confidence": 0.95,
                                "probabilities": {"__need_vision__": 0.95},
                            },
                            "t0_pick": {
                                "type": "choice",
                                "choice": "el_1",
                                "confidence": 0.95,
                                "probabilities": {"el_1": 0.95, "__need_vision__": 0.05},
                            },
                        },
                        "usage": {"total_input_tokens": 1150, "total_output_tokens": 0, "total_tokens": 1150},
                    },
                )
            # Blank input box `fill`: L1 sees only external label "标题：" and escalates via __need_vision__!
            assert "editable input box" in instr
            return httpx2.Response(
                200,
                json={
                    "answers": {
                        "__safety_text": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                        "__ui_state": {
                            "type": "choice",
                            "choice": "ready",
                            "confidence": 0.95,
                            "probabilities": {"ready": 0.95},
                        },
                        "__popup_pick": {
                            "type": "choice",
                            "choice": "__need_vision__",
                            "confidence": 0.95,
                            "probabilities": {"__need_vision__": 0.95},
                        },
                        "t0_pick": {
                            "type": "choice",
                            "choice": "__need_vision__",
                            "confidence": 0.92,
                            "probabilities": {"__need_vision__": 0.92, "el_2": 0.08},
                        },
                    },
                    "usage": {"total_input_tokens": 1180, "total_output_tokens": 0, "total_tokens": 1180},
                },
            )

        # Case 2: L2 15x15 visual grid Pass-1 (coarse cell E5 -> x~768, y~480)
        if "t0_cell" in body["questions"]:
            return httpx2.Response(
                200,
                json={
                    "answers": {
                        "__safety_wall": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                        "t0_vis": {"type": "noul", "noul": 0.97, "confidence": 0.97},
                        "t0_cell": {
                            "type": "choice",
                            "choice": "E5",
                            "confidence": 0.88,
                            "probabilities": {"E5": 0.88, "__not_visible__": 0.01},
                        },
                    },
                    "usage": {"total_input_tokens": 2100, "total_output_tokens": 0, "total_tokens": 2100},
                },
            )

        # Case 3: L2 15x15 visual grid Pass-2 (fine cell H8 dead-center of crop)
        return httpx2.Response(
            200,
            json={
                "answers": {
                    "fine_cell": {
                        "type": "choice",
                        "choice": "H8",
                        "confidence": 0.94,
                        "probabilities": {"H8": 0.94},
                    }
                },
                "usage": {"total_input_tokens": 1950, "total_output_tokens": 0, "total_tokens": 1950},
            },
        )

    client = GeminiDecisionClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=httpx2.MockTransport(_mock_handler)),
    )

    frame = PILImage.new("RGB", (2560, 1600), (245, 245, 245))

    # A) Labeled menu item resolves in 1 pure-text L1 request with ZERO image upload!
    res_l1 = client.inspect_desktop_frame(
        frame,
        targets=[{"id": "t0", "description": "上传笔记本", "action_kind": "click"}],
    )
    assert len(recorded_requests) == 1
    assert recorded_requests[0]["has_img"] is False
    assert res_l1["sent_image_size"]["bytes"] == 0
    assert res_l1["l1_text_calls"] == 1 and res_l1["l2_vision_calls"] == 0
    t_l1 = res_l1["targets"]["t0"]
    assert t_l1["tier"] == "L1_text"
    assert t_l1["matched_element_id"] == 1
    assert t_l1["center"] == {"x": 480, "y": 322}

    # B) Blank input box with only external label "标题：" escalates from L1 -> L2 2-pass grid!
    recorded_requests.clear()
    res_l2 = client.inspect_desktop_frame(
        frame,
        targets=[{"id": "t0", "description": "标题输入框", "action_kind": "fill"}],
    )
    assert [r["has_img"] for r in recorded_requests] == [False, True, True]
    assert res_l2["l1_text_calls"] == 1 and res_l2["l2_vision_calls"] == 2
    t_l2 = res_l2["targets"]["t0"]
    assert t_l2["tier"] == "L2_grid_2pass"
    assert t_l2["actionable"] is True
    assert t_l2["refined_zoom"] is True
    # Click lands inside the blank input area (~768, ~480), NOT on the static label "标题：" (500..580)
    assert t_l2["center"]["x"] > 650


def test_smart_flow_batches_same_screen_fields_in_l1_zero_image_and_saves_site_memory(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)
    mem = SiteMemoryStore(settings.site_memory_path)

    snap = _make_fake_snap(
        [
            {"text": "填写标题会有更多赞哦", "box": {"left": 520, "top": 320, "right": 1120, "bottom": 366}},
            {"text": "添加正文描述", "box": {"left": 520, "top": 430, "right": 1220, "bottom": 560}},
        ]
    )
    monkeypatch.setattr("human_computer_use.screen_dom.extract_screen_dom", lambda frame=None, **kw: snap)

    api_calls = 0

    def _mock_handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal api_calls
        api_calls += 1
        body = json.loads(request.read().decode("utf-8"))
        # Verify BOTH form fields are resolved in ONE pure-text L1 request (0 image upload!)
        assert isinstance(body["input"], str)
        assert "t0_pick" in body["questions"] and "t1_pick" in body["questions"]
        return httpx2.Response(
            200,
            json={
                "answers": {
                    "__safety_text": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                    "__ui_state": {"type": "choice", "choice": "ready", "confidence": 0.97, "probabilities": {"ready": 0.97}},
                    "__popup_pick": {"type": "choice", "choice": "__need_vision__", "confidence": 0.95, "probabilities": {"__need_vision__": 0.95}},
                    "t0_pick": {"type": "choice", "choice": "el_1", "confidence": 0.94, "probabilities": {"el_1": 0.94}},
                    "t1_pick": {"type": "choice", "choice": "el_2", "confidence": 0.93, "probabilities": {"el_2": 0.93}},
                },
                "usage": {"total_input_tokens": 1320, "total_output_tokens": 0, "total_tokens": 1320},
            },
        )

    client = GeminiDecisionClient(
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
        jev_client=client,
        site_memory=mem,
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600), (255, 255, 255)),
    )

    assert res["ok"] is True
    assert res["completed_steps"] == 2
    assert api_calls == 1
    assert len(clicked_coords) == 2
    assert typed_payloads == ["Debian Linux 拟人自动化测试", "全程零 CDP 物理轨迹演示"]
    assert added_tags == [["Linux", "自动化"]]
    assert mem.lookup("xiaohongshu", "title_input", 2560, 1600) is not None


def test_smart_flow_local_auto_healing_dismisses_popup_and_waits_loading(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)
    monkeypatch.setattr(smart_flow.time, "sleep", lambda _s: None)

    popup_snap = _make_fake_snap(
        [
            {"text": "新功能上线公告", "box": {"left": 900, "top": 500, "right": 1400, "bottom": 550}},
            {"text": "我知道了", "box": {"left": 1180, "top": 780, "right": 1320, "bottom": 824}},
        ]
    )
    ready_snap = _make_fake_snap(
        [
            {"text": "导出数据", "box": {"left": 2100, "top": 260, "right": 2240, "bottom": 304}},
        ]
    )
    snaps = [popup_snap, ready_snap]
    monkeypatch.setattr(
        "human_computer_use.screen_dom.extract_screen_dom",
        lambda frame=None, **kw: snaps.pop(0) if len(snaps) > 1 else snaps[0],
    )

    attempt = 0

    def _heal_handler(req: httpx2.Request) -> httpx2.Response:
        nonlocal attempt
        attempt += 1
        if attempt == 1:
            return httpx2.Response(
                200,
                json={
                    "answers": {
                        "__safety_text": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                        "__ui_state": {
                            "type": "choice",
                            "choice": "popup_obstructing",
                            "confidence": 0.94,
                            "probabilities": {"popup_obstructing": 0.94},
                        },
                        "__popup_pick": {
                            "type": "choice",
                            "choice": "el_2",
                            "confidence": 0.96,
                            "probabilities": {"el_2": 0.96},
                        },
                        "t0_pick": {
                            "type": "choice",
                            "choice": "__not_present__",
                            "confidence": 0.91,
                            "probabilities": {"__not_present__": 0.91},
                        },
                    }
                },
            )
        return httpx2.Response(
            200,
            json={
                "answers": {
                    "__safety_text": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                    "__ui_state": {"type": "choice", "choice": "ready", "confidence": 0.98, "probabilities": {"ready": 0.98}},
                    "__popup_pick": {"type": "choice", "choice": "__need_vision__", "confidence": 0.95, "probabilities": {"__need_vision__": 0.95}},
                    "t0_pick": {"type": "choice", "choice": "el_1", "confidence": 0.96, "probabilities": {"el_1": 0.96}},
                }
            },
        )

    client = GeminiDecisionClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=httpx2.MockTransport(_heal_handler)),
    )
    clicks: list[tuple[int, int]] = []
    monkeypatch.setattr(
        smart_flow,
        "xlib_glide",
        lambda x, y, speed_factor=2.6: (
            clicks.append((x, y)) or {"from": {"x": 100, "y": 100}, "to": {"x": x, "y": y}, "duration_ms": 8}
        ),
    )
    monkeypatch.setattr(smart_flow, "xlib_button_click", lambda button="left", clicks=1: None)

    res = smart_flow.execute_smart_flow(
        [{"action": "locate_and_click", "target": "导出数据按钮"}],
        jev_client=client,
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )
    assert res["ok"] is True
    assert res["results"][0]["auto_healed"] == ["dismissed_popup:我知道了"]
    # First click dismissed "我知道了" (~1250, 802), second click hit "导出数据" (~2170, 282)
    assert len(clicks) == 2
    assert 1180 <= clicks[0][0] <= 1320
    assert 2100 <= clicks[1][0] <= 2240


def test_smart_flow_guards_final_publish_and_captcha_walls(tmp_path: Path, monkeypatch) -> None:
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

    # 2) CAPTCHA / slider wall detected in L1 text immediately halts with 0 clicks
    snap = _make_fake_snap(
        [{"text": "请拖动滑块完成拼图", "box": {"left": 900, "top": 600, "right": 1400, "bottom": 650}}]
    )
    monkeypatch.setattr("human_computer_use.screen_dom.extract_screen_dom", lambda frame=None, **kw: snap)

    def _captcha_handler(_req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "answers": {
                    "__safety_text": {"type": "noul", "noul": 0.97, "confidence": 0.97},
                    "__ui_state": {"type": "choice", "choice": "ready", "confidence": 0.90, "probabilities": {"ready": 0.90}},
                    "__popup_pick": {"type": "choice", "choice": "__need_vision__", "confidence": 0.9, "probabilities": {"__need_vision__": 0.9}},
                    "t0_pick": {"type": "choice", "choice": "__need_vision__", "confidence": 0.8, "probabilities": {"__need_vision__": 0.8}},
                },
            },
        )

    cap_client = GeminiDecisionClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=httpx2.MockTransport(_captcha_handler)),
    )
    cap_res = smart_flow.execute_smart_flow(
        [{"action": "locate_and_click", "target": "上传视频按钮"}],
        jev_client=cap_client,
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

    snap = _make_fake_snap(
        [
            {"text": "内容分析", "box": {"left": 60, "top": 420, "right": 180, "bottom": 462}},
            {"text": "作品明细列表", "box": {"left": 420, "top": 210, "right": 620, "bottom": 250}},
        ]
    )
    monkeypatch.setattr("human_computer_use.screen_dom.extract_screen_dom", lambda frame=None, **kw: snap)
    monkeypatch.setattr(smart_flow, "extract_screen_dom", lambda frame=None, **kw: snap)

    step_counter = 0

    def _autopilot_handler(req: httpx2.Request) -> httpx2.Response:
        nonlocal step_counter
        body = json.loads(req.read().decode("utf-8"))
        # Optional step 0 locate_and_click: absent in L1 pure text
        if "t0_pick" in body["questions"]:
            return httpx2.Response(
                200,
                json={
                    "answers": {
                        "__safety_text": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                        "__ui_state": {"type": "choice", "choice": "ready", "confidence": 0.95, "probabilities": {"ready": 0.95}},
                        "__popup_pick": {"type": "choice", "choice": "__need_vision__", "confidence": 0.9, "probabilities": {"__need_vision__": 0.9}},
                        "t0_pick": {"type": "choice", "choice": "__not_present__", "confidence": 0.96, "probabilities": {"__not_present__": 0.96}},
                    }
                },
            )

        step_counter += 1
        assert isinstance(body["input"], str)  # Pure-text L1 autopilot (0 image upload!)
        if step_counter == 1:
            return httpx2.Response(
                200,
                json={
                    "answers": {
                        "__safety_text": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                        "decision": {"type": "choice", "choice": "click_next_ui", "confidence": 0.94, "probabilities": {"click_next_ui": 0.94}},
                        "dom_pick": {"type": "choice", "choice": "el_2", "confidence": 0.95, "probabilities": {"el_2": 0.95}},
                    }
                },
            )
        return httpx2.Response(
            200,
            json={
                "answers": {
                    "__safety_text": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                    "decision": {"type": "choice", "choice": "goal_complete", "confidence": 0.98, "probabilities": {"goal_complete": 0.98}},
                    "dom_pick": {"type": "choice", "choice": "__need_vision__", "confidence": 0.90, "probabilities": {"__need_vision__": 0.90}},
                }
            },
        )

    client = GeminiDecisionClient(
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
        jev_client=client,
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )

    assert flow_res["ok"] is True
    assert flow_res["completed_steps"] == 2
    assert flow_res["results"][0].get("optional_skipped") is True
    assert flow_res["results"][1]["status"] == "goal_complete"
    assert len(clicks) == 1
    assert 60 <= clicks[0][0] <= 180


def test_space_confirmed_hashtags_guarantee_strict_single_space_and_no_newlines(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify WeChat Channels (`site='channels'` / `confirm_key='space'`) produces strictly ONE space
    between adjacent `#hashtags` (and between preceding title text and `#tag1`), with ZERO newlines
    and ZERO double spaces across all input variations.
    """
    from human_computer_use import desktop_ops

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
    assert "\n" not in rendered1 and "  " not in rendered1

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


def test_borderline_l2_grid_confidence_rescued_when_highly_visible(
    tmp_path: Path, monkeypatch
) -> None:
    """A hover-style unlabeled cover box resolved via L2 grid with `visible_prob=0.89` and
    `confidence=0.55` (within 0.06 rescue margin of 0.58) succeeds cleanly.
    """
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)
    empty_snap = _make_fake_snap([])
    monkeypatch.setattr("human_computer_use.screen_dom.extract_screen_dom", lambda frame=None, **kw: empty_snap)

    def _borderline_handler(req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.read().decode("utf-8"))
        if "t0_cell" in body["questions"]:
            return httpx2.Response(
                200,
                json={
                    "answers": {
                        "__safety_wall": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                        "t0_vis": {"type": "noul", "noul": 0.89, "confidence": 0.89},
                        "t0_cell": {
                            "type": "choice",
                            "choice": "I7",
                            "confidence": 0.55,
                            "probabilities": {"I7": 0.55},
                        },
                    }
                },
            )
        return httpx2.Response(
            200,
            json={
                "answers": {
                    "fine_cell": {
                        "type": "choice",
                        "choice": "H8",
                        "confidence": 0.55,
                        "probabilities": {"H8": 0.55},
                    }
                }
            },
        )

    client = GeminiDecisionClient(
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
        jev_client=client,
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )
    assert res["ok"] is True
    assert len(hovered) == 1


def test_l2_large_box_synergy_ocr_anchor_rescue_and_progress_wait(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify:
    1) Pass-2 large-box probability dilution (`0.21`) no longer clobbers high-confidence (`0.88`) Pass-1 hit.
    2) Distinctive OCR spatial anchor (`S13_FD`) injects cell hint into L2 and rescues tiny adjacent `▶` icon.
    3) `wait_until_text_local` extends timeout dynamically while upload percentage (`18% -> 62%`) advances.
    """
    from human_computer_use.decision_client import find_ocr_spatial_anchors

    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)

    snap = _make_fake_snap(
        [
            {"text": "设置封面", "box": {"left": 180, "top": 520, "right": 280, "bottom": 556}},
            {"text": "run_stage('S13_FD', batch=4)", "box": {"left": 310, "top": 1220, "right": 690, "bottom": 1252}},
        ]
    )
    anchors = find_ocr_spatial_anchors(
        "包含S13_FD的最下方代码单元格左侧的圆形黑色运行播放按钮",
        snap.elements,
        desktop_w=2560,
        desktop_h=1600,
        grid_size=15,
    )
    assert anchors and "S13_FD" in anchors[0]["text"]

    # Case A: Large cover box where Pass-1 has 0.88 confidence at G3, and zoomed Pass-2 spreads
    # probability across many interior blank cells (single cell raw_conf = 0.21)
    def _large_box_handler(req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.read().decode("utf-8"))
        if "t0_cell" in body["questions"]:
            assert "设置封面" in body["questions"]["t0_cell"]["instructions"]
            return httpx2.Response(
                200,
                json={
                    "answers": {
                        "__safety_wall": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                        "t0_vis": {"type": "noul", "noul": 0.95, "confidence": 0.95},
                        "t0_cell": {
                            "type": "choice",
                            "choice": "G3",
                            "confidence": 0.88,
                            "probabilities": {"G3": 0.88},
                        },
                    }
                },
            )
        return httpx2.Response(
            200,
            json={
                "answers": {
                    "fine_cell": {
                        "type": "choice",
                        "choice": "H8",
                        "confidence": 0.21,
                        "probabilities": {"H8": 0.21},
                    }
                }
            },
        )

    client_box = GeminiDecisionClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=httpx2.MockTransport(_large_box_handler)),
    )
    res_box = client_box.locate_targets_by_visual_grid(
        PILImage.new("RGB", (2560, 1600)),
        targets=[{"id": "cover", "description": "设置封面下方的视频封面预览缩略图框"}],
        dom_elements=snap.elements,
    )
    t_cover = res_box["targets"]["cover"]
    assert t_cover["actionable"] is True
    assert t_cover["confidence"] >= 0.82

    # Case B: Tiny adjacent `▶` icon blurry in Pass-1 (`vis_prob=0.32`, `__not_visible__`) rescued by OCR anchor Pass-2
    def _tiny_icon_handler(req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.read().decode("utf-8"))
        if "t0_cell" in body["questions"]:
            assert "S13_FD" in body["questions"]["t0_cell"]["instructions"]
            return httpx2.Response(
                200,
                json={
                    "answers": {
                        "__safety_wall": {"type": "noul", "noul": 0.01, "confidence": 0.99},
                        "t0_vis": {"type": "noul", "noul": 0.32, "confidence": 0.70},
                        "t0_cell": {
                            "type": "choice",
                            "choice": "__not_visible__",
                            "confidence": 0.55,
                            "probabilities": {"__not_visible__": 0.55},
                        },
                    }
                },
            )
        assert "fine_vis" in body["questions"]
        return httpx2.Response(
            200,
            json={
                "answers": {
                    "fine_vis": {"type": "noul", "noul": 0.94, "confidence": 0.94},
                    "fine_cell": {
                        "type": "choice",
                        "choice": "H4",
                        "confidence": 0.89,
                        "probabilities": {"H4": 0.89},
                    },
                }
            },
        )

    client_icon = GeminiDecisionClient(
        settings=settings,
        telemetry=tlog,
        http_client=httpx2.Client(transport=httpx2.MockTransport(_tiny_icon_handler)),
    )
    res_icon = client_icon.locate_targets_by_visual_grid(
        PILImage.new("RGB", (2560, 1600)),
        targets=[{"id": "play", "description": "包含S13_FD的最下方代码单元格左侧的圆形黑色运行播放按钮"}],
        dom_elements=snap.elements,
    )
    t_play = res_icon["targets"]["play"]
    assert t_play["actionable"] is True
    assert t_play["visible_prob"] >= 0.90
    assert t_play["confidence"] >= 0.85

    # Case C: Progress-aware `wait_until_text_local` extends deadline when percentage climbs
    fake_clock = {"t": 100.0}
    frames_text = ["上传中 18%", "上传中 52%", "上传中 87%", "上传完成"]
    poll_idx = {"i": 0}

    def _fake_extract(_frame=None, **_kw):
        idx = min(poll_idx["i"], len(frames_text) - 1)
        poll_idx["i"] += 1
        return _make_fake_snap(
            [{"text": frames_text[idx], "box": {"left": 100, "top": 100, "right": 300, "bottom": 140}}]
        )

    monkeypatch.setattr(smart_flow, "extract_screen_dom", _fake_extract)
    monkeypatch.setattr(smart_flow.time, "monotonic", lambda: fake_clock["t"])
    monkeypatch.setattr(
        smart_flow.time,
        "sleep",
        lambda s: fake_clock.__setitem__("t", fake_clock["t"] + max(0.22, s)),
    )

    w_res = smart_flow.wait_until_text_local(
        any_of=["上传完成"],
        timeout_ms=400,
        poll_ms=250,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )
    assert w_res["ok"] is True
    assert w_res["polls"] == 4
    assert w_res.get("progress_extensions", 0) >= 1
