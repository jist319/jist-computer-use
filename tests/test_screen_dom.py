"""Unit tests for Local ONNX Screen DOM (`RapidOCR`), `[#ID]` element actuation, and JEV DOM fusion."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import httpx2 as httpx
from PIL import Image as PILImage, ImageDraw

from human_computer_use import batch, screen_dom, smart_flow
from human_computer_use.config import Settings
from human_computer_use.jev_client import JevClient
from human_computer_use.logger import TelemetryLogger


def _make_test_settings(tmp_path: Path) -> Settings:
    (tmp_path / ".env").write_text("TYPESAFE_API_KEY=ts_test_dummy_key_dom\n", encoding="utf-8")
    return Settings(
        project_root=tmp_path,
        log_dir=tmp_path / "logs",
    )


def test_group_elements_into_rows_orders_tables_cleanly() -> None:
    raw = [
        {"text": "下载表格", "kind": "text", "confidence": 0.99, "box": {"left": 2100, "top": 202, "right": 2220, "bottom": 236}},
        {"text": "单篇发表", "kind": "text", "confidence": 0.98, "box": {"left": 380, "top": 198, "right": 490, "bottom": 234}},
        {"text": "播放量", "kind": "text", "confidence": 0.97, "box": {"left": 1100, "top": 310, "right": 1190, "bottom": 340}},
        {"text": "作品名称", "kind": "text", "confidence": 0.99, "box": {"left": 380, "top": 312, "right": 490, "bottom": 342}},
        {"text": "关闭弹窗按钮", "kind": "icon", "confidence": 0.91, "box": {"left": 2400, "top": 200, "right": 2436, "bottom": 236}},
    ]
    elements, rows_text = screen_dom.group_elements_into_rows(raw)
    assert [e.id for e in elements] == [1, 2, 3, 4, 5]
    assert [e.text for e in elements] == [
        "单篇发表",
        "下载表格",
        "关闭弹窗按钮",
        "作品名称",
        "播放量",
    ]
    lines = rows_text.splitlines()
    assert len(lines) == 2
    assert "[#1] 单篇发表" in lines[0] and "[#2] 下载表格" in lines[0] and "[ICON] 关闭弹窗按钮" in lines[0]
    assert "[#4] 作品名称" in lines[1] and "[#5] 播放量" in lines[1]


def test_extract_screen_dom_stdout_safety_and_coordinate_unscaling(capsys) -> None:
    img = PILImage.new("RGB", (2560, 1600), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((400, 300), "EXPORT CSV 12345", fill=(0, 0, 0))

    snap = screen_dom.extract_screen_dom(img, detail="standard", update_cache=True)
    captured = capsys.readouterr()
    # Critical MCP stdio invariant: RapidOCR init & inference must NEVER leak a single byte to stdout
    assert captured.out == ""
    assert snap.desktop_width == 2560
    assert snap.desktop_height == 1600
    assert screen_dom.get_cached_screen_map() is snap
    assert len(snap.elements) >= 1
    first = snap.elements[0]
    assert "EXPORT" in first.text.upper() or "12345" in first.text
    assert 350 <= first.box["left"] <= 550
    assert 260 <= first.box["top"] <= 360


def test_click_and_fill_element_via_smart_flow_and_batch_with_submit_guard(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)

    # Seed a deterministic ScreenMapSnapshot in cache
    raw_items = [
        {"text": "内容分析", "box": {"left": 100, "top": 400, "right": 240, "bottom": 450}, "confidence": 0.99},
        {"text": "填写标题", "box": {"left": 600, "top": 520, "right": 1200, "bottom": 580}, "confidence": 0.98},
        {"text": "立即发布", "box": {"left": 700, "top": 1300, "right": 900, "bottom": 1360}, "confidence": 0.99},
    ]
    els, rows_txt = screen_dom.group_elements_into_rows(raw_items)
    snap = screen_dom.ScreenMapSnapshot(
        snapshot_id="dom-test-1",
        created_mono=1.0,
        desktop_width=2560,
        desktop_height=1600,
        ocr_ms=12,
        elements=els,
        rows_text=rows_txt,
    )
    monkeypatch.setattr(screen_dom, "LAST_SCREEN_MAP", snap)

    glides: list[tuple[int, int]] = []
    typed: list[str] = []
    monkeypatch.setattr(
        smart_flow,
        "xlib_glide",
        lambda x, y, speed_factor=2.6: (
            glides.append((x, y))
            or {"from": {"x": 50, "y": 50}, "to": {"x": x, "y": y}, "duration_ms": 10}
        ),
    )
    monkeypatch.setattr(smart_flow, "xlib_button_click", lambda button="left", clicks=1: None)
    monkeypatch.setattr(
        smart_flow,
        "type_text_impl",
        lambda text, method="paste", clear_first=True, press_enter=False: (
            typed.append(text) or {"ok": True, "length": len(text)}
        ),
    )

    # 1) Click #1 via batch + Fill #2 via smart_flow
    b_res = batch.execute_batch_steps([{"action": "click_element", "id": 1}], telemetry=tlog)
    assert b_res["ok"] is True
    assert 100 <= glides[0][0] <= 240 and 400 <= glides[0][1] <= 450

    sf_res = smart_flow.execute_smart_flow(
        [{"action": "fill_element", "id": 2, "text": "高拟人自动化测试标题"}],
        telemetry=tlog,
    )
    assert sf_res["ok"] is True
    assert typed == ["高拟人自动化测试标题"]
    assert 600 <= glides[1][0] <= 1200 and 520 <= glides[1][1] <= 580

    # 2) Clicking #3 ("立即发布") must be blocked by final-submit guard when allow_final_submit=False
    guard_res = smart_flow.actuate_screen_element(3, allow_final_submit=False)
    assert guard_res["ok"] is False
    assert guard_res["halted_reason"] == "final_submit_guarded"

    # 3) offset_y shifts landing above a caption (e.g. Google Docs '+' card above '空白文档')
    off_res = smart_flow.actuate_screen_element(1, offset_y=-120)
    assert off_res["ok"] is True
    assert off_res["offset"] == {"x": 0, "y": -120}
    assert 280 <= glides[-1][1] <= 330


def test_expand_compound_horizontal_nav_tabs_and_menus_accurately(capsys) -> None:
    screen_dom.prewarm_screen_dom(background=False)
    assert capsys.readouterr().out == ""

    raw = [
        # Merged Chrome tabs on top bar (top=54 <= 110)
        {
            "text": "◆Jev模型价格咨询×|Usage",
            "kind": "text",
            "confidence": 0.96,
            "box": {"left": 560, "top": 54, "right": 840, "bottom": 78},
        },
        # Merged Hacker News pipe nav bar (glued 'YHackerNewsnew|...')
        {
            "text": "YHackerNewsnew|past|comments|ask|show|jobs|submit",
            "kind": "text",
            "confidence": 0.98,
            "box": {"left": 205, "top": 206, "right": 710, "bottom": 228},
        },
        # Merged Google Docs Chinese menu bar
        {
            "text": "文件编辑查看插入格式工具Gemini扩展程序帮助",
            "kind": "text",
            "confidence": 0.99,
            "box": {"left": 70, "top": 238, "right": 614, "bottom": 262},
        },
        # Single document title containing '|' lower on page (must NOT be split!)
        {
            "text": "2026-07-10|小暑养心：",
            "kind": "text",
            "confidence": 0.97,
            "box": {"left": 1440, "top": 1104, "right": 1644, "bottom": 1128},
        },
    ]
    elements, _rows_txt = screen_dom.group_elements_into_rows(raw)
    by_text = {e.text: e for e in elements}

    # 1) Merged Chrome tabs split cleanly
    assert "Usage" in by_text
    assert by_text["Usage"].center["x"] > 740

    # 2) Hacker News nav links split cleanly, including 'new' and 'show' near real x≈575-605
    for nav_tok in ("new", "past", "comments", "ask", "show", "jobs", "submit"):
        assert nav_tok in by_text
    assert 560 <= by_text["show"].center["x"] <= 610

    # 3) Google Docs menu items split into 9 distinct clickable items in left-to-right order
    for menu_tok in ("文件", "编辑", "查看", "插入", "格式", "工具", "Gemini", "扩展程序", "帮助"):
        assert menu_tok in by_text
    assert by_text["文件"].center["x"] < by_text["插入"].center["x"] < by_text["帮助"].center["x"]

    # 4) Single-pipe date document title lower on screen remains intact
    assert "2026-07-10|小暑养心：" in by_text


def test_mcp_stdio_initialize_handshake_succeeds_with_background_prewarm() -> None:
    """Spawn real `server.py` over stdio pipes and verify JSON-RPC `initialize` succeeds."""
    server_py = Path(__file__).resolve().parent.parent / "server.py"
    init_req = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-stdio-check", "version": "1.0.0"},
                },
            }
        )
        + "\n"
    )
    proc = subprocess.run(
        [sys.executable, str(server_py)],
        input=init_req,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"server.py exited {proc.returncode}: {proc.stderr}"
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) >= 1, f"Expected JSON-RPC initialize reply, stderr={proc.stderr}"
    resp = json.loads(lines[0])
    assert resp["id"] == 1
    assert resp["result"]["serverInfo"]["name"] == "human-computer-use"


def test_jev_dom_choice_and_hybrid_autopilot_prefers_ocr_box(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)

    els, rows_txt = screen_dom.group_elements_into_rows(
        [
            {"text": "首页概览", "box": {"left": 80, "top": 200, "right": 200, "bottom": 240}},
            {"text": "下载表格", "box": {"left": 2120, "top": 280, "right": 2260, "bottom": 324}},
        ]
    )
    fake_snap = screen_dom.ScreenMapSnapshot(
        snapshot_id="dom-hybrid",
        created_mono=1.0,
        desktop_width=2560,
        desktop_height=1600,
        ocr_ms=15,
        elements=els,
        rows_text=rows_txt,
    )

    calls = 0

    def _hybrid_handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = req.read().decode("utf-8", errors="ignore")
        if '"dom_pick"' in body and calls == 1:
            assert '"el_2"' in body
            return httpx.Response(
                200,
                json={
                    "model": "jev-1.14.0",
                    "answers": {
                        "__safety_wall": {"type": "noul", "noul": 0.01},
                        "decision": {"type": "choice", "choice": "click_next_ui", "confidence": 0.95},
                        "dom_pick": {"type": "choice", "choice": "el_2", "confidence": 0.96},
                        # Intentionally inaccurate visual box to verify OCR pixel_box wins!
                        "next_ui_box": {
                            "type": "box",
                            "box": {"left": 0.10, "top": 0.10, "right": 0.15, "bottom": 0.15},
                            "confidence": 0.55,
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
        if '"pick"' in body and '"target_to_click"' in body:
            return httpx.Response(
                200,
                json={
                    "model": "jev-1.14.0",
                    "answers": {
                        "pick": {"type": "choice", "choice": "el_2", "confidence": 0.94}
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "model": "jev-1.14.0",
                "answers": {
                    "__safety_wall": {"type": "noul", "noul": 0.01},
                    "decision": {"type": "choice", "choice": "goal_complete", "confidence": 0.99},
                    "dom_pick": {"type": "choice", "choice": "__none__", "confidence": 0.90},
                    "next_ui_box": {
                        "type": "box",
                        "box": {"left": 0.1, "top": 0.1, "right": 0.2, "bottom": 0.2},
                        "confidence": 0.1,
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
        http_client=httpx.Client(transport=httpx.MockTransport(_hybrid_handler)),
    )

    # Test text-only select_element_from_dom
    picked = jev.select_element_from_dom(els, target_description="导出或下载数据按钮")
    assert picked is not None
    assert picked["element"].id == 2
    assert picked["element"].text == "下载表格"

    # Test hybrid autonomous loop using RapidOCR's exact pixel_box (x in 2120..2260, y in 280..324)
    calls = 0
    clicked_pts: list[tuple[int, int]] = []
    monkeypatch.setattr(smart_flow, "extract_screen_dom", lambda frame=None, **kw: fake_snap)
    monkeypatch.setattr(smart_flow, "list_windows_data", lambda: {"active_window_id": 1, "windows": []})
    monkeypatch.setattr(
        smart_flow,
        "xlib_glide",
        lambda x, y, speed_factor=2.6: (
            clicked_pts.append((x, y))
            or {"from": {"x": 500, "y": 500}, "to": {"x": x, "y": y}, "duration_ms": 12}
        ),
    )
    monkeypatch.setattr(smart_flow, "xlib_button_click", lambda button="left", clicks=1: None)

    loop_res = smart_flow.execute_autonomous_goal_loop(
        "点击导出或下载表格按钮",
        max_steps=4,
        settle_ms=250,
        jev_client=jev,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )
    assert loop_res["ok"] is True
    assert loop_res["status"] == "goal_complete"
    assert "screen_map_rows" in loop_res
    assert "[#2] 下载表格" in loop_res["screen_map_rows"]
    assert len(clicked_pts) == 1
    assert 2120 <= clicked_pts[0][0] <= 2260
    assert 280 <= clicked_pts[0][1] <= 324
    assert loop_res["sub_steps"][0]["matched_element_id"] == 2


def test_submit_guard_allows_sidebar_upload_entry_and_blocks_final_submit(
    tmp_path: Path, monkeypatch
) -> None:
    _ = _make_test_settings(tmp_path)
    raw_items = [
        # Douyin / Kuaishou left-sidebar upload entry buttons (`x <= 260`)
        {"text": "发布视频", "box": {"left": 44, "top": 244, "right": 164, "bottom": 284}},
        {"text": "发布作品", "box": {"left": 46, "top": 268, "right": 166, "bottom": 304}},
        # Actual bottom form submit buttons (`x > 260, y > 260`)
        {"text": "发布", "box": {"left": 920, "top": 1440, "right": 1060, "bottom": 1492}},
        {"text": "立即投稿", "box": {"left": 960, "top": 1420, "right": 1120, "bottom": 1476}},
    ]
    els, rows_txt = screen_dom.group_elements_into_rows(raw_items)
    snap = screen_dom.ScreenMapSnapshot(
        snapshot_id="dom-guard-v26",
        created_mono=1.0,
        desktop_width=2560,
        desktop_height=1600,
        ocr_ms=8,
        elements=els,
        rows_text=rows_txt,
    )
    monkeypatch.setattr(screen_dom, "LAST_SCREEN_MAP", snap)
    monkeypatch.setattr(
        smart_flow,
        "xlib_glide",
        lambda x, y, speed_factor=2.6: {"from": {"x": 0, "y": 0}, "to": {"x": x, "y": y}, "duration_ms": 5},
    )
    monkeypatch.setattr(smart_flow, "xlib_button_click", lambda button="left", clicks=1: None)

    # Sidebar entry buttons must NOT be blocked when allow_final_submit=False
    assert smart_flow.actuate_screen_element(1, allow_final_submit=False)["ok"] is True
    assert smart_flow.actuate_screen_element(2, allow_final_submit=False)["ok"] is True

    # Form bottom submit buttons MUST be blocked when allow_final_submit=False
    blocked_pub = smart_flow.actuate_screen_element(3, allow_final_submit=False)
    assert blocked_pub["ok"] is False
    assert blocked_pub["halted_reason"] == "final_submit_guarded"

    blocked_bili = smart_flow.actuate_screen_element(4, allow_final_submit=False)
    assert blocked_bili["ok"] is False
    assert blocked_bili["halted_reason"] == "final_submit_guarded"


def test_local_wait_until_text_scroll_to_text_and_hover_element(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _make_test_settings(tmp_path)
    tlog = TelemetryLogger(settings)

    frames_data = [
        [{"text": "视频上传中 45%", "box": {"left": 800, "top": 400, "right": 1020, "bottom": 436}}],
        [
            {"text": "上传完成", "box": {"left": 800, "top": 400, "right": 940, "bottom": 436}},
            {"text": "封面预览", "box": {"left": 700, "top": 650, "right": 820, "bottom": 740}},
            {"text": "18", "box": {"left": 320, "top": 200, "right": 355, "bottom": 228}},
        ],
        [
            {"text": "18", "box": {"left": 320, "top": 200, "right": 355, "bottom": 228}},
            {"text": "18", "box": {"left": 1490, "top": 1310, "right": 1530, "bottom": 1342}},
            {"text": "07", "box": {"left": 1580, "top": 1310, "right": 1620, "bottom": 1342}},
        ],
    ]
    state = {"idx": 0, "scrolls": 0}

    def _fake_extract(frame=None, **_kw):
        i = min(state["idx"], len(frames_data) - 1)
        els, rows_txt = screen_dom.group_elements_into_rows(frames_data[i])
        snap = screen_dom.ScreenMapSnapshot(
            snapshot_id=f"dom-seq-{i}",
            created_mono=1.0,
            desktop_width=2560,
            desktop_height=1600,
            ocr_ms=9,
            elements=els,
            rows_text=rows_txt,
        )
        screen_dom.LAST_SCREEN_MAP = snap
        if state["idx"] == 0:
            state["idx"] = 1
        return snap

    def _fake_scroll(direction="down", notches=5, target_xy=None, speed_factor=2.8):
        state["scrolls"] += 1
        state["idx"] = 2
        return {"ok": True, "action": "scroll", "notches": notches}

    glided_to: list[tuple[int, int]] = []
    monkeypatch.setattr(smart_flow, "extract_screen_dom", _fake_extract)
    monkeypatch.setattr(smart_flow, "xlib_scroll", _fake_scroll)
    monkeypatch.setattr(
        smart_flow,
        "xlib_glide",
        lambda x, y, speed_factor=2.6: (
            glided_to.append((x, y))
            or {"from": {"x": 100, "y": 100}, "to": {"x": x, "y": y}, "duration_ms": 6}
        ),
    )
    monkeypatch.setattr(smart_flow, "xlib_button_click", lambda button="left", clicks=1: None)
    monkeypatch.setattr(smart_flow.time, "sleep", lambda _s: None)

    res = smart_flow.execute_smart_flow(
        [
            # 1) Local RapidOCR wait until upload finishes (takes 2 polls, 0 JEV calls!)
            {
                "action": "wait_until_text",
                "any_of": ["上传完成", "重新上传"],
                "absent": ["上传中"],
                "poll_ms": 200,
                "timeout_ms": 3000,
            },
            # 2) Hover over cover preview (#2 in frame 1)
            {"action": "hover_element", "id": 2, "hover_ms": 180},
            # 3) Scroll time wheel at (1505, 1325) until "07" appears and click it
            {
                "action": "scroll_to_text",
                "text": "07",
                "exact": True,
                "x": 1595,
                "y": 1325,
                "coordinate_space": "desktop",
                "then_click": True,
            },
            # 4) Click "18" closest to time wheel (1505, 1325) rather than far-away (337, 214)
            {
                "action": "scroll_to_text",
                "text": "18",
                "exact": True,
                "x": 1505,
                "y": 1325,
                "coordinate_space": "desktop",
                "then_click": True,
            },
        ],
        telemetry=tlog,
        frame_provider=lambda: PILImage.new("RGB", (2560, 1600)),
    )

    assert res["ok"] is True
    assert res["jev_calls"] == 0
    assert res["results"][0]["polls"] == 2
    assert state["scrolls"] == 1
    # Last click ("18" near x=1505, y=1325) must hit the wheel box [1490..1530], NOT x≈337!
    assert 1490 <= glided_to[-1][0] <= 1530
    assert 1310 <= glided_to[-1][1] <= 1342
