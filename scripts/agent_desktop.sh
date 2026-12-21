#!/usr/bin/env bash
# ==============================================================================
# agent_desktop.sh — Isolated Background X11 Desktop (:99) for JistComputerUse (jist-computer-use)
#
# Runs an isolated 2560x1600x24 TigerVNC X11 server + Openbox WM + isolated
# Google Chrome profile (with real NVIDIA RTX GPU hardware WebGL fingerprint)
# so `jist-computer-use` operates at full speed in the background with ZERO
# interference to your physical mouse, window focus, or clipboard on DISPLAY=:1.
#
# Commands:
#   ./scripts/agent_desktop.sh start [--with-chrome]   Start :99 background desktop
#   ./scripts/agent_desktop.sh ensure                  Idempotent fast check/start
#   ./scripts/agent_desktop.sh chrome [URL...]         Start/open URLs in :99 Chrome
#   ./scripts/agent_desktop.sh open <URL...>           Alias for `chrome <URL...>`
#   ./scripts/agent_desktop.sh sync-google [URL...]    Sync Google/YouTube login from host Chrome
#   ./scripts/agent_desktop.sh monitor                 Open 800x500 PiP live monitor (no focus steal)
#   ./scripts/agent_desktop.sh takeover                Open/focus full interactive VNC window
#   ./scripts/agent_desktop.sh view [--view-only]      Alias for takeover (interactive VNC window)
#   ./scripts/agent_desktop.sh status                  Show :99 health, windows & RAM usage
#   ./scripts/agent_desktop.sh clean-chrome            Gracefully close :99 Chrome & free multi-GB RAM
#   ./scripts/agent_desktop.sh stop                    Gracefully stop :99 & free 100% RAM
# ==============================================================================

set -euo pipefail

export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd -P)"
PYTHON_BIN="$PROJECT_ROOT/.venv/bin/python"
[[ -x "$PYTHON_BIN" ]] || PYTHON_BIN="python3"

INHERITED_DISPLAY="${DISPLAY:-}"

# Load optional overrides from project .env without clobbering explicit env vars
if [[ -f "$PROJECT_ROOT/.env" ]]; then
  while IFS='=' read -r raw_k raw_v; do
    k="$(echo "$raw_k" | xargs 2>/dev/null || true)"
    [[ -z "$k" || "$k" == \#* ]] && continue
    v="${raw_v%%#*}"
    v="$(echo "$v" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//")"
    if [[ -z "${!k:-}" && -n "$v" ]]; then
      export "$k=$v"
    fi
  done < "$PROJECT_ROOT/.env"
fi

AGENT_DISPLAY="${JCU_DISPLAY:-${HCU_DISPLAY:-:99}}"
GEOMETRY="${JCU_VIRTUAL_GEOMETRY:-${HCU_VIRTUAL_GEOMETRY:-2560x1600}}"
COLOR_DEPTH="${JCU_VIRTUAL_DEPTH:-${HCU_VIRTUAL_DEPTH:-24}}"
CHROME_PROFILE_DIR="${JCU_CHROME_USER_DATA_DIR:-${HCU_CHROME_USER_DATA_DIR:-$HOME/.config/google-chrome-agent}}"
DEFAULT_GPU_FLAGS="--ozone-platform=x11 --use-gl=angle --use-angle=vulkan --ignore-gpu-blocklist"
CHROME_GPU_FLAGS="${JCU_CHROME_GPU_FLAGS:-${HCU_CHROME_GPU_FLAGS:-$DEFAULT_GPU_FLAGS}}"

STATE_DIR="$HOME/.config/jcu-desktop"
PASSWD_FILE="$STATE_DIR/vncpasswd"
OPENBOX_RC="$STATE_DIR/openbox-rc.xml"
LOG_DIR="$PROJECT_ROOT/logs"

CMD="${1:-status}"
shift || true

WITH_CHROME=0
VIEW_ONLY=0
EXTRA_URLS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --display)
      AGENT_DISPLAY="$2"
      shift 2
      ;;
    --geometry)
      GEOMETRY="$2"
      shift 2
      ;;
    --with-chrome)
      WITH_CHROME=1
      shift
      ;;
    --view-only)
      VIEW_ONLY=1
      shift
      ;;
    *)
      EXTRA_URLS+=("$1")
      shift
      ;;
  esac
