"""Desktop window operations, humanized XTEST shortcuts, GTK file chooser, and Chrome helpers."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from typing import Any, Literal

from .human_kinematics import hashtag_popup_wait_s, lognormal_delay_s
from .x11_driver import xlib_key_chord

DIALOG_KEYWORDS = (
    "打开",
    "选择",
    "上传",
    "文件",
    "保存",
    "open",
    "choose",
    "select",
    "upload",
    "save",
    "portal",
)


def send_human_key(key: str) -> str:
    """Send a key or shortcut using staggered XTEST finger timings, with xdotool fallback."""
    if xlib_key_chord(key):
        return "xtest_staggered"
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", key],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return "xdotool_fallback"


def paste_clipboard_text(text: str) -> None:
    """Paste UTF-8 text via xclip + humanized staggered Ctrl+V while preserving clipboard."""
    if not text:
        return

    prev_clip: bytes | None = None
    try:
        prev_clip = subprocess.check_output(
            ["xclip", "-selection", "clipboard", "-o"],
            stderr=subprocess.DEVNULL,
            timeout=1.0,
        )
    except Exception:
        prev_clip = None

    subprocess.run(
        ["xclip", "-selection", "clipboard", "-i"],
        input=text.encode("utf-8"),
        check=True,
        timeout=2.0,
    )
    time.sleep(lognormal_delay_s(34.0, sigma=0.25, min_ms=20.0, max_ms=70.0))
    send_human_key("ctrl+v")
    time.sleep(lognormal_delay_s(82.0, sigma=0.25, min_ms=52.0, max_ms=145.0))

    if prev_clip is not None:
        try:
            subprocess.run(
                ["xclip", "-selection", "clipboard", "-i"],
                input=prev_clip,
                check=False,
                timeout=1.0,
            )
        except Exception:
            pass


def list_windows_data() -> dict[str, Any]:
    wmctrl_bin = shutil.which("wmctrl") or os.path.expanduser("~/.local/bin/wmctrl")
    active_id: int | None = None
    try:
        out_active = subprocess.check_output(
            ["xdotool", "getactivewindow"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).strip()
        if out_active:
            active_id = int(out_active)
    except Exception:
        pass

    windows: list[dict[str, Any]] = []
    if wmctrl_bin and os.path.exists(wmctrl_bin):
        raw = subprocess.check_output(
            [wmctrl_bin, "-l", "-p", "-G", "-x"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
        for line in raw.splitlines():
            parts = line.split(None, 9)
            if len(parts) < 9:
                continue
            hex_id, desk, pid, wx, wy, ww, wh, wm_class = parts[:8]
            title = parts[9] if len(parts) >= 10 else ""
            wid = int(hex_id, 16)
            windows.append(
                {
                    "window_id": wid,
                    "hex_id": hex_id,
                    "workspace": int(desk),
                    "pid": int(pid),
                    "bounds": {"x": int(wx), "y": int(wy), "width": int(ww), "height": int(wh)},
                    "wm_class": wm_class,
                    "title": title,
                    "focused": (active_id == wid),
                }
            )
    return {"active_window_id": active_id, "windows": windows}


def is_file_picker_window(win: dict[str, Any]) -> bool:
    """Determine whether an X11 window entry is a GTK / Portal file-chooser dialog."""
    title_l = str(win.get("title", "")).lower()
    cls_l = str(win.get("wm_class", "")).lower()
    width = int((win.get("bounds") or {}).get("width", 0))

    if "xdg-desktop-portal" in cls_l or "filechooser" in cls_l:
        return True

    has_keyword = any(k in title_l for k in DIALOG_KEYWORDS)
    if not has_keyword:
        return False

    is_browser_cls = any(
        b in cls_l for b in ("google-chrome", "chromium", "firefox", "microsoft-edge")
    )
    if is_browser_cls and width >= 1800:
        return False

    return True


def _is_x11_transient_dialog(window_id: int | None) -> bool:
    """Fallback check via xprop for _NET_WM_WINDOW_TYPE_DIALOG / WM_TRANSIENT_FOR."""
    if not window_id or not shutil.which("xprop"):
        return False
    try:
        out = subprocess.check_output(
            ["xprop", "-id", str(window_id), "_NET_WM_WINDOW_TYPE", "WM_WINDOW_ROLE"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.0,
        ).lower()
        return "dialog" in out or "filechooser" in out
    except Exception:
        return False


def activate_window_impl(
    window_id: int | None = None,
    title: str | None = None,
    wm_class: str | None = None,
) -> dict[str, Any]:
    target_wid = window_id
    matched_win: dict[str, Any] | None = None
    for w in list_windows_data()["windows"]:
        if target_wid is not None and w["window_id"] == target_wid:
            matched_win = w
            break
        if target_wid is None:
            if wm_class and wm_class.lower() not in w["wm_class"].lower():
                continue
            if title and title.lower() not in w["title"].lower():
                continue
            if wm_class or title:
                matched_win = w
                target_wid = w["window_id"]
                break

    if target_wid is None:
        return {"ok": False, "error": "No matching window found"}

    subprocess.run(
        ["xdotool", "windowactivate", "--sync", str(target_wid)],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {"ok": True, "activated_window_id": target_wid, "window": matched_win}


def type_text_impl(
    text: str,
    method: Literal["paste", "keys"] = "paste",
    clear_first: bool = False,
    press_enter: bool = False,
) -> dict[str, Any]:
    if clear_first:
        send_human_key("ctrl+a")
        time.sleep(lognormal_delay_s(46.0, sigma=0.28, min_ms=25.0, max_ms=95.0))
        send_human_key("BackSpace")
        time.sleep(lognormal_delay_s(58.0, sigma=0.28, min_ms=32.0, max_ms=115.0))

    effective_method = "paste" if (method == "paste" or not text.isascii()) else "keys"
    if effective_method == "paste":
        paste_clipboard_text(text)
    else:
        for ch in text:
            if ch == "\n":
                send_human_key("Return")
            elif ch == " ":
                send_human_key("space")
            elif ch.isalnum():
                send_human_key(ch)
            else:
                subprocess.run(["xdotool", "type", "--delay", "0", "--", ch], check=False)
            time.sleep(lognormal_delay_s(54.0, sigma=0.36, min_ms=24.0, max_ms=155.0))

    if press_enter:
        time.sleep(lognormal_delay_s(78.0, sigma=0.30, min_ms=42.0, max_ms=150.0))
        send_human_key("Return")
    return {
        "ok": True,
        "action": "type_text",
        "method": effective_method,
        "length": len(text),
        "cleared_first": clear_first,
        "pressed_enter": press_enter,
    }


def add_hashtags_impl(
    tags: list[str],
    confirm_key: Literal["Return", "space", "Tab"] = "Return",
    wait_ms: int = 420,
) -> dict[str, Any]:
    added: list[str] = []
    for raw_tag in tags:
        clean = raw_tag.strip().lstrip("#")
        if not clean:
            continue
        paste_clipboard_text(f"#{clean}")
        # Log-normal human wait jitter per tag (eliminates flat constant-interval signature)
        time.sleep(hashtag_popup_wait_s(wait_ms))
        send_human_key(confirm_key)
        time.sleep(lognormal_delay_s(96.0, sigma=0.28, min_ms=56.0, max_ms=175.0))
        if confirm_key != "space":
            send_human_key("space")
            time.sleep(lognormal_delay_s(64.0, sigma=0.30, min_ms=35.0, max_ms=130.0))
        added.append(f"#{clean}")
    return {"ok": True, "action": "add_hashtags", "added": added}


def press_key_impl(key: str) -> dict[str, Any]:
    driver = send_human_key(key)
    return {"ok": True, "action": "press_key", "key": key, "driver": driver}


def select_file_dialog_impl(
    file_path: str,
    wait_for_dialog_ms: int = 2500,
) -> dict[str, Any]:
    """Select `file_path` in an open GTK/Portal file chooser via humanized Ctrl+L.

    Safety guard: refuses to send `Ctrl+L` if no dialog window appeared and the active
    window is not an X11 dialog, preventing accidental address-bar overwrite in Chrome.
    """
    abs_path = os.path.abspath(os.path.expanduser(file_path))
    if not os.path.exists(abs_path):
        return {"ok": False, "error": f"File does not exist: {abs_path}"}

    dialog_wid: int | None = None
    deadline = time.monotonic() + max(0.2, min(10.0, wait_for_dialog_ms / 1000.0))

    while time.monotonic() < deadline:
        wdata = list_windows_data()
        act_id = wdata["active_window_id"]
        for w in wdata["windows"]:
            if is_file_picker_window(w):
                dialog_wid = w["window_id"]
                if act_id != dialog_wid:
                    subprocess.run(
                        ["xdotool", "windowactivate", "--sync", str(dialog_wid)],
                        check=False,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                break
        if dialog_wid is None and _is_x11_transient_dialog(act_id):
            dialog_wid = act_id
        if dialog_wid is not None:
            break
        time.sleep(0.12)

    if dialog_wid is None:
        return {
            "ok": False,
            "action": "select_file_dialog",
            "error": (
                f"File chooser dialog did not appear within {wait_for_dialog_ms}ms; "
                "aborted Ctrl+L to avoid typing into the active window or browser URL bar."
            ),
            "file_path": abs_path,
        }

    time.sleep(lognormal_delay_s(155.0, sigma=0.22, min_ms=110.0, max_ms=240.0))
    send_human_key("ctrl+l")
    time.sleep(lognormal_delay_s(165.0, sigma=0.22, min_ms=115.0, max_ms=250.0))
    paste_clipboard_text(abs_path)
    time.sleep(lognormal_delay_s(150.0, sigma=0.24, min_ms=105.0, max_ms=235.0))
    send_human_key("Return")
    time.sleep(lognormal_delay_s(420.0, sigma=0.18, min_ms=320.0, max_ms=560.0))

    still_open = any(w["window_id"] == dialog_wid for w in list_windows_data()["windows"])
    if still_open:
        send_human_key("Return")
        time.sleep(lognormal_delay_s(250.0, sigma=0.20, min_ms=180.0, max_ms=350.0))

    return {
        "ok": True,
        "action": "select_file_dialog",
        "file_path": abs_path,
        "detected_dialog_window_id": dialog_wid,
    }


def open_chrome_tabs_impl(
    urls: list[str],
    activate: bool = True,
    wait_ms: int = 900,
) -> dict[str, Any]:
    clean_urls = [u.strip() for u in urls if u and u.strip()]
    if not clean_urls:
        return {"ok": False, "error": "No valid URLs provided"}

    chrome_bin = "/opt/google/chrome/chrome"
    if not os.path.exists(chrome_bin):
        chrome_bin = shutil.which("google-chrome") or "google-chrome"

    subprocess.Popen(
        [chrome_bin, *clean_urls],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    if wait_ms > 0:
        time.sleep(min(8.0, wait_ms / 1000.0))
    if activate:
        activate_window_impl(wm_class="google-chrome")
    return {
        "ok": True,
        "action": "open_chrome_tabs",
        "opened_count": len(clean_urls),
        "urls": clean_urls,
    }


def switch_chrome_tab_impl(
    tab_index: int | None = None,
    direction: Literal["next", "prev"] | None = None,
) -> dict[str, Any]:
    if tab_index is not None:
        idx = max(1, min(9, int(tab_index)))
        chord = f"ctrl+{idx}"
    elif direction == "prev":
        chord = "ctrl+shift+Tab"
    else:
        chord = "ctrl+Tab"
    driver = send_human_key(chord)
    return {"ok": True, "action": "switch_chrome_tab", "chord": chord, "driver": driver}
