"""Desktop window operations, humanized XTEST shortcuts, GTK file chooser, and Chrome helpers."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

from .backends import (
    default_host_chrome_user_data_dir,
    find_chrome_binary,
    get_native_backend,
    translate_shortcut_for_os,
)

from .concurrency import (
    _sanitize_display_key,
    clear_display_window_tracking,
    get_display_idle_seconds,
    get_lock_dir,
    get_other_claimed_windows,
    get_pinned_window,
    get_stale_ephemeral_windows,
    get_window_idle_seconds,
    is_window_ephemeral,
    pin_session_window,
    pop_session_ephemeral_windows,
    record_window_activity,
    remove_window_activity,
    try_nonblocking_display_lock,
)
from .config import SETTINGS
from .human_kinematics import hashtag_popup_wait_s, keystroke_inter_char_delay_s, lognormal_delay_s
from .logger import TELEMETRY
from .x11_driver import (
    get_active_display,
    get_display,
    is_virtual_display,
    xlib_key_chord,
    xlib_type_ascii_char,
)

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
    """Send a key or shortcut using staggered native finger timings (XTEST / Win32 / Quartz)."""
    eff_key = translate_shortcut_for_os(key)
    if xlib_key_chord(eff_key):
        return "native_staggered" if not sys.platform.startswith("linux") else "xtest_staggered"
    if sys.platform.startswith("linux"):
        subprocess.run(
            ["xdotool", "key", "--clearmodifiers", eff_key],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return "xdotool_fallback"
    raise RuntimeError(f"Unsupported key chord '{key}' on platform {sys.platform}")


def paste_clipboard_text(text: str) -> None:
    """Paste UTF-8 text via OS clipboard + humanized staggered Ctrl+V / Cmd+V while preserving clipboard."""
    if not text:
        return
    if not sys.platform.startswith("linux"):
        get_native_backend().paste_text(text)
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


_CN_NUM_MAP = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


def get_chrome_user_data_dir(display: str | None = None) -> Path:
    """Return the active Chrome `--user-data-dir` for `display` (isolated agent dir vs host dir)."""
    active_dpy = (display or get_active_display()).strip()
    if is_virtual_display(active_dpy):
        return SETTINGS.virtual_chrome_user_data_dir
    return default_host_chrome_user_data_dir()


def _profile_sort_key(dir_name: str) -> tuple[int, int, str]:
    if dir_name == "Default":
        return (0, 0, dir_name)
    m = re.match(r"^Profile\s+(\d+)$", dir_name, flags=re.IGNORECASE)
    if m:
        return (1, int(m.group(1)), dir_name)
    return (2, 0, dir_name)


def list_chrome_profiles(
    display: str | None = None,
    *,
    user_data_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Read Chrome `Local State` and return ordered profiles (`Default`=#1, `Profile 1`=#2, ...)."""
    base_dir = user_data_dir or get_chrome_user_data_dir(display)
    local_state_path = base_dir / "Local State"
    info_cache: dict[str, Any] = {}
    if local_state_path.is_file():
        try:
            raw = json.loads(local_state_path.read_text(encoding="utf-8"))
            cached = raw.get("profile", {}).get("info_cache", {})
            if isinstance(cached, dict):
                info_cache = cached
        except Exception:
            info_cache = {}

    if not info_cache and (base_dir / "Default").is_dir():
        info_cache = {"Default": {"name": "Default", "gaia_name": "", "user_name": ""}}

    out: list[dict[str, Any]] = []
    for idx, dir_key in enumerate(sorted(info_cache.keys(), key=_profile_sort_key), start=1):
        meta = info_cache.get(dir_key)
        if not isinstance(meta, dict):
            meta = {}
        out.append(
            {
                "index": idx,
                "directory": str(dir_key),
                "name": str(meta.get("name") or dir_key).strip(),
                "gaia_name": str(meta.get("gaia_name") or "").strip(),
                "user_name": str(meta.get("user_name") or "").strip(),
            }
        )
    return out


def _parse_profile_ordinal(q_low: str) -> int | None:
    if q_low.isdigit():
        val = int(q_low)
        return val if val >= 1 else None
    m_num = re.match(r"^(?:第\s*)?(\d+)\s*(?:个|号)?(?:个人资料|资料|号|账号)?$", q_low)
    if m_num:
        return int(m_num.group(1))
    m_prefix = re.match(r"^(?:个人资料|资料|账号|号)\s*(\d+)$", q_low)
    if m_prefix:
        return int(m_prefix.group(1))
    m_cn = re.match(r"^第?\s*([一二两三四五六七八九十])\s*(?:个|号)?(?:个人资料|资料|号|账号)?$", q_low)
    if m_cn:
        return _CN_NUM_MAP.get(m_cn.group(1))
    return None