done

DISPLAY_NUM="${AGENT_DISPLAY#:}"
DISPLAY_NUM="${DISPLAY_NUM%%.*}"
VNC_PORT=$((5900 + DISPLAY_NUM))

is_x11_display_alive() {
  local dpy="$1"
  [[ -n "$dpy" && "$dpy" == :* ]] || return 1
  local dnum="${dpy#:}"
  dnum="${dnum%%.*}"
  [[ -S "/tmp/.X11-unix/X${dnum}" ]] || return 1
  DISPLAY="$dpy" "$PYTHON_BIN" - <<'PY' >/dev/null 2>&1
import os
import Xlib.display
d = Xlib.display.Display(os.environ["DISPLAY"])
d.screen().root.query_pointer()
d.close()
PY
}

resolve_host_display() {
  local systemd_env=""
  if command -v systemctl >/dev/null 2>&1; then
    systemd_env="$(systemctl --user show-environment 2>/dev/null || true)"
  fi
  if [[ -z "${XAUTHORITY:-}" && -n "$systemd_env" ]]; then
    local sys_xauth
    sys_xauth="$(printf '%s\n' "$systemd_env" | awk -F= '$1=="XAUTHORITY"{sub(/^XAUTHORITY=/,""); print; exit}')"
    if [[ -n "$sys_xauth" && -r "$sys_xauth" ]]; then
      export XAUTHORITY="$sys_xauth"
    fi
  fi

  local raw_cfg="${JCU_HOST_DISPLAY:-${HCU_HOST_DISPLAY:-}}"
  local sys_dpy=""
  if [[ -n "$systemd_env" ]]; then
    sys_dpy="$(printf '%s\n' "$systemd_env" | awk -F= '$1=="DISPLAY"{sub(/^DISPLAY=/,""); print; exit}')"
  fi

  local candidates=()
  if [[ -n "$raw_cfg" && "${raw_cfg,,}" != "auto" && "$raw_cfg" != "$AGENT_DISPLAY" ]]; then
    candidates+=("$raw_cfg")
  fi
  if [[ -n "${INHERITED_DISPLAY:-}" && "$INHERITED_DISPLAY" != "$AGENT_DISPLAY" ]]; then
    candidates+=("$INHERITED_DISPLAY")
  fi
  if [[ -n "$sys_dpy" && "$sys_dpy" != "$AGENT_DISPLAY" ]]; then
    candidates+=("$sys_dpy")
  fi

  local sock dnum cand
  for sock in /tmp/.X11-unix/X*; do
    [[ -S "$sock" && -O "$sock" ]] || continue
    dnum="${sock##*/X}"
    [[ "$dnum" =~ ^[0-9]+$ ]] || continue
    (( dnum < 90 )) || continue
    cand=":${dnum}"
    [[ "$cand" == "$AGENT_DISPLAY" ]] && continue
    candidates+=("$cand")
  done

  local seen=" "
  for cand in "${candidates[@]}"; do
    [[ -n "$cand" ]] || continue
    [[ "$seen" == *" $cand "* ]] && continue
    seen+="$cand "
    if is_x11_display_alive "$cand"; then
      printf '%s\n' "$cand"
      return 0
    fi
  done

  if [[ -n "$raw_cfg" && "${raw_cfg,,}" != "auto" ]]; then
    printf '%s\n' "$raw_cfg"
  elif [[ -n "$sys_dpy" && "$sys_dpy" != "$AGENT_DISPLAY" ]]; then
    printf '%s\n' "$sys_dpy"
  elif [[ -n "${INHERITED_DISPLAY:-}" && "$INHERITED_DISPLAY" != "$AGENT_DISPLAY" ]]; then
    printf '%s\n' "$INHERITED_DISPLAY"
  else
    printf ':0\n'
  fi
}

