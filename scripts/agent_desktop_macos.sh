#!/usr/bin/env bash
# ============================================================================
# JistComputerUse (JCU v3.0) — macOS Secondary-User Isolated Background Desktop
# ============================================================================
# Creates & manages a secondary local macOS GUI user (`jcu_agent`) via macOS
# Fast User Switching + native macOS Screen Sharing VNC (`127.0.0.1:5900`) so
# AI Agents drive Chrome and native macOS apps inside a background Aqua session
# WITHOUT touching the primary user's cursor, focus, or clipboard!
#
# Usage:
#   sudo bash scripts/agent_desktop_macos.sh setup     # One-time user & LaunchAgent setup
#   bash scripts/agent_desktop_macos.sh start          # Wake background session & worker
#   bash scripts/agent_desktop_macos.sh ensure         # Wake if not already running
#   bash scripts/agent_desktop_macos.sh status         # Check worker & VNC health
#   bash scripts/agent_desktop_macos.sh monitor        # Open 860x560 Live PiP & Takeover UI
#   bash scripts/agent_desktop_macos.sh view           # Open full macOS Screen Sharing window
# ============================================================================

set -euo pipefail

ACTION="${1:-status}"
shift || true

AGENT_USER="${JCU_MACOS_AGENT_USER:-jcu_agent}"
PORT="${JCU_ISOLATED_PORT:-8766}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --user) AGENT_USER="$2"; shift 2 ;;
    *) shift ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
CFG_DIR="${HOME}/Library/Application Support/JistComputerUse"
mkdir -p "${CFG_DIR}"
SESSION_JSON="${CFG_DIR}/isolated_session.json"

worker_ready() {
  curl -fsS --max-time 1 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1
}

read_token() {
  if [[ -f "${SESSION_JSON}" ]]; then
    python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("token",""))' "${SESSION_JSON}" 2>/dev/null || true
  fi
}

case "${ACTION}" in
  setup)
    if [[ "${EUID}" -ne 0 ]]; then
      echo "[ERROR] Run setup once with sudo: sudo bash scripts/agent_desktop_macos.sh setup" >&2
      exit 1
    fi
    TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
    AGENT_PASS="Jcu$(python3 -c 'import secrets; print(secrets.token_hex(6))')!"

    if ! id "${AGENT_USER}" >/dev/null 2>&1; then
      echo "[1/4] Creating secondary macOS GUI user '${AGENT_USER}'..."
      sysadminctl -addUser "${AGENT_USER}" -fullName "JistComputerUse Background" -password "${AGENT_PASS}"
    fi

    echo "[2/4] Enabling macOS Screen Sharing service (localhost VNC :5900)..."
    launchctl enable system/com.apple.screensharing || true
    launchctl bootstrap system /System/Library/LaunchDaemons/com.apple.screensharing.plist 2>/dev/null || true

    echo "[3/4] Installing LaunchAgent inside /Users/${AGENT_USER}/Library/LaunchAgents..."
    JCU_BIN="$(command -v jcu || echo "${PROJECT_ROOT}/.venv/bin/jcu")"
    LA_DIR="/Users/${AGENT_USER}/Library/LaunchAgents"
    mkdir -p "${LA_DIR}"
    PLIST="${LA_DIR}/com.jist.computer-use.worker.plist"
    cat > "${PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.jist.computer-use.worker</string>
  <key>ProgramArguments</key>
  <array>
    <string>${JCU_BIN}</string>
    <string>serve</string>
    <string>--host</string>
    <string>127.0.0.1</string>
    <string>--port</string>
    <string>${PORT}</string>
    <string>--token</string>
    <string>${TOKEN}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
</dict>
</plist>
EOF
    chown -R "${AGENT_USER}:staff" "/Users/${AGENT_USER}/Library/LaunchAgents"

    REAL_HOME="$(eval echo "~${SUDO_USER:-$USER}")"
    USER_CFG_DIR="${REAL_HOME}/Library/Application Support/JistComputerUse"
    mkdir -p "${USER_CFG_DIR}"
    cat > "${USER_CFG_DIR}/isolated_session.json" <<EOF
{
  "platform": "macos",
  "host": "127.0.0.1",
  "port": ${PORT},
  "token": "${TOKEN}",
  "macos_user": "${AGENT_USER}",
  "geometry": "2560x1600"
}
EOF
    chown -R "${SUDO_USER:-$USER}:staff" "${USER_CFG_DIR}"
    chmod 600 "${USER_CFG_DIR}/isolated_session.json"
    echo "[4/4] Done! Log into '${AGENT_USER}' once via Screen Sharing (`bash scripts/agent_desktop_macos.sh view`) to grant Accessibility & Screen Recording."
    ;;

  start|ensure)
    if worker_ready; then
      echo "[OK] macOS isolated background worker running on 127.0.0.1:${PORT}"
      exit 0
    fi
    open -g "vnc://${AGENT_USER}@127.0.0.1:5900" >/dev/null 2>&1 || true
    for _ in $(seq 1 20); do
      sleep 0.5
      if worker_ready; then
        echo "[OK] macOS isolated background desktop ready on 127.0.0.1:${PORT}"
        exit 0
      fi
    done
    echo "[WARN] Background session worker on 127.0.0.1:${PORT} not reachable yet (run 'sudo bash scripts/agent_desktop_macos.sh setup' first)." >&2
    exit 1
    ;;

  status)
    if worker_ready; then
      echo "[RUNNING] macOS Isolated Background Desktop (user=${AGENT_USER}, worker=127.0.0.1:${PORT})"
    else
      echo "[STOPPED] macOS Isolated Background Desktop (user=${AGENT_USER}, worker=127.0.0.1:${PORT})"
    fi
    ;;

  monitor)
    TOK="$(read_token)"
    URL="http://127.0.0.1:${PORT}/monitor?token=${TOK}"
    CHROME_APP="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if [[ -x "${CHROME_APP}" ]]; then
      "${CHROME_APP}" "--app=${URL}" --window-size=860,560 >/dev/null 2>&1 &
    else
      open "${URL}"
    fi
    ;;

  view)
    open "vnc://${AGENT_USER}@127.0.0.1:5900"
    ;;

  stop)
    pkill -u "${AGENT_USER}" "Google Chrome" 2>/dev/null || true
    echo "[OK] Signaled background Chrome for ${AGENT_USER} to close."
    ;;
esac