def resolve_chrome_profile(
    profile_query: str | int,
    display: str | None = None,
    *,
    user_data_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Resolve a human profile name (e.g. `'A学长'`), directory (`'Profile 1'`), email, or 1-based ordinal."""
    q = str(profile_query).strip()
    if not q:
        return None
    profiles = list_chrome_profiles(display=display, user_data_dir=user_data_dir)
    if not profiles:
        if q.lower() in ("default", "1", "默认", "默认资料", "默认个人资料"):
            return {
                "index": 1,
                "directory": "Default",
                "name": "Default",
                "gaia_name": "",
                "user_name": "",
            }
        return None

    q_low = q.lower()
    q_compact = re.sub(r"\s+", "", q_low)

    # 1. Exact directory match (e.g. "Default", "Profile 1", "profile1")
    for p in profiles:
        d_low = p["directory"].lower()
        if q_low == d_low or q_compact == re.sub(r"\s+", "", d_low):
            return p

    # 2. Exact display name / gaia_name / email match (e.g. "A学长", "您的 Chrome", "creator@example.com")
    for p in profiles:
        for field in ("name", "gaia_name", "user_name"):
            val = p.get(field, "").strip().lower()
            if val and q_low == val:
                return p

    # 3. Default aliases
    if q_low in ("默认", "默认资料", "默认个人资料", "主资料"):
        for p in profiles:
            if p["directory"] == "Default":
                return p
        return profiles[0]

    # 4. 1-based ordinal index (e.g. "1", "2", "第一个", "第二个", "资料2")
    ordinal = _parse_profile_ordinal(q_low)
    if ordinal is not None:
        for p in profiles:
            if p["index"] == ordinal:
                return p
        return None

    # 5. Unambiguous substring match on name / gaia_name / email (min 2 chars)
    if len(q_low) >= 2:
        sub_matches = [
            p
            for p in profiles
            if any(
                q_low in p.get(field, "").lower()
                for field in ("name", "gaia_name", "user_name")
                if p.get(field)
            )
        ]
        if len(sub_matches) == 1:
            return sub_matches[0]

    return None


def _profile_windows_file(display: str) -> Path:
    return get_lock_dir() / f"profile_windows_{_sanitize_display_key(display)}.json"


def get_recorded_window_profiles(
    display: str | None = None,
    *,
    live_wids: set[int] | None = None,
) -> dict[int, dict[str, str]]:
    """Return `{window_id: {"directory": ..., "name": ...}}` for known Chrome profile windows."""
    active_dpy = (display or get_active_display()).strip()
    path = _profile_windows_file(active_dpy)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
    except Exception:
        return {}

    out: dict[int, dict[str, str]] = {}
    dirty = False
    for k, v in raw.items():
        try:
            wid = int(k)
        except (TypeError, ValueError):
            dirty = True
            continue
        if live_wids is not None and wid not in live_wids:
            dirty = True
            continue
        if isinstance(v, dict) and v.get("directory"):
            out[wid] = {
                "directory": str(v["directory"]),
                "name": str(v.get("name") or v["directory"]),
            }
    if dirty:
        try:
            serializable = {str(k): val for k, val in out.items()}
            path.write_text(json.dumps(serializable, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return out


def record_window_profile(
    window_id: int,
    profile_info: dict[str, Any],
    display: str | None = None,
) -> None:
    """Persist mapping from X11 `window_id` to Chrome `profile_directory`."""
    active_dpy = (display or get_active_display()).strip()
    current = get_recorded_window_profiles(active_dpy)
    current[int(window_id)] = {
        "directory": str(profile_info["directory"]),
        "name": str(profile_info.get("name") or profile_info["directory"]),
    }
    path = _profile_windows_file(active_dpy)
    try:
        serializable = {str(k): val for k, val in current.items()}
        path.write_text(json.dumps(serializable, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _infer_chrome_proc_profile_dir(pid: int | None) -> str | None:
    """Read `--profile-directory=...` from `/proc/<pid>/cmdline` on Linux as a stateless fallback."""
    if not pid or pid <= 0 or not sys.platform.startswith("linux"):
        return None
    try:
        raw = Path(f"/proc/{int(pid)}/cmdline").read_bytes()
        for arg_b in raw.split(b"\x00"):
            if arg_b.startswith(b"--profile-directory="):
                val = arg_b.split(b"=", 1)[1].decode("utf-8", errors="replace").strip()
                if val:
                    return val
    except OSError:
        pass
    return None


def _window_demands_attention(window_id: int) -> bool:
    """Check if Openbox/WM marked `window_id` with `_NET_WM_STATE_DEMANDS_ATTENTION`."""
    if not window_id or not shutil.which("xprop"):
        return False
    try:
        out = subprocess.check_output(
            ["xprop", "-id", str(window_id), "_NET_WM_STATE"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=0.8,
        )
        return "_NET_WM_STATE_DEMANDS_ATTENTION" in out
    except Exception:
        return False


def list_windows_data() -> dict[str, Any]:
    if not sys.platform.startswith("linux"):
        active_id, windows = get_native_backend().list_windows()
        active_dpy = get_active_display()
        live_wids = {int(w["window_id"]) for w in windows}
        recorded_profiles = get_recorded_window_profiles(active_dpy, live_wids=live_wids)
        for w in windows:
            p_meta = recorded_profiles.get(int(w["window_id"]))
            if p_meta:
                w["chrome_profile"] = p_meta["directory"]
                w["chrome_profile_name"] = p_meta["name"]
        return {
            "active_window_id": active_id,
            "windows": windows,
            "chrome_profiles": list_chrome_profiles(active_dpy),
        }

    if SETTINGS.auto_start_virtual_display and is_virtual_display():
        try:
            get_display()
        except Exception:
            pass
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
        try:
            raw = subprocess.check_output(
                [wmctrl_bin, "-l", "-p", "-G", "-x"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
        except Exception:
            raw = ""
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
    active_dpy = get_active_display()
    avail_profiles = list_chrome_profiles(active_dpy)
    live_wids = {int(w["window_id"]) for w in windows}
    recorded_profiles = get_recorded_window_profiles(active_dpy, live_wids=live_wids)
    chrome_windows = [
        w for w in windows if "google-chrome" in str(w.get("wm_class", "")).lower()
    ]
    for w in windows:
        p_meta = recorded_profiles.get(int(w["window_id"]))
        if p_meta is None and len(chrome_windows) == 1 and w in chrome_windows:
            inferred_dir = _infer_chrome_proc_profile_dir(w.get("pid"))
            if inferred_dir:
                matched_p = next(
                    (p for p in avail_profiles if p["directory"] == inferred_dir),
                    None,
                )
                p_meta = {
                    "directory": inferred_dir,
                    "name": matched_p["name"] if matched_p else inferred_dir,
                }
                record_window_profile(int(w["window_id"]), p_meta, display=active_dpy)
        if p_meta:
            w["chrome_profile"] = p_meta["directory"]
            w["chrome_profile_name"] = p_meta["name"]
    return {
        "active_window_id": active_id,
        "windows": windows,
        "chrome_profiles": avail_profiles,
    }


def is_file_picker_window(win: dict[str, Any]) -> bool:
    """Determine whether a window entry is an OS file-chooser dialog (GTK/Portal, Win32 #32770, macOS Panel)."""
    if str(win.get("win32_class", "")) == "#32770":
        return True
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


def _raise_and_focus_window(target_wid: int) -> None:
    """Raise and focus `target_wid` across Linux EWMH/X11, Windows Win32, and macOS Quartz."""
    if not sys.platform.startswith("linux"):
        get_native_backend().focus_window(int(target_wid))
        return
    wmctrl_bin = shutil.which("wmctrl") or os.path.expanduser("~/.local/bin/wmctrl")
    if wmctrl_bin and os.path.exists(wmctrl_bin):
        subprocess.run(
            [wmctrl_bin, "-i", "-a", hex(int(target_wid))],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    subprocess.run(
        ["xdotool", "windowraise", str(target_wid)],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        ["xdotool", "windowactivate", "--sync", str(target_wid)],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    # Trigger a 1px relative motion event so Chromium's Vulkan X11 swapchain presents immediately on raise
    subprocess.run(
        ["xdotool", "mousemove_relative", "--", "1", "0"],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        ["xdotool", "mousemove_relative", "--", "-1", "0"],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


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

    _raise_and_focus_window(int(target_wid))
    if matched_win is None or not is_file_picker_window(matched_win):
        pin_session_window(target_wid, get_active_display())
    return {"ok": True, "activated_window_id": target_wid, "window": matched_win}


def ensure_pinned_window_focused() -> int | None:
    """Re-activate and raise this MCP session's pinned window if another session used the display."""
    active_dpy = get_active_display()
    pinned_wid = get_pinned_window(active_dpy)
    if not pinned_wid:
        return None

    wdata = list_windows_data()
    act_id = wdata.get("active_window_id")
    wins_by_id = {w["window_id"]: w for w in wdata.get("windows", [])}
    if pinned_wid not in wins_by_id:
        pin_session_window(None, active_dpy)
        return None

    # Never steal focus away from an open GTK/Portal file chooser modal
    if act_id is not None and act_id != pinned_wid:
        act_win = wins_by_id.get(act_id)
        if (act_win and is_file_picker_window(act_win)) or _is_x11_transient_dialog(act_id):
            return act_id

    if act_id != pinned_wid:
        _raise_and_focus_window(int(pinned_wid))
        time.sleep(0.12)
    return pinned_wid


def should_use_burst_keystrokes(
    text: str,
    method: Literal["paste", "keys", "auto"] = "auto",
    *,
    max_auto_ascii_len: int = 28,
) -> bool:
    """Decide whether `text` should be entered via staggered XTEST keystrokes (`keys`) vs `paste`."""
    if not text or not text.isascii():
        return False
    if method == "paste":
        return False
    if method == "keys":
        return True
    # method == "auto": short single-line printable ASCII (timestamps, numbers, short queries) -> realistic typing
    if len(text) > max_auto_ascii_len or "\n" in text or "\r" in text or "\t" in text:
        return False
    return all(0x20 <= ord(ch) <= 0x7E for ch in text)


def type_text_impl(
    text: str,
    method: Literal["paste", "keys", "auto"] = "auto",
    clear_first: bool = False,
    press_enter: bool = False,
) -> dict[str, Any]:
    if clear_first:
        send_human_key("ctrl+a")
        time.sleep(lognormal_delay_s(46.0, sigma=0.28, min_ms=25.0, max_ms=95.0))
        send_human_key("BackSpace")
        time.sleep(lognormal_delay_s(58.0, sigma=0.28, min_ms=32.0, max_ms=115.0))

    effective_method = "keys" if should_use_burst_keystrokes(text, method) else "paste"
    if effective_method == "paste":
        paste_clipboard_text(text)
    else:
        prev_ch = ""
        for idx, ch in enumerate(text):
            if idx > 0:
                time.sleep(keystroke_inter_char_delay_s(prev_ch, ch))
            if ch == "\n":
                send_human_key("Return")
            elif ch == " ":
                send_human_key("space")
            elif not xlib_type_ascii_char(ch):
                if ch.isalnum():
                    send_human_key(ch)
                else:
                    subprocess.run(["xdotool", "type", "--delay", "0", "--", ch], check=False)
            prev_ch = ch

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

    if not sys.platform.startswith("linux"):
        return get_native_backend().select_file_in_open_dialog(
            abs_path, wait_for_dialog_ms=wait_for_dialog_ms
        )

    if not sys.platform.startswith("linux"):
        backend = get_native_backend()
        deadline_native = time.monotonic() + max(0.15, min(10.0, wait_for_dialog_ms / 1000.0))
        confirmed_native = False
        while time.monotonic() < deadline_native:
            if sys.platform == "win32":
                fg_id, wins = backend.list_windows()
                dlg = next((w for w in wins if backend.is_native_file_dialog(w)), None)
                if dlg is not None:
                    d_wid = int(dlg["window_id"])
                    if fg_id != d_wid:
                        backend.focus_window(d_wid)
                    time.sleep(0.12)
                    backend.key_chord("Return")
                    time.sleep(0.45)
                    confirmed_native = True
                    break
            elif sys.platform == "darwin" and backend._has_open_panel_or_sheet():
                time.sleep(0.12)
                backend.key_chord("Return")
                time.sleep(0.45)
                confirmed_native = True
                break
            time.sleep(0.12)
        return {
            "ok": True,
            "action": "confirm_save_dialog",
            "dialog_confirmed": confirmed_native,
            "dialog_window_id": 1 if confirmed_native else None,
            "downloaded_files": detect_recent_downloads(t_ref),
        }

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
        time.sleep(lognormal_delay_s(260.0, sigma=0.20, min_ms=190.0, max_ms=360.0))

    # Wait briefly for the GTK dialog window to finish unmapping so immediate OCR sees the page
    unmap_deadline = time.monotonic() + 0.65
    while time.monotonic() < unmap_deadline:
        if not any(w["window_id"] == dialog_wid for w in list_windows_data()["windows"]):
            break
        time.sleep(0.08)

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
    if not sys.platform.startswith("linux"):
        backend = get_native_backend()
        deadline_native = time.monotonic() + max(0.15, min(10.0, wait_for_dialog_ms / 1000.0))
        confirmed_native = False
        while time.monotonic() < deadline_native:
            if sys.platform == "win32":
                fg_id, wins = backend.list_windows()
                dlg = next((w for w in wins if backend.is_native_file_dialog(w)), None)
                if dlg is not None:
                    d_wid = int(dlg["window_id"])
                    if fg_id != d_wid:
                        backend.focus_window(d_wid)
                    time.sleep(0.12)
                    backend.key_chord("Return")
                    time.sleep(0.45)
                    confirmed_native = True
                    break
            elif sys.platform == "darwin" and backend._has_open_panel_or_sheet():
                time.sleep(0.12)
                backend.key_chord("Return")
                time.sleep(0.45)
                confirmed_native = True
                break
            time.sleep(0.12)
        return {
            "ok": True,
            "action": "confirm_save_dialog",
            "dialog_confirmed": confirmed_native,
            "dialog_window_id": 1 if confirmed_native else None,
            "downloaded_files": detect_recent_downloads(t_ref),
        }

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


def _is_agent_chrome_running(user_data_dir: Path) -> bool:
    if sys.platform == "win32":
        return (user_data_dir / "lockfile").exists()
    if hasattr(os, "getuid") and shutil.which("pgrep"):
        try:
            proc = subprocess.run(
                ["pgrep", "-u", str(os.getuid()), "-f", "--", f"--user-data-dir={user_data_dir}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            return proc.returncode == 0
        except Exception:
            pass
    return (user_data_dir / "SingletonLock").is_symlink() or (user_data_dir / "SingletonLock").exists()


def ensure_chrome_memory_saver_configured(user_data_dir: Path | None = None) -> bool:
    """Enable Chrome native Memory Saver (`high_efficiency_mode.state = 2`) and clean exit flags when stopped.

    Uses Chrome's standard `Local State` preference schema (identical to `chrome://settings/performance`,
    zero command-line fingerprint overhead) and only mutates JSON when Chrome is not actively running.
    """
    base_dir = user_data_dir or SETTINGS.virtual_chrome_user_data_dir
    if _is_agent_chrome_running(base_dir):
        return False
    try:
        base_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False

    updated = False
    local_state_path = base_dir / "Local State"
    try:
        ls_data: dict[str, Any] = {}
        if local_state_path.is_file():
            loaded = json.loads(local_state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                ls_data = loaded
        perf = ls_data.setdefault("performance_tuning", {})
        if not isinstance(perf, dict):
            perf = {}
            ls_data["performance_tuning"] = perf
        hem = perf.setdefault("high_efficiency_mode", {})
        if not isinstance(hem, dict):
            hem = {}
            perf["high_efficiency_mode"] = hem
        if hem.get("state") != 2:
            hem["state"] = 2
            tmp_ls = local_state_path.with_suffix(".tmp")
            tmp_ls.write_text(json.dumps(ls_data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_ls, local_state_path)
            updated = True
    except Exception:
        pass

    # Mark all profile Preferences as cleanly exited so restarted Chrome never shows a crash infobar
    for pref_path in base_dir.glob("*/Preferences"):
        if not pref_path.is_file():
            continue
        try:
            p_data = json.loads(pref_path.read_text(encoding="utf-8"))
            if not isinstance(p_data, dict):
                continue
            prof = p_data.setdefault("profile", {})
            if isinstance(prof, dict) and (
                prof.get("exit_type") != "Normal" or prof.get("exited_cleanly") is not True
            ):
                prof["exit_type"] = "Normal"
                prof["exited_cleanly"] = True
                tmp_p = pref_path.with_suffix(".tmp")
                tmp_p.write_text(json.dumps(p_data, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp_p, pref_path)
                updated = True
        except Exception:
            continue
    return updated


def has_active_crdownloads(max_age_sec: float = 600.0) -> bool:
    """Return True if Chrome has an actively updating `.crdownload` file in `~/下载` or `~/Downloads`."""
    now = time.time()
    home = Path.home()
    for folder_name in ("下载", "Downloads"):
        d = home / folder_name
        if not d.is_dir():
            continue
        try:
            for item in d.iterdir():
                if item.name.endswith(".crdownload") and item.is_file():
                    if (now - item.stat().st_mtime) <= max_age_sec:
                        return True
        except OSError:
            continue
    return False


def close_window_impl(
    window_id: int | None = None,
    *,
    display: str | None = None,
    only_ephemeral: bool = False,
    wait_ms: int = 900,
) -> dict[str, Any]:
    """Gracefully close an X11 window via EWMH `WM_DELETE_WINDOW` (`wmctrl -i -c` / `xdotool windowclose`)."""
    active_dpy = (display or get_active_display()).strip()
    target_wid = int(window_id) if window_id is not None else get_pinned_window(active_dpy)
    if not target_wid:
        return {"ok": False, "action": "close_window", "error": "No target window_id or pinned window"}

    if not is_virtual_display(active_dpy) and window_id is None:
        return {
            "ok": False,
            "action": "close_window",
            "error": "Refusing implicit window close on physical host display without explicit window_id",
        }

    if only_ephemeral and not is_window_ephemeral(target_wid, active_dpy):
        return {
            "ok": True,
            "action": "close_window",
            "window_id": target_wid,
            "closed": False,
            "skipped_reason": "not_ephemeral",
        }

    if not sys.platform.startswith("linux"):
        closed_ok = bool(get_native_backend().close_window(int(target_wid)))
        if wait_ms > 0:
            time.sleep(min(1.0, max(0.08, wait_ms / 1000.0)))
        if closed_ok:
            remove_window_activity(target_wid, active_dpy)
            if get_pinned_window(active_dpy) == target_wid:
                pin_session_window(None, active_dpy)
        return {
            "ok": True,
            "action": "close_window",
            "display": active_dpy,
            "window_id": target_wid,
            "closed": closed_ok,
        }

    cmd_env = dict(os.environ)
    cmd_env["DISPLAY"] = active_dpy
    wmctrl_bin = shutil.which("wmctrl") or os.path.expanduser("~/.local/bin/wmctrl")
    sent = False
    if wmctrl_bin and os.path.exists(wmctrl_bin):
        res_wm = subprocess.run(
            [wmctrl_bin, "-i", "-c", hex(int(target_wid))],
            env=cmd_env,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
        sent = res_wm.returncode == 0
    if not sent and shutil.which("xdotool"):
        subprocess.run(
            ["xdotool", "windowclose", str(int(target_wid))],
            env=cmd_env,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )

    closed = True
    if wait_ms > 0:
        deadline = time.monotonic() + min(4.0, max(0.1, wait_ms / 1000.0))
        while time.monotonic() < deadline:
            try:
                if wmctrl_bin and os.path.exists(wmctrl_bin):
                    raw = subprocess.check_output(
                        [wmctrl_bin, "-l"],
                        env=cmd_env,
                        text=True,
                        stderr=subprocess.DEVNULL,
                        timeout=1.5,
                    )
                    still_there = any(
                        int(line.split(None, 1)[0], 16) == target_wid
                        for line in raw.splitlines()
                        if line.strip()
                    )
                else:
                    still_there = False
            except Exception:
                still_there = False
            if not still_there:
                closed = True
                break
            closed = False
            time.sleep(0.08)

    if closed:
        remove_window_activity(target_wid, active_dpy)
        if get_pinned_window(active_dpy) == target_wid:
            pin_session_window(None, active_dpy)

    return {
        "ok": True,
        "action": "close_window",
        "display": active_dpy,
        "window_id": target_wid,
        "closed": closed,
    }


def close_chrome_tab_impl(count: int = 1) -> dict[str, Any]:
    """Close `count` tabs in the active Chrome window via `Ctrl+W`, stopping if the window closes."""
    n = max(1, min(20, int(count)))
    closed_tabs = 0
    for i in range(n):
        wdata = list_windows_data()
        act_id = wdata.get("active_window_id")
        act_win = next((w for w in wdata.get("windows", []) if w["window_id"] == act_id), None)
        if act_win is None or "chrome" not in str(act_win.get("wm_class", "")).lower():
            break
        send_human_key("ctrl+w")
        closed_tabs += 1
        if i < n - 1:
            time.sleep(lognormal_delay_s(115.0, sigma=0.22, min_ms=75.0, max_ms=180.0))
    return {"ok": True, "action": "close_tab", "closed_count": closed_tabs}


def cleanup_session_ephemeral_windows(display: str | None = None) -> list[int]:
    """Close any temporary concurrency Chrome windows spawned by this MCP process (safe `atexit` hook)."""
    closed: list[int] = []
    for dpy, wid in pop_session_ephemeral_windows(display):
        if not is_virtual_display(dpy):
            continue
        try:
            res = close_window_impl(wid, display=dpy, wait_ms=350)
            if res.get("closed"):
                closed.append(wid)
        except Exception:
            continue
    return closed


def reap_stale_ephemeral_chrome_windows(
    display: str | None = None,
    *,
    chrome_wins: list[dict[str, Any]] | None = None,
) -> list[int]:
    """Close expired temporary concurrency windows on `:99` while keeping at least 1 primary window alive."""
    active_dpy = (display or get_active_display()).strip()
    if not is_virtual_display(active_dpy):
        return []
    wins = (
        chrome_wins
        if chrome_wins is not None
        else [
            w
            for w in list_windows_data()["windows"]
            if "google-chrome" in str(w.get("wm_class", "")).lower()
        ]
    )
    if len(wins) <= 1:
        return []

    live_wids = {int(w["window_id"]) for w in wins}
    stale_ephemeral = get_stale_ephemeral_windows(active_dpy, live_wids=live_wids)
    if not stale_ephemeral:
        return []

    closed_wids: list[int] = []
    remaining = len(wins)
    for wid in stale_ephemeral:
        if remaining <= 1:
            break
        res = close_window_impl(wid, display=active_dpy, wait_ms=500)
        if res.get("closed"):
            closed_wids.append(wid)
            remaining -= 1
    return closed_wids


def hibernate_idle_virtual_chrome(
    display: str | None = None,
    *,
    idle_timeout_sec: float | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Gracefully shut down `:99` background Chrome after `idle_timeout_sec` (default 25 min) of inactivity.

    Preserves `:99` Xtigervnc/Openbox (~35 MB RAM) and flushes SQLite Cookies cleanly (`exit_type="Normal"`),
    freeing 100% of Chrome's multi-GB renderer & GPU memory until the next MCP browser call.
    """
    active_dpy = (display or SETTINGS.default_display or get_active_display()).strip()
    if not is_virtual_display(active_dpy):
        return {"ok": False, "hibernated": False, "skipped_reason": "not_virtual_display"}

    threshold = (
        SETTINGS.chrome_idle_hibernate_sec
        if idle_timeout_sec is None
        else float(idle_timeout_sec)
    )
    if not force:
        if threshold <= 0.0:
            return {"ok": True, "hibernated": False, "skipped_reason": "disabled"}
        idle_sec = get_display_idle_seconds(active_dpy)
        if idle_sec is None or idle_sec < threshold:
            return {
                "ok": True,
                "hibernated": False,
                "skipped_reason": "recently_active",
                "idle_sec": idle_sec,
            }
        if has_active_crdownloads():
            return {"ok": True, "hibernated": False, "skipped_reason": "active_download"}

    profile_dir = SETTINGS.virtual_chrome_user_data_dir
    if not _is_agent_chrome_running(profile_dir):
        return {"ok": True, "hibernated": False, "skipped_reason": "chrome_not_running"}

    with try_nonblocking_display_lock(active_dpy) as got_lock:
        if not got_lock and not force:
            return {"ok": True, "hibernated": False, "skipped_reason": "display_lock_busy"}

        if not force:
            idle_sec_recheck = get_display_idle_seconds(active_dpy)
            if idle_sec_recheck is None or idle_sec_recheck < threshold:
                return {
                    "ok": True,
                    "hibernated": False,
                    "skipped_reason": "recently_active",
                    "idle_sec": idle_sec_recheck,
                }
            if has_active_crdownloads():
                return {"ok": True, "hibernated": False, "skipped_reason": "active_download"}

        closed_windows = 0
        if not sys.platform.startswith("linux"):
            for w in list_windows_data()["windows"]:
                if "chrome" in str(w.get("wm_class", "")).lower():
                    if get_native_backend().close_window(int(w["window_id"])):
                        closed_windows += 1
        else:
            cmd_env = dict(os.environ)
            cmd_env["DISPLAY"] = active_dpy
            wmctrl_bin = shutil.which("wmctrl") or os.path.expanduser("~/.local/bin/wmctrl")
            if wmctrl_bin and os.path.exists(wmctrl_bin):
                try:
                    raw = subprocess.check_output(
                        [wmctrl_bin, "-l", "-x"],
                        env=cmd_env,
                        text=True,
                        stderr=subprocess.DEVNULL,
                        timeout=2.0,
                    )
                    for line in raw.splitlines():
                        parts = line.split(None, 4)
                        if len(parts) >= 3 and "google-chrome" in parts[2].lower():
                            subprocess.run(
                                [wmctrl_bin, "-i", "-c", parts[0]],
                                env=cmd_env,
                                check=False,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                timeout=2.0,
                            )
                            closed_windows += 1
                except Exception:
                    pass

        wait_deadline = time.monotonic() + 3.0
        while time.monotonic() < wait_deadline:
            if not _is_agent_chrome_running(profile_dir):
                break
            time.sleep(0.12)

        if _is_agent_chrome_running(profile_dir) and hasattr(os, "getuid"):
            subprocess.run(
                ["pkill", "-TERM", "-u", str(os.getuid()), "-f", "--", f"--user-data-dir={profile_dir}"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            term_deadline = time.monotonic() + 2.5
            while time.monotonic() < term_deadline:
                if not _is_agent_chrome_running(profile_dir):
                    break
                time.sleep(0.1)

        ensure_chrome_memory_saver_configured(profile_dir)
        clear_display_window_tracking(active_dpy)
        TELEMETRY.info(
            "Hibernated idle virtual Chrome on DISPLAY=%s (closed_windows=%d, threshold=%.0fs)",
            active_dpy,
            closed_windows,
            threshold,
        )
        return {
            "ok": True,
            "hibernated": True,
            "display": active_dpy,
            "closed_windows": closed_windows,
        }


def build_chrome_launch_command(
    chrome_bin: str,
    urls: list[str],
    *,
    display: str | None = None,
    new_window: bool = False,
    profile_directory: str | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Build display-aware Chrome command & environment across Linux, Windows, and macOS."""
    active_dpy = (display or get_active_display()).strip()
    env = dict(os.environ)
    profile_args = [f"--profile-directory={profile_directory}"] if profile_directory else []
    win_args = ["--new-window"] if new_window else []

    if not sys.platform.startswith("linux"):
        extra_args: list[str] = []
        if is_virtual_display(active_dpy) or os.environ.get("JCU_ISOLATE_CHROME_PROFILE", "").lower() in ("1", "true"):
            profile_dir = SETTINGS.virtual_chrome_user_data_dir
            try:
                profile_dir.mkdir(parents=True, exist_ok=True)
                first_run = profile_dir / "First Run"
                if not first_run.exists():
                    first_run.write_text("", encoding="utf-8")
            except OSError:
                pass
            extra_args.extend(
                [
                    f"--user-data-dir={profile_dir}",
                    "--no-first-run",
                    "--no-default-browser-check",
                ]
            )
        return [chrome_bin, *extra_args, *profile_args, *win_args, *urls], env

    env["DISPLAY"] = active_dpy

    if is_virtual_display(active_dpy):
        env.pop("WAYLAND_DISPLAY", None)
        env["XDG_SESSION_TYPE"] = "x11"
        env["GTK_USE_PORTAL"] = "0"
        nvidia_vk_icd = "/usr/share/vulkan/icd.d/nvidia_icd.json"
        if not env.get("VK_ICD_FILENAMES") and os.path.isfile(nvidia_vk_icd):
            env["VK_ICD_FILENAMES"] = nvidia_vk_icd
        profile_dir = SETTINGS.virtual_chrome_user_data_dir
        try:
            profile_dir.mkdir(parents=True, exist_ok=True)
            first_run_marker = profile_dir / "First Run"
            if not first_run_marker.exists():
                first_run_marker.write_text("", encoding="utf-8")
        except OSError:
            pass

        dpy_num = active_dpy.lstrip(":").split(".", 1)[0] or "99"
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
        uid_num = os.getuid() if hasattr(os, "getuid") else 0
        proxy_base = (
            Path(xdg_runtime) / "jcu"
            if (xdg_runtime and os.path.isdir(xdg_runtime))
            else Path(f"/tmp/jcu_uid{uid_num}")
        )
        proxy_sock = proxy_base / f"dbus_proxy_{dpy_num}.sock"
        if not proxy_sock.exists() and shutil.which("xdg-dbus-proxy"):
            from .x11_driver import ensure_virtual_display_running

            ensure_virtual_display_running(active_dpy)

        gpu_args = shlex.split(SETTINGS.virtual_chrome_gpu_flags) if SETTINGS.virtual_chrome_gpu_flags else []
        use_keyring_proxy = proxy_sock.exists()

        password_args = [] if use_keyring_proxy else ["--password-store=basic"]
        chrome_cmd = [
            chrome_bin,
            f"--user-data-dir={profile_dir}",
            *profile_args,
            *password_args,
            "--no-first-run",
            "--no-default-browser-check",
            "--start-maximized",
            *gpu_args,
            *win_args,
            *urls,
        ]

        if use_keyring_proxy:
            # Filtered DBus proxy: unlocks gnome-keyring (v11 Cookies) while blocking xdg-desktop-portal!
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={proxy_sock}"
            env["XDG_CURRENT_DESKTOP"] = "GNOME"
            return chrome_cmd, env

        env["XDG_CURRENT_DESKTOP"] = "Openbox"
        dbus_bin = shutil.which("dbus-run-session")
        has_running_agent_chrome = False
        if hasattr(os, "getuid"):
            try:
                proc = subprocess.run(
                    ["pgrep", "-u", str(os.getuid()), "-f", "--", f"--user-data-dir={profile_dir}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
                has_running_agent_chrome = proc.returncode == 0
            except Exception:
                pass

        if dbus_bin and not has_running_agent_chrome:
            env.pop("DBUS_SESSION_BUS_ADDRESS", None)
            cmd = [dbus_bin, "--", *chrome_cmd]
        else:
            cmd = chrome_cmd
        return cmd, env

    return [chrome_bin, *profile_args, *win_args, *urls], env


def _pick_preferred_chrome_window(chrome_wins: list[dict[str, Any]]) -> int | None:
    if not chrome_wins:
        return None
    focused_chrome = [w for w in chrome_wins if w.get("focused")]
    if focused_chrome:
        return int(focused_chrome[0]["window_id"])
    creator_kws = ("创作", "视频号", "抖音", "小红书", "快手", "bilibili", "哔哩")
    creator_wins = [
        w
        for w in chrome_wins
        if any(k in str(w.get("title", "")).lower() for k in creator_kws)
    ]
    return int((creator_wins[-1] if creator_wins else chrome_wins[-1])["window_id"])


def open_chrome_tabs_impl(
    urls: list[str],
    activate: bool = True,
    wait_ms: int = 900,
    window_id: int | None = None,
    window_title: str | None = None,
    new_window: bool | None = None,
    profile: str | None = None,
    replace_tabs: bool | None = None,
) -> dict[str, Any]:
    active_dpy = get_active_display()
    is_virt = is_virtual_display(active_dpy)
    resolved_profile: dict[str, Any] | None = None
    profile_dir_name: str | None = None

    if profile is not None and str(profile).strip():
        resolved_profile = resolve_chrome_profile(str(profile).strip(), display=active_dpy)
        if resolved_profile is None:
            avail = list_chrome_profiles(active_dpy)
            avail_desc = ", ".join(
                f"[{p['index']}] {p['directory']} ('{p['name']}')" for p in avail
            ) or "none"
            return {
                "ok": False,
                "error": (
                    f"Chrome profile '{profile}' not found on {active_dpy}. "
                    f"Refusing to open in another profile to prevent cross-account mistakes. "
                    f"Available profiles: {avail_desc}"
                ),
                "available_profiles": avail,
            }
        profile_dir_name = resolved_profile["directory"]

    clean_urls = [u.strip() for u in urls if u and u.strip()]
    if not clean_urls:
        if resolved_profile is not None:
            clean_urls = ["chrome://newtab"]
        else:
            return {"ok": False, "error": "No valid URLs provided"}

    wdata = list_windows_data()
    chrome_wins = [
        w for w in wdata["windows"] if "google-chrome" in str(w.get("wm_class", "")).lower()
    ]
    reaped_ephemeral_wids: list[int] = []
    if is_virt and len(chrome_wins) > 1:
        reaped_ephemeral_wids = reap_stale_ephemeral_chrome_windows(
            active_dpy, chrome_wins=chrome_wins
        )
        if reaped_ephemeral_wids:
            wdata = list_windows_data()
            chrome_wins = [
                w
                for w in wdata["windows"]
                if "google-chrome" in str(w.get("wm_class", "")).lower()
            ]

    before_chrome_wids = {int(w["window_id"]) for w in chrome_wins}
    before_titles = {int(w["window_id"]): str(w.get("title", "")) for w in chrome_wins}
    before_active = wdata["active_window_id"]
    had_existing_chrome = bool(chrome_wins)

    if is_virt and not had_existing_chrome:
        ensure_chrome_memory_saver_configured(SETTINGS.virtual_chrome_user_data_dir)

    other_claims = get_other_claimed_windows(active_dpy)
    recorded = get_recorded_window_profiles(active_dpy, live_wids=before_chrome_wids)

    target_wid: int | None = window_id
    requested_new_window = bool(new_window) if new_window is not None else False
    effective_new_window = requested_new_window
    suppressed_new_window = False
    spawned_for_concurrency = False
    closed_duplicate_wids: list[int] = []

    if resolved_profile is not None and target_wid is None:
        all_profile_wids = [
            wid for wid, meta in recorded.items() if meta.get("directory") == profile_dir_name
        ]
        # Stateless recovery if `profile_windows` cache was cleared or Chrome was already running:
        if not all_profile_wids and chrome_wins:
            unrecorded_wids = [
                int(w["window_id"]) for w in chrome_wins if int(w["window_id"]) not in recorded
            ]
            pinned_pre = get_pinned_window(active_dpy)
            if pinned_pre in unrecorded_wids and pinned_pre not in other_claims:
                all_profile_wids = [pinned_pre]
            elif len(chrome_wins) == 1 and unrecorded_wids:
                inferred_dir = _infer_chrome_proc_profile_dir(chrome_wins[0].get("pid"))
                avail_p = wdata.get("chrome_profiles") or list_chrome_profiles(active_dpy)
                if inferred_dir in (profile_dir_name, None) or len(avail_p) <= 1:
                    all_profile_wids = [unrecorded_wids[0]]
        matching_wids = [wid for wid in all_profile_wids if wid not in other_claims]
        if matching_wids:
            pinned_wid = get_pinned_window(active_dpy)
            target_wid = pinned_wid if pinned_wid in matching_wids else matching_wids[-1]
            if effective_new_window and SETTINGS.single_window_per_profile:
                effective_new_window = False
                suppressed_new_window = True
            # Automatically close extra unclaimed duplicate windows of this exact same profile on :99
            if is_virt and SETTINGS.single_window_per_profile and len(matching_wids) > 1:
                for dup_wid in matching_wids:
                    if dup_wid != target_wid:
                        cres = close_window_impl(dup_wid, display=active_dpy, wait_ms=450)
                        if cres.get("closed"):
                            closed_duplicate_wids.append(dup_wid)
                            before_chrome_wids.discard(dup_wid)
        elif all_profile_wids and not effective_new_window:
            # All open windows of this profile are actively claimed by OTHER live sessions -> isolate in temporary window
            effective_new_window = True
            spawned_for_concurrency = True

    if effective_new_window and resolved_profile is None and target_wid is None:
        if SETTINGS.single_window_per_profile and chrome_wins:
            unclaimed = [w for w in chrome_wins if int(w["window_id"]) not in other_claims]
            if unclaimed:
                pinned_wid = get_pinned_window(active_dpy)
                unclaimed_ids = {int(w["window_id"]) for w in unclaimed}
                target_wid = (
                    pinned_wid
                    if pinned_wid in unclaimed_ids
                    else _pick_preferred_chrome_window(unclaimed)
                )
                effective_new_window = False
                suppressed_new_window = True
            else:
                spawned_for_concurrency = True

    if effective_new_window:
        target_wid = None
    elif resolved_profile is None:
        if target_wid is None and window_title:
            for w in chrome_wins:
                if window_title.lower() in str(w.get("title", "")).lower():
                    target_wid = int(w["window_id"])
                    break

        if target_wid is None and chrome_wins:
            pinned_wid = get_pinned_window(active_dpy)
            if pinned_wid in before_chrome_wids and pinned_wid not in other_claims:
                target_wid = pinned_wid
            else:
                unclaimed = [w for w in chrome_wins if int(w["window_id"]) not in other_claims]
                if unclaimed:
                    target_wid = _pick_preferred_chrome_window(unclaimed)
                elif new_window is None:
                    # All existing Chrome windows belong to OTHER live conversation PIDs -> auto-spawn temporary window!
                    effective_new_window = True
                    spawned_for_concurrency = True
                    target_wid = None
                else:
                    target_wid = _pick_preferred_chrome_window(chrome_wins)

    # Atomic Window Rotation on isolated virtual desktop (`:99`):
    # By default (`replace_tabs is None` or `replace_tabs is True`), every `open_chrome_tabs` call on `:99`
    # opens a clean window of the same profile with ONLY `clean_urls` and closes the old tab-bloated window!
    # Pass `replace_tabs=False` explicitly only when appending tabs to the currently open window.
    rotate_old_wid: int | None = None
    if (
        is_virt
        and target_wid is not None
        and not effective_new_window
        and target_wid not in other_claims
    ):
        want_rotate = replace_tabs is not False
        if want_rotate:
            rec_meta = recorded.get(target_wid)
            rot_dir = profile_dir_name or (rec_meta.get("directory") if rec_meta else None)
            if rot_dir is None:
                win_obj = next((w for w in chrome_wins if int(w["window_id"]) == target_wid), None)
                rot_dir = _infer_chrome_proc_profile_dir(win_obj.get("pid") if win_obj else None)
            avail_profiles = wdata.get("chrome_profiles") or list_chrome_profiles(active_dpy)
            if rot_dir or len(avail_profiles) <= 1:
                if profile_dir_name is None and rot_dir:
                    profile_dir_name = rot_dir
                    resolved_profile = resolve_chrome_profile(rot_dir, display=active_dpy)
                rotate_old_wid = target_wid
                effective_new_window = True
                target_wid = None

    before_demands: dict[int, bool] = {}
    if resolved_profile is not None and target_wid is None and not effective_new_window:
        before_demands = {wid: _window_demands_attention(wid) for wid in before_chrome_wids}

    if target_wid is not None and not effective_new_window:
        activate_window_impl(window_id=target_wid)
        time.sleep(0.08)

    chrome_bin = find_chrome_binary()

    cmd, launch_env = build_chrome_launch_command(
        chrome_bin,
        clean_urls,
        display=active_dpy,
        new_window=effective_new_window,
        profile_directory=profile_dir_name,
    )
    popen_kwargs: dict[str, Any] = {
        "env": launch_env,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    else:
        popen_kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **popen_kwargs)

    if not had_existing_chrome or effective_new_window or (
        resolved_profile is not None and target_wid is None
    ):
        deadline = time.monotonic() + max(3.0, min(8.0, wait_ms / 1000.0))
        while time.monotonic() < deadline:
            time.sleep(0.18)
            post_data = list_windows_data()
            post_active = post_data["active_window_id"]
            post_wins = [
                w
                for w in post_data["windows"]
                if "google-chrome" in str(w.get("wm_class", "")).lower()
            ]
            fresh = [w for w in post_wins if int(w["window_id"]) not in before_chrome_wids]
            if fresh:
                target_wid = int(fresh[-1]["window_id"])
                break
            if not had_existing_chrome and post_wins:
                target_wid = int(post_wins[-1]["window_id"])
                break
            if resolved_profile is not None and not effective_new_window:
                # Chrome routed the tab into an already-open window of this profile!
                detected_wid: int | None = None
                for w in post_wins:
                    wid = int(w["window_id"])
                    if not before_demands.get(wid, False) and _window_demands_attention(wid):
                        detected_wid = wid
                        break
                if detected_wid is None and post_active != before_active:
                    if any(int(w["window_id"]) == post_active for w in post_wins):
                        detected_wid = int(post_active)
                if detected_wid is None:
                    for w in post_wins:
                        wid = int(w["window_id"])
                        if wid in before_titles and str(w.get("title", "")) != before_titles[wid]:
                            detected_wid = wid
                            break
                if detected_wid is not None:
                    target_wid = detected_wid
                    break
    elif wait_ms > 0:
        time.sleep(min(8.0, wait_ms / 1000.0))

    rotated_closed = False
    if rotate_old_wid is not None:
        if target_wid is not None and target_wid != rotate_old_wid:
            cres = close_window_impl(rotate_old_wid, display=active_dpy, wait_ms=900)
            rotated_closed = bool(cres.get("closed"))
            if not rotated_closed and is_virt:
                # Dismiss potential `beforeunload` ("Leave site?") confirmation on `:99` old draft tab
                activate_window_impl(window_id=rotate_old_wid)
                time.sleep(0.12)
                send_human_key("Return")
                time.sleep(0.15)
                cres2 = close_window_impl(rotate_old_wid, display=active_dpy, wait_ms=700)
                rotated_closed = bool(cres2.get("closed"))
        elif target_wid is None:
            target_wid = rotate_old_wid

    if target_wid is not None:
        if resolved_profile is not None:
            record_window_profile(target_wid, resolved_profile, display=active_dpy)
        pin_session_window(target_wid, active_dpy)
        if spawned_for_concurrency:
            record_window_activity(target_wid, active_dpy, ephemeral=True)
        elif rotate_old_wid is not None or not had_existing_chrome:
            record_window_activity(target_wid, active_dpy, ephemeral=False)

    if activate:
        if target_wid is not None:
            activate_window_impl(window_id=target_wid)
        else:
            activate_window_impl(wm_class="google-chrome")
    out_res: dict[str, Any] = {
        "ok": True,
        "action": "open_chrome_tabs",
        "display": active_dpy,
        "isolated_profile": is_virt,
        "new_window": effective_new_window and (rotate_old_wid is None),
        "opened_count": len(clean_urls),
        "target_window_id": target_wid,
        "pinned_window_id": get_pinned_window(active_dpy),
        "urls": clean_urls,
    }
    if suppressed_new_window:
        out_res["suppressed_new_window"] = True
    if spawned_for_concurrency:
        out_res["ephemeral_window"] = True
    if rotate_old_wid is not None and rotated_closed:
        out_res["rotated_old_window_id"] = rotate_old_wid
    if reaped_ephemeral_wids or closed_duplicate_wids:
        out_res["cleaned_window_ids"] = reaped_ephemeral_wids + closed_duplicate_wids
    if resolved_profile is not None:
        out_res["chrome_profile"] = resolved_profile["directory"]
        out_res["chrome_profile_name"] = resolved_profile["name"]
    return out_res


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