HOST_DISPLAY="$(resolve_host_display)"
if [[ -n "${JCU_VIRTUAL_DPI:-${HCU_VIRTUAL_DPI:-}}" ]]; then
  DPI="${JCU_VIRTUAL_DPI:-$HCU_VIRTUAL_DPI}"
else
  HOST_XFT_DPI="$(DISPLAY="$HOST_DISPLAY" xrdb -query 2>/dev/null | awk '/Xft\.dpi:/ {print int($2)}' || true)"
  DPI="${HOST_XFT_DPI:-120}"
fi

if [[ -n "${XDG_RUNTIME_DIR:-}" && -d "${XDG_RUNTIME_DIR}" ]]; then
  RUNTIME_JCU_DIR="${XDG_RUNTIME_DIR}/jcu"
else
  RUNTIME_JCU_DIR="/tmp/jcu_uid$(id -u)"
fi
DBUS_PROXY_SOCK="${RUNTIME_JCU_DIR}/dbus_proxy_${DISPLAY_NUM}.sock"

mkdir -p "$STATE_DIR" "$LOG_DIR" "$RUNTIME_JCU_DIR"
chmod 700 "$STATE_DIR" "$RUNTIME_JCU_DIR"

ensure_vnc_password() {
  if [[ ! -s "$PASSWD_FILE" ]]; then
    local secret
    secret="$("$PYTHON_BIN" -c 'import secrets; print(secrets.token_urlsafe(12)[:16])')"
    printf '%s\n' "$secret" | tigervncpasswd -f > "$PASSWD_FILE"
    chmod 600 "$PASSWD_FILE"
  fi
}

ensure_openbox_config() {
  if [[ ! -f "$OPENBOX_RC" ]]; then
    local src_rc=""
    for candidate in \
      "$HOME/.local/opt/agent-desktop/etc/xdg/openbox/rc.xml" \
      "/etc/xdg/openbox/rc.xml" \
      "$HOME/.config/openbox/rc.xml"; do
      if [[ -f "$candidate" ]]; then
        src_rc="$candidate"
        break
      fi
    done
    if [[ -n "$src_rc" ]]; then
      "$PYTHON_BIN" - "$src_rc" "$OPENBOX_RC" <<'PY'
import sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
xml = src.read_text(encoding="utf-8", errors="replace")
rule = """
    <application class="Google-chrome">
      <maximized>yes</maximized>
    </application>
"""
if "<applications>" in xml and 'class="Google-chrome"' not in xml:
    xml = xml.replace("<applications>", "<applications>" + rule, 1)
dst.write_text(xml, encoding="utf-8")
PY
    fi
  fi
}

is_display_alive() {
  DISPLAY="$AGENT_DISPLAY" "$PYTHON_BIN" - <<'PY' >/dev/null 2>&1
import os
import Xlib.display
d = Xlib.display.Display(os.environ["DISPLAY"])
d.screen().root.query_pointer()
d.close()
PY
}

is_openbox_alive() {
  pgrep -u "$USER" -f -- "[o]penbox.*openbox-rc.xml" >/dev/null 2>&1
}

is_xcompmgr_alive() {
  pgrep -u "$USER" -f -- "[x]compmgr.*jcu-${DISPLAY_NUM}" >/dev/null 2>&1 || \
    pgrep -u "$USER" -x "xcompmgr" >/dev/null 2>&1
}

is_monitor_alive() {
  pgrep -u "$USER" -f -- "[a]gent_monitor.py.*--agent-display $AGENT_DISPLAY" >/dev/null 2>&1
}

is_vncviewer_alive() {
  pgrep -u "$USER" -f -- "[x]tigervncviewer.*127.0.0.1::$VNC_PORT" >/dev/null 2>&1
}

