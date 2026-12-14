"""Desktop window operations, humanized XTEST shortcuts, GTK file chooser, and Chrome helpers."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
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


_CHANNELS_SITE_ALIASES = frozenset(
    {"channels", "weixin", "wechat", "wechat_channels", "视频号", "微信视频号"}
)
_BILIBILI_SITE_ALIASES = frozenset({"bilibili", "bili", "b站", "哔哩哔哩"})


def normalize_hashtag_tokens(tags: list[str], *, strip_spaces: bool = True) -> list[str]:
    """Normalize raw hashtag/tag inputs into clean individual tokens with zero surrounding `#` or spaces.

    Safely splits accidental compound strings like `["#AI编程 #大模型"]` or `[" #AI编程 ", " #科普 "]`
    into `["AI编程", "大模型"]` / `["AI编程", "科普"]` so pasted hashtags never carry embedded spaces.
    """
    cleaned: list[str] = []
    for raw in tags or []:
        if not raw:
            continue
        s = str(raw).strip()
        if not s:
            continue
        # If multiple `#tag` items were passed in a single string, split on `#` boundaries
        parts = [p for p in re.split(r"(?:^|\s+)#+", s) if p.strip()] if "#" in s else [s]
        for part in parts:
            tok = part.strip().strip("#").strip()
            if strip_spaces:
                tok = re.sub(r"[\s\u3000]+", "", tok)
            if tok:
                cleaned.append(tok)
    return cleaned


def resolve_site_hashtag_defaults(
    site: str | None,
    confirm_key: str | None = None,
    prefix_hash: bool | None = None,
    trailing_space: bool | None = None,
) -> tuple[Literal["Return", "space", "Tab"], bool, bool]:
    """Resolve platform-safe hashtag confirmation key, `#` prefix, and single-space separator rules.

    - WeChat Channels (`channels` / `视频号`): pressing `Return` inserts a newline in the description
      editor, so defaults to `confirm_key="space"` with `trailing_space=False` (each tag is confirmed
      by a single `space` keystroke, guaranteeing strictly ONE space between `#tag1 #tag2`).
    - Bilibili (`bilibili` / `B站`) when `prefix_hash=False`: tag input box creates a pill on `Return`
      and clears the field, so `trailing_space=False`.
    """
    site_key = (site or "").strip().lower()
    is_channels = site_key in _CHANNELS_SITE_ALIASES
    is_bili = site_key in _BILIBILI_SITE_ALIASES

    eff_prefix = True if prefix_hash is None else bool(prefix_hash)
    if confirm_key is None or confirm_key == "auto":
        eff_confirm: Literal["Return", "space", "Tab"] = "space" if is_channels else "Return"
    elif confirm_key in ("Return", "space", "Tab"):
        eff_confirm = confirm_key  # type: ignore[assignment]
    else:
        eff_confirm = "space" if is_channels else "Return"

    if trailing_space is not None:
        eff_trailing = bool(trailing_space) and (eff_confirm != "space")
    else:
        # CRITICAL: When confirm_key == "space", that single space keystroke already both confirms
        # the topic and inserts the single `' '` separator before the next `#tag` — NEVER emit a 2nd space!
        eff_trailing = (eff_confirm != "space") and eff_prefix and not (is_bili and not eff_prefix)

    return eff_confirm, eff_prefix, eff_trailing


def add_hashtags_impl(
    tags: list[str],
    confirm_key: Literal["Return", "space", "Tab", "auto"] = "Return",
    wait_ms: int = 420,
    *,
    site: str | None = None,
    prefix_hash: bool | None = None,
    trailing_space: bool | None = None,
) -> dict[str, Any]:
    """Type normalized `#hashtags` (or tag pills) with strict single-space separation.

    When `confirm_key="space"` (or `site="channels"` with `confirm_key="auto"`):
    - Pastes `#<clean_tag>` with zero leading/trailing whitespace.
    - Waits `wait_ms` (with physiological log-normal jitter) for inline topic recognition.
    - Presses `space` ONCE (never twice), preventing newlines while guaranteeing strictly
      one `' '` character between consecutive `#tag1 #tag2` tokens.
    """
    eff_confirm, eff_prefix, eff_trailing = resolve_site_hashtag_defaults(
        site=site,
        confirm_key=confirm_key,
        prefix_hash=prefix_hash,
        trailing_space=trailing_space,
    )
    clean_tokens = normalize_hashtag_tokens(tags, strip_spaces=eff_prefix)
    added: list[str] = []
    for clean in clean_tokens:
        token = f"#{clean}" if eff_prefix else clean
        paste_clipboard_text(token)
        # Log-normal human wait jitter per tag (eliminates flat constant-interval signature)
        time.sleep(hashtag_popup_wait_s(wait_ms))
        send_human_key(eff_confirm)
        time.sleep(lognormal_delay_s(96.0, sigma=0.28, min_ms=56.0, max_ms=175.0))
        if eff_confirm != "space" and eff_trailing:
            send_human_key("space")
            time.sleep(lognormal_delay_s(64.0, sigma=0.30, min_ms=35.0, max_ms=130.0))
        added.append(token)
    return {
        "ok": True,
        "action": "add_hashtags",
        "confirm_key": eff_confirm,
        "added": added,
    }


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


def detect_recent_downloads(since_epoch: float) -> list[str]:
    """Return newly created/modified files in ~/下载 or ~/Downloads since `since_epoch`."""
    found: list[tuple[float, str]] = []
    home = Path.home()
    for folder_name in ("下载", "Downloads"):
        d = home / folder_name
        if not d.is_dir():
            continue
        try:
            for item in d.iterdir():
                if not item.is_file() or item.name.endswith(".crdownload") or item.name.startswith("."):
                    continue
                mtime = item.stat().st_mtime
                if mtime >= (since_epoch - 0.5):
                    found.append((mtime, str(item)))
        except OSError:
            continue
    found.sort(key=lambda x: x[0])
    return [p for _, p in found]


def confirm_save_dialog_impl(
    wait_for_dialog_ms: int = 1800,
    since_epoch: float | None = None,
) -> dict[str, Any]:
    """Detect and confirm an OS GTK/Portal file-save dialog (`保存(S)` / `Save`) via Return.

    Also scans `~/下载` (`~/Downloads`) for any newly written export file (.csv / .xlsx).
    Safe no-op if Chrome downloaded silently without opening a modal dialog.
    """
    t_ref = since_epoch if since_epoch is not None else (time.time() - 2.0)
    dialog_wid: int | None = None
    deadline = time.monotonic() + max(0.15, min(10.0, wait_for_dialog_ms / 1000.0))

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

    if dialog_wid is not None:
        time.sleep(lognormal_delay_s(150.0, sigma=0.22, min_ms=100.0, max_ms=230.0))
        send_human_key("Return")
        time.sleep(lognormal_delay_s(520.0, sigma=0.20, min_ms=380.0, max_ms=720.0))
        # Handle potential overwrite confirmation or double-Return GTK4 quirk
        still_open = any(w["window_id"] == dialog_wid for w in list_windows_data()["windows"])
        if still_open:
            send_human_key("Return")
            time.sleep(lognormal_delay_s(300.0, sigma=0.20, min_ms=200.0, max_ms=420.0))

    downloads = detect_recent_downloads(t_ref)
    return {
        "ok": True,
        "action": "confirm_save_dialog",
        "dialog_confirmed": dialog_wid is not None,
        "dialog_window_id": dialog_wid,
        "downloaded_files": downloads,
    }


def open_chrome_tabs_impl(
    urls: list[str],
    activate: bool = True,
    wait_ms: int = 900,
    window_id: int | None = None,
    window_title: str | None = None,
) -> dict[str, Any]:
    clean_urls = [u.strip() for u in urls if u and u.strip()]
    if not clean_urls:
        return {"ok": False, "error": "No valid URLs provided"}

    # Lock onto the intended Chrome window BEFORE opening tabs so dual-Chrome setups
    # never attach tabs to one window and focus a different Chrome window.
    target_wid: int | None = window_id
    wdata = list_windows_data()
    chrome_wins = [
        w for w in wdata["windows"] if "google-chrome" in str(w.get("wm_class", "")).lower()
    ]
    if target_wid is None and window_title:
        for w in chrome_wins:
            if window_title.lower() in str(w.get("title", "")).lower():
                target_wid = w["window_id"]
                break
    if target_wid is None:
        # Prefer currently focused Chrome window, else creator-related Chrome window, else latest Chrome window
        focused_chrome = [w for w in chrome_wins if w.get("focused")]
        if focused_chrome:
            target_wid = focused_chrome[0]["window_id"]
        elif chrome_wins:
            creator_kws = ("创作", "视频号", "抖音", "小红书", "快手", "bilibili", "哔哩")
            creator_wins = [
                w
                for w in chrome_wins
                if any(k in str(w.get("title", "")).lower() for k in creator_kws)
            ]
            target_wid = (creator_wins[-1] if creator_wins else chrome_wins[-1])["window_id"]

    if target_wid is not None:
        activate_window_impl(window_id=target_wid)
        time.sleep(0.08)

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
        if target_wid is not None:
            activate_window_impl(window_id=target_wid)
        else:
            activate_window_impl(wm_class="google-chrome")
    return {
        "ok": True,
        "action": "open_chrome_tabs",
        "opened_count": len(clean_urls),
        "target_window_id": target_wid,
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