is_dbus_proxy_alive() {
  [[ -S "$DBUS_PROXY_SOCK" ]] && pgrep -u "$USER" -f -- "[x]dg-dbus-proxy.*$DBUS_PROXY_SOCK" >/dev/null 2>&1
}

ensure_dbus_proxy() {
  if ! command -v xdg-dbus-proxy >/dev/null 2>&1 || [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
    return 0
  fi
  if is_dbus_proxy_alive; then
    return 0
  fi
  rm -f "$DBUS_PROXY_SOCK" 2>/dev/null || true
  : > "$LOG_DIR/dbusproxy_${DISPLAY_NUM}.log"
  run_detached "jcu-dbusproxy-${DISPLAY_NUM}" "$LOG_DIR/dbusproxy_${DISPLAY_NUM}.log" \
    xdg-dbus-proxy "$DBUS_SESSION_BUS_ADDRESS" "$DBUS_PROXY_SOCK" \
      --filter \
      --talk="org.freedesktop.secrets" \
      --talk="org.gnome.keyring.*"
  for _ in {1..30}; do
    [[ -S "$DBUS_PROXY_SOCK" ]] && break
    sleep 0.05
  done
}

run_detached() {
  local unit_prefix="$1"
  local log_file="$2"
  shift 2
  if command -v systemd-run >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
    local unit_name="${unit_prefix}-$(date +%s%N | cut -c1-13)"
    systemd-run --user --quiet --collect --unit="$unit_name" \
      bash -c 'exec "$@" >>"$0" 2>&1' "$log_file" "$@"
  else
    nohup "$@" >>"$log_file" 2>&1 &
  fi
}

start_desktop() {
  ensure_vnc_password
  ensure_openbox_config

  if ! is_display_alive; then
    # Clean up stale X11 lock files only when no X server owns the socket
    if [[ -f "/tmp/.X${DISPLAY_NUM}-lock" ]]; then
      local old_pid
      old_pid="$(tr -d '[:space:]' < "/tmp/.X${DISPLAY_NUM}-lock" 2>/dev/null || true)"
      if [[ -z "$old_pid" ]] || ! kill -0 "$old_pid" 2>/dev/null; then
        rm -f "/tmp/.X${DISPLAY_NUM}-lock" "/tmp/.X11-unix/X${DISPLAY_NUM}" 2>/dev/null || true
      fi
    fi

    : > "$LOG_DIR/xtigervnc_${DISPLAY_NUM}.log"
    run_detached "jcu-xtigervnc-${DISPLAY_NUM}" "$LOG_DIR/xtigervnc_${DISPLAY_NUM}.log" \
      Xtigervnc "$AGENT_DISPLAY" \
        -geometry "$GEOMETRY" \
        -depth "$COLOR_DEPTH" \
        -dpi "$DPI" \
        -localhost \
        -rfbport "$VNC_PORT" \
        -rfbauth "$PASSWD_FILE" \
        -SecurityTypes=VncAuth \
        -FrameRate=120 \
        -CompareFB=0 \
        -AlwaysShared=1 \
        -AcceptSetDesktopSize=0 \
        -SendCutText=0 \
        -AcceptCutText=0

    local tries=0
    while ! is_display_alive; do
      tries=$((tries + 1))
      if [[ $tries -ge 40 ]]; then
        echo "[ERROR] Xtigervnc failed to start on $AGENT_DISPLAY (see $LOG_DIR/xtigervnc_${DISPLAY_NUM}.log)" >&2
        exit 1
      fi
      sleep 0.1
    done
  fi

  if command -v xsetroot >/dev/null 2>&1; then
    DISPLAY="$AGENT_DISPLAY" xsetroot -solid "#1e222a" >/dev/null 2>&1 || true
  fi

  # Sync Xft.dpi (e.g. 120 = 125% HiDPI scaling) to match host :1 Chrome & app UI proportions!
  if command -v xrdb >/dev/null 2>&1; then
    printf 'Xft.dpi: %s\n' "$DPI" | DISPLAY="$AGENT_DISPLAY" xrdb -merge >/dev/null 2>&1 || true
  fi

  # Enable 120Hz RandR refresh rate on 2560x1600 VNC-0 so Chrome renders at smooth 120 FPS
  if [[ "$GEOMETRY" == "2560x1600" ]] && command -v xrandr >/dev/null 2>&1; then
    DISPLAY="$AGENT_DISPLAY" xrandr --newmode "2560x1600_120" 734.75 2560 2784 3064 3568 1600 1603 1609 1717 -hsync +vsync >/dev/null 2>&1 || true
    DISPLAY="$AGENT_DISPLAY" xrandr --addmode VNC-0 "2560x1600_120" >/dev/null 2>&1 || true
    DISPLAY="$AGENT_DISPLAY" xrandr --output VNC-0 --mode "2560x1600_120" >/dev/null 2>&1 || true
  fi

  if ! is_openbox_alive; then
    local ob_args=()
    [[ -f "$OPENBOX_RC" ]] && ob_args=(--config-file "$OPENBOX_RC")
    : > "$LOG_DIR/openbox_${DISPLAY_NUM}.log"
    run_detached "jcu-openbox-${DISPLAY_NUM}" "$LOG_DIR/openbox_${DISPLAY_NUM}.log" \
      env -u WAYLAND_DISPLAY \
        DISPLAY="$AGENT_DISPLAY" \
        XDG_SESSION_TYPE=x11 \
        XDG_CURRENT_DESKTOP=Openbox \
        GTK_USE_PORTAL=0 \
        openbox "${ob_args[@]}"
    sleep 0.3
  fi

  # Lightweight XComposite backing-store so Vulkan multi-window raises composite in 0ms
  if command -v xcompmgr >/dev/null 2>&1 && ! is_xcompmgr_alive; then
    : > "$LOG_DIR/xcompmgr_${DISPLAY_NUM}.log"
    run_detached "jcu-xcompmgr-${DISPLAY_NUM}" "$LOG_DIR/xcompmgr_${DISPLAY_NUM}.log" \
      env DISPLAY="$AGENT_DISPLAY" xcompmgr
    sleep 0.1
  fi

  # Filtered DBus proxy: unlocks gnome-keyring (v11 Cookies) while blocking xdg-desktop-portal!
  ensure_dbus_proxy
}

prepare_chrome_profile() {
  mkdir -p "$CHROME_PROFILE_DIR/Default"
  chmod 700 "$CHROME_PROFILE_DIR"
  [[ -f "$CHROME_PROFILE_DIR/First Run" ]] || : > "$CHROME_PROFILE_DIR/First Run"

  # On very first init, copy non-session Bookmarks if user has them (NEVER copy Cookies/Tokens!)
  if [[ ! -f "$CHROME_PROFILE_DIR/Default/Bookmarks" && -f "$HOME/.config/google-chrome/Default/Bookmarks" ]]; then
    cp -f "$HOME/.config/google-chrome/Default/Bookmarks" "$CHROME_PROFILE_DIR/Default/Bookmarks" 2>/dev/null || true
  fi

  # Enable Chrome native Memory Saver (`high_efficiency_mode.state = 2`) & clean exit flags when stopped
  if ! pgrep -u "$USER" -f -- "[c]hrome.*--user-data-dir=$CHROME_PROFILE_DIR" >/dev/null 2>&1; then
    "$PYTHON_BIN" - "$CHROME_PROFILE_DIR" <<'PY' 2>/dev/null || true
import json, sys
from pathlib import Path

base = Path(sys.argv[1])
ls_path = base / "Local State"
ls_data = {}
if ls_path.is_file():
    try:
        loaded = json.loads(ls_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            ls_data = loaded
    except Exception:
        ls_data = {}
ls_data.setdefault("performance_tuning", {}).setdefault("high_efficiency_mode", {})["state"] = 2
ls_path.write_text(json.dumps(ls_data, ensure_ascii=False), encoding="utf-8")

for p in base.glob("*/Preferences"):
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        prof = data.setdefault("profile", {})
        prof["exit_type"] = "Normal"
        prof["exited_cleanly"] = True
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        continue
PY
  fi
}

launch_chrome() {
  start_desktop
  prepare_chrome_profile

  local chrome_bin="/opt/google/chrome/chrome"
  if [[ ! -x "$chrome_bin" ]]; then
    chrome_bin="$(command -v google-chrome || echo google-chrome)"
  fi

  # shellcheck disable=SC2206
  local gpu_arr=($CHROME_GPU_FLAGS)
  local vk_env=()
  if [[ -z "${VK_ICD_FILENAMES:-}" && -f "/usr/share/vulkan/icd.d/nvidia_icd.json" ]]; then
    vk_env=(VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json)
  fi

  local dbus_wrap=()
  local pw_args=()
  local desktop_name="GNOME"
  if [[ -S "$DBUS_PROXY_SOCK" ]]; then
    dbus_wrap=(env "DBUS_SESSION_BUS_ADDRESS=unix:path=$DBUS_PROXY_SOCK")
  elif command -v dbus-run-session >/dev/null 2>&1 && ! pgrep -u "$USER" -f -- "[c]hrome.*--user-data-dir=$CHROME_PROFILE_DIR" >/dev/null 2>&1; then
    dbus_wrap=(env -u DBUS_SESSION_BUS_ADDRESS dbus-run-session --)
    pw_args=(--password-store=basic)
    desktop_name="Openbox"
  fi

  run_detached "jcu-chrome-${DISPLAY_NUM}" "$LOG_DIR/chrome_agent_${DISPLAY_NUM}.log" \
    env -u WAYLAND_DISPLAY \
      DISPLAY="$AGENT_DISPLAY" \
      XDG_SESSION_TYPE=x11 \
      XDG_CURRENT_DESKTOP="$desktop_name" \
      GTK_USE_PORTAL=0 \
      "${vk_env[@]}" \
      "${dbus_wrap[@]}" \
      "$chrome_bin" \
        "--user-data-dir=$CHROME_PROFILE_DIR" \
        "${pw_args[@]}" \
        --no-first-run \
        --no-default-browser-check \
        --start-maximized \
        "${gpu_arr[@]}" \
        "${EXTRA_URLS[@]}"
}

stop_agent_chrome() {
  # 1. Gracefully close Chrome X11 windows via EWMH WM_DELETE_WINDOW first so SQLite Cookies flush cleanly
  if command -v wmctrl >/dev/null 2>&1 && is_display_alive; then
    local hex_wids
    hex_wids="$(DISPLAY="$AGENT_DISPLAY" wmctrl -l -x 2>/dev/null | awk 'tolower($3) ~ /google-chrome/ {print $1}' || true)"
    for hw in $hex_wids; do
      DISPLAY="$AGENT_DISPLAY" wmctrl -i -c "$hw" >/dev/null 2>&1 || true
    done
    for _ in {1..25}; do
      pgrep -u "$USER" -f -- "[c]hrome.*--user-data-dir=$CHROME_PROFILE_DIR" >/dev/null 2>&1 || break
      sleep 0.1
    done
  fi

  # 2. Terminate any lingering background Chrome helper/service-worker processes
  local chrome_pids
  chrome_pids="$(pgrep -u "$USER" -f -- "[c]hrome.*--user-data-dir=$CHROME_PROFILE_DIR" || true)"
  if [[ -n "$chrome_pids" ]]; then
    kill -TERM $chrome_pids 2>/dev/null || true
    for _ in {1..30}; do
      pgrep -u "$USER" -f -- "[c]hrome.*--user-data-dir=$CHROME_PROFILE_DIR" >/dev/null 2>&1 || break
      sleep 0.1
    done
  fi

  rm -f "${RUNTIME_JCU_DIR}/claims__"*.json 2>/dev/null || true
  prepare_chrome_profile
}

sync_google_auth() {
  local was_running=0
  if pgrep -u "$USER" -f -- "[c]hrome.*--user-data-dir=$CHROME_PROFILE_DIR" >/dev/null 2>&1; then
    was_running=1
  fi
  stop_agent_chrome
  prepare_chrome_profile
  "$PYTHON_BIN" "$SCRIPT_DIR/sync_chrome_google.py" --agent-dir "$CHROME_PROFILE_DIR"
  start_desktop
  if [[ ${#EXTRA_URLS[@]} -gt 0 || $was_running -eq 1 || $WITH_CHROME -eq 1 ]]; then
    launch_chrome
  fi
}

stop_desktop() {
  # 1. Gracefully stop :99 Chrome first so SQLite Cookies flush cleanly
  stop_agent_chrome

  # 2. Stop monitor/viewer, dbus-proxy, xcompmgr, openbox and Xtigervnc for AGENT_DISPLAY
  pkill -u "$USER" -f -- "[x]dg-dbus-proxy.*$DBUS_PROXY_SOCK" 2>/dev/null || true
  rm -f "$DBUS_PROXY_SOCK" 2>/dev/null || true
  pkill -u "$USER" -f -- "[a]gent_monitor.py.*--agent-display $AGENT_DISPLAY" 2>/dev/null || true
  pkill -u "$USER" -f -- "[x]tigervncviewer.*127.0.0.1::$VNC_PORT" 2>/dev/null || true
  pkill -u "$USER" -x "xcompmgr" 2>/dev/null || true
  pkill -u "$USER" -f -- "[o]penbox.*openbox-rc.xml" 2>/dev/null || true
  pkill -u "$USER" -f -- "[X]tigervnc $AGENT_DISPLAY " 2>/dev/null || true
  pkill -u "$USER" -f -- "[X]tigervnc $AGENT_DISPLAY$" 2>/dev/null || true
  sleep 0.2
}

show_status() {
  if is_display_alive; then
    echo "[RUNNING] Isolated Agent Desktop DISPLAY=$AGENT_DISPLAY (VNC 127.0.0.1:$VNC_PORT, geometry=$GEOMETRY)"
    local rss_kb=0
    local pids
    pids="$( {
      pgrep -u "$USER" -f -- "[X]tigervnc $AGENT_DISPLAY" || true
      pgrep -u "$USER" -f -- "[o]penbox.*openbox-rc.xml" || true
      pgrep -u "$USER" -x "xcompmgr" || true
      pgrep -u "$USER" -f -- "[c]hrome.*--user-data-dir=$CHROME_PROFILE_DIR" || true
    } | sort -u | tr '\n' ' ' )"
    if [[ -n "${pids// /}" ]]; then
      rss_kb="$(ps -o rss= -p $pids 2>/dev/null | awk '{s+=$1} END {print s+0}')"
    fi
    awk -v kb="$rss_kb" 'BEGIN { printf "  Memory Usage : %.1f MB RSS (all :99 processes combined)\n", kb/1024.0 }'
    echo "  Chrome Dir   : $CHROME_PROFILE_DIR"
    if is_monitor_alive; then
      echo "  PiP Monitor  : OPEN on $HOST_DISPLAY (read-only live PiP)"
    else
      echo "  PiP Monitor  : closed (auto-opens when JCU runs)"
    fi
    echo "  Windows      :"
    DISPLAY="$AGENT_DISPLAY" wmctrl -l -x 2>/dev/null | sed 's/^/    /' || echo "    (none)"
  else
    echo "[STOPPED] Isolated Agent Desktop DISPLAY=$AGENT_DISPLAY (0 MB RAM used; auto-starts on first MCP tool call)"
  fi
}

open_monitor() {
  local extra_mon_args=("$@")
  start_desktop
  if is_monitor_alive; then
    DISPLAY="$HOST_DISPLAY" wmctrl -a "JistComputerUse" 2>/dev/null || true
    return 0
  fi
  chmod +x "$SCRIPT_DIR/agent_monitor.py" 2>/dev/null || true
  run_detached "jcu-monitor-${DISPLAY_NUM}" "$LOG_DIR/monitor_${DISPLAY_NUM}.log" \
    env DISPLAY="$HOST_DISPLAY" GDK_BACKEND=x11 \
      /usr/bin/python3 "$SCRIPT_DIR/agent_monitor.py" \
      --agent-display "$AGENT_DISPLAY" \
      --host-display "$HOST_DISPLAY" \
      "${extra_mon_args[@]}"
}

ensure_monitor() {
  start_desktop
  if is_monitor_alive || is_vncviewer_alive; then
    return 0
  fi
  open_monitor
}

open_viewer() {
  start_desktop
  if is_vncviewer_alive; then
    DISPLAY="$HOST_DISPLAY" wmctrl -a "TigerVNC" 2>/dev/null || true
    echo "[OK] Focused existing TigerVNC interactive window on $HOST_DISPLAY"
    return 0
  fi
  local viewer_args=(
    -display "$HOST_DISPLAY"
    -passwd "$PASSWD_FILE"
    -SecurityTypes=VncAuth,TLSVnc
    -AutoSelect=0
    -PreferredEncoding=Raw
    -NoJPEG=1
    -CompressLevel=0
    -PointerEventInterval=0
    -Shared=1
    -RemoteResize=0
    -AcceptClipboard=0
    -SendClipboard=0
    -SendPrimary=0
    -SetPrimary=0
    -CursorType=System
  )
  if [[ $VIEW_ONLY -eq 1 ]]; then
    viewer_args+=(-ViewOnly=1)
  fi
  run_detached "jcu-vncviewer-${DISPLAY_NUM}" "$LOG_DIR/vncviewer_${DISPLAY_NUM}.log" \
    xtigervncviewer "${viewer_args[@]}" "127.0.0.1::$VNC_PORT"
  echo "[OK] Opened TigerVNC preview window on $HOST_DISPLAY -> 127.0.0.1:$VNC_PORT (close window anytime; :99 keeps running in background)"
}

case "$CMD" in
  ensure)
    start_desktop
    [[ $WITH_CHROME -eq 1 ]] && launch_chrome
    ;;
  start)
    start_desktop
    [[ $WITH_CHROME -eq 1 ]] && launch_chrome
    show_status
    ;;
  chrome|open)
    launch_chrome
    sleep 0.6
    show_status
    ;;
  sync-google)
    sync_google_auth
    sleep 0.6
    show_status
    ;;
  monitor|pip)
    open_monitor
    echo "[OK] Opened 800x500 PiP live monitor on $HOST_DISPLAY (read-only, no focus steal)"
    ;;
  ensure-monitor)
    ensure_monitor
    ;;
  view|peek|takeover)
    open_monitor --takeover
    echo "[OK] Opened/focused Agent PiP window in direct interactive takeover mode (no extra VNC window)"
    ;;
  vnc)
    open_viewer
    ;;
  clean-chrome|stop-chrome|gc)
    stop_agent_chrome
    echo "[OK] Gracefully closed $AGENT_DISPLAY Chrome & enabled native Memory Saver (desktop stays ready)"
    show_status
    ;;
  stop|down)
    stop_desktop
    show_status
    ;;
  restart)
    stop_desktop
    start_desktop
    [[ $WITH_CHROME -eq 1 ]] && launch_chrome
    show_status
    ;;
  status)
    show_status
    ;;
  *)
    echo "Usage: $0 {start|ensure|chrome|open|sync-google|monitor|takeover|view|status|clean-chrome|stop|restart} [--with-chrome] [--view-only] [URL...]" >&2
    exit 2
    ;;
esac
