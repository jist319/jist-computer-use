"""Local Streamable HTTP MCP + REST OpenAPI 3.1 + HTML5 Canvas Live PiP & Takeover Server (`jcu serve`).

Enables:
1. Workflow & Cloud/Container Agents (Dify, Coze, n8n, LangGraph, CrewAI, OpenAI SDK, Docker sandboxes)
   to drive the host Windows/macOS/Linux desktop via `/openapi.json` REST endpoints or `/mcp` Streamable HTTP.
2. Warm `<0.4s` local CLI acceleration (`jcu map`, `jcu click`, `jcu flow`) without reloading ONNX models.
3. Cross-platform HTML5 Canvas Live PiP Monitor & 1-Click Interactive Takeover (`GET /monitor`) on
   Windows, macOS, and Linux!
"""

from __future__ import annotations

import json
import os
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route

from . import __version__
from .backends import current_platform
from .concurrency import display_lock, touch_display_activity
from .desktop_ops import (
    activate_window_impl,
    list_windows_data,
    open_chrome_tabs_impl,
    press_key_impl,
    type_text_impl,
)
from .mcp_server import collect_environment_diagnostics, mcp
from .screen_dom import extract_screen_dom, format_screen_map_payload, prewarm_screen_dom
from .smart_flow import actuate_screen_element, execute_autonomous_goal_loop, execute_smart_flow
from .x11_driver import (
    capture_raw_jpeg_bytes,
    get_active_display,
    prewarm_controller,
    screen_size,
    switch_display_impl,
    xlib_button_click,
    xlib_glide,
    xlib_scroll,
)

_MONITOR_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>JCU · 实时后台桌面监控与接管</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: #0d1117; color: #e6edf3; font-family: system-ui, -apple-system, sans-serif; display: flex; flex-direction: column; height: 100vh; overflow: hidden; user-select: none; }
  header { height: 42px; background: #161b22; border-bottom: 1px solid #30363d; display: flex; align-items: center; justify-content: space-between; padding: 0 12px; gap: 8px; font-size: 13px; }
  .brand { font-weight: 600; display: flex; align-items: center; gap: 8px; }
  .badge { background: #21262d; border: 1px solid #30363d; border-radius: 6px; padding: 2px 8px; font-size: 12px; color: #8b949e; }
  .controls { display: flex; align-items: center; gap: 6px; }
  button, input { background: #21262d; color: #e6edf3; border: 1px solid #30363d; border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer; }
  button:hover { background: #30363d; }
  button.active { background: #238636; border-color: #2ea043; color: #fff; font-weight: 600; }
  input { width: 170px; cursor: text; }
  main { flex: 1; display: flex; align-items: center; justify-content: center; background: #010409; position: relative; overflow: hidden; }
  canvas { max-width: 100%; max-height: 100%; object-fit: contain; cursor: default; }
  canvas.takeover { outline: 2px solid #2ea043; cursor: crosshair; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <span>JCU · 后台监控台</span>
    <span id="infoBadge" class="badge">连接中...</span>
  </div>
  <div class="controls">
    <input id="txtBox" type="text" placeholder="接管时输入中英文回车发送..." />
    <button id="takeoverBtn">🖱️ 接管操作</button>
  </div>
</header>
<main>
  <canvas id="screen" width="1280" height="800"></canvas>
</main>
<script>
const params = new URLSearchParams(location.search);
const token = params.get("token") || "";
const headers = token ? { "Authorization": "Bearer " + token, "Content-Type": "application/json" } : { "Content-Type": "application/json" };
const canvas = document.getElementById("screen");
const ctx = canvas.getContext("2d");
const badge = document.getElementById("infoBadge");
const btn = document.getElementById("takeoverBtn");
const txtBox = document.getElementById("txtBox");
let takeover = false;
let desktopW = 2560, desktopH = 1600;
let busy = false;

btn.onclick = () => {
  takeover = !takeover;
  btn.classList.toggle("active", takeover);
  canvas.classList.toggle("takeover", takeover);
  btn.textContent = takeover ? "🟢 接管中 (点此退出)" : "🖱️ 接管操作";
};

async function refreshMeta() {
  try {
    const r = await fetch("/health", { headers });
    const d = await r.json();
    desktopW = d.desktop_width || 2560;
    desktopH = d.desktop_height || 1600;
    badge.textContent = `${d.platform} · ${d.display} (${desktopW}x${desktopH})`;
  } catch (_) {}
}

async function pumpFrame() {
  if (!busy) {
    busy = true;
    try {
      const q = token ? `?token=${encodeURIComponent(token)}&t=${Date.now()}` : `?t=${Date.now()}`;
      const img = new Image();
      img.onload = () => {
        if (canvas.width !== img.width || canvas.height !== img.height) {
          canvas.width = img.width; canvas.height = img.height;
        }
        ctx.drawImage(img, 0, 0);
        busy = false;
      };
      img.onerror = () => { busy = false; };
      img.src = "/v1/screenshot.jpg" + q;
    } catch (_) { busy = false; }
  }
  setTimeout(pumpFrame, takeover ? 140 : 320);
}

function toDesktopXY(ev) {
  const rect = canvas.getBoundingClientRect();
  const u = Math.max(0, Math.min(1, (ev.clientX - rect.left) / Math.max(1, rect.width)));
  const v = Math.max(0, Math.min(1, (ev.clientY - rect.top) / Math.max(1, rect.height)));
  return { x: Math.round(u * desktopW), y: Math.round(v * desktopH) };
}

async function sendInput(payload) {
  await fetch("/v1/input", { method: "POST", headers, body: JSON.stringify(payload) });
}

canvas.addEventListener("click", (ev) => {
  if (!takeover) return;
  const pt = toDesktopXY(ev);
  sendInput({ action: "click", x: pt.x, y: pt.y, button: "left" });
});
canvas.addEventListener("contextmenu", (ev) => {
  if (!takeover) return;
  ev.preventDefault();
  const pt = toDesktopXY(ev);
  sendInput({ action: "click", x: pt.x, y: pt.y, button: "right" });
});
canvas.addEventListener("wheel", (ev) => {
  if (!takeover) return;
  ev.preventDefault();
  const pt = toDesktopXY(ev);
  sendInput({ action: "scroll", x: pt.x, y: pt.y, direction: ev.deltaY > 0 ? "down" : "up", notches: 3 });
}, { passive: false });

txtBox.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && txtBox.value) {
    ev.preventDefault();
    const val = txtBox.value;
    txtBox.value = "";
    sendInput({ action: "type_text", text: val, press_enter: false });
  }
});

window.addEventListener("keydown", (ev) => {
  if (!takeover || document.activeElement === txtBox) return;
  const kMap = { "Enter": "Return", "Backspace": "BackSpace", "Escape": "Escape", "Tab": "Tab", "ArrowUp": "Up", "ArrowDown": "Down", "ArrowLeft": "Left", "ArrowRight": "Right" };
  if (kMap[ev.key]) {
    ev.preventDefault();
    sendInput({ action: "press_key", key: kMap[ev.key] });
  }
});

refreshMeta();
setInterval(refreshMeta, 5000);
pumpFrame();
</script>
</body>
</html>
"""


class _BearerTokenMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, expected_token: str) -> None:
        super().__init__(app)
        self.expected_token = expected_token

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        if not self.expected_token or request.url.path in ("/health", "/monitor", "/openapi.json"):
            return await call_next(request)
        q_tok = request.query_params.get("token", "").strip()
        auth = request.headers.get("authorization", "").strip()
        h_tok = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if q_tok != self.expected_token and h_tok != self.expected_token:
            return JSONResponse({"ok": False, "error": "Unauthorized (missing or invalid Bearer token)"}, status_code=401)
        return await call_next(request)


def build_openapi_schema() -> dict[str, Any]:
    """Generate OpenAPI 3.1.0 schema for Dify, Coze, n8n, LangGraph, and OpenAI Tool import."""
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "JistComputerUse (JCU) Universal Desktop Agent API",
            "version": __version__,
            "description": "Zero-CDP cross-platform desktop automation API (RapidOCR Screen DOM + Gemini Decision 2 + Native Human Kinematics).",
        },
        "paths": {
            "/health": {"get": {"operationId": "getHealth", "summary": "Check JCU server health and active display"}},
            "/v1/diagnostics": {"get": {"operationId": "getDiagnostics", "summary": "Full environment and telemetry diagnostics"}},
            "/v1/screen-map": {
                "post": {
                    "operationId": "getScreenMap",
                    "summary": "Extract pure-text RapidOCR [#ID] Screen DOM (~0.5s, zero image tokens)",
                    "requestBody": {"content": {"application/json": {"schema": {"type": "object", "properties": {"query_filter": {"type": "string"}, "detail": {"type": "string", "default": "high"}}}}}},
                }
            },
            "/v1/click-element": {
                "post": {
                    "operationId": "clickElement",
                    "summary": "Click and optionally fill/upload [#element_id] via 2D Gaussian human kinematics",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["element_id"], "properties": {"element_id": {"type": "integer"}, "offset_x": {"type": "integer"}, "offset_y": {"type": "integer"}, "then_type_text": {"type": "string"}, "clear_first": {"type": "boolean"}, "press_enter": {"type": "boolean"}, "hashtags": {"type": "array", "items": {"type": "string"}}, "site": {"type": "string"}, "then_select_file": {"type": "string"}}}}}},
                }
            },
            "/v1/smart-flow": {
                "post": {
                    "operationId": "runSmartFlow",
                    "summary": "Execute multi-step closed-loop semantic playbook (locate_and_click, locate_and_fill, wait_until_text, scroll_to_text, autonomous_goal)",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["steps"], "properties": {"steps": {"type": "array", "items": {"type": "object"}}, "site": {"type": "string"}, "allow_final_submit": {"type": "boolean", "default": False}}}}}},
                }
            },
            "/v1/autopilot": {
                "post": {
                    "operationId": "runAutopilot",
                    "summary": "Autonomous multi-step navigation & table export via RapidOCR + Gemini Decision 2",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["goal"], "properties": {"goal": {"type": "string"}, "max_steps": {"type": "integer", "default": 7}, "window_id": {"type": "integer"}}}}}},
                }
            },
            "/v1/windows": {"get": {"operationId": "listWindows", "summary": "List open desktop windows and Chrome profiles"}},
            "/v1/open-tabs": {
                "post": {
                    "operationId": "openChromeTabs",
                    "summary": "Open URLs in Chrome reusing single window per profile",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["urls"], "properties": {"urls": {"type": "array", "items": {"type": "string"}}, "profile": {"type": "string"}, "replace_tabs": {"type": "boolean"}}}}}},
                }
            },
            "/v1/desktop/switch": {
                "post": {
                    "operationId": "switchDisplay",
                    "summary": "Switch between isolated background desktop ('virtual') and main desktop ('host')",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["display"], "properties": {"display": {"type": "string"}}}}}},
                }
            },
        },
    }


def create_http_app(auth_token: str = "") -> Starlette:
    """Create the combined REST OpenAPI + Web PiP Monitor + MCP Streamable HTTP ASGI application."""
    tok = (auth_token or os.environ.get("JCU_HTTP_TOKEN", "")).strip()

    async def health(_req: Request) -> JSONResponse:
        dpy = get_active_display()
        try:
            sw, sh = screen_size()
            connected = True
        except Exception:
            sw, sh, connected = 0, 0, False
        return JSONResponse(
            {
                "ok": True,
                "version": __version__,
                "platform": current_platform(),
                "display": dpy,
                "connected": connected,
                "desktop_width": sw,
                "desktop_height": sh,
            }
        )

    async def openapi_spec(_req: Request) -> JSONResponse:
        return JSONResponse(build_openapi_schema())

    async def diagnostics(_req: Request) -> JSONResponse:
        return JSONResponse(collect_environment_diagnostics())

    async def monitor_page(_req: Request) -> HTMLResponse:
        return HTMLResponse(_MONITOR_HTML)

    async def screenshot_jpg(_req: Request) -> Response:
        jpeg = capture_raw_jpeg_bytes(max_width=1280, max_height=800, quality=68)
        return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def screen_map_ep(req: Request) -> JSONResponse:
        body: dict[str, Any] = {}
        if req.method == "POST":
            try:
                body = await req.json()
            except Exception:
                body = {}
        dpy = get_active_display()
        with display_lock(dpy):
            touch_display_activity(dpy)
            snap = extract_screen_dom(detail=body.get("detail", "high"))
            payload = format_screen_map_payload(
                snap,
                query_filter=body.get("query_filter"),
                max_elements=int(body.get("max_elements", 260)),
            )
        return JSONResponse(payload)

    async def click_element_ep(req: Request) -> JSONResponse:
        body = await req.json()
        dpy = get_active_display()
        with display_lock(dpy):
            touch_display_activity(dpy)
            res = actuate_screen_element(
                int(body["element_id"]),
                button=body.get("button", "left"),
                clicks=int(body.get("clicks", 1)),
                offset_x=int(body.get("offset_x", 0)),
                offset_y=int(body.get("offset_y", 0)),
                hover_ms=int(body.get("hover_ms", 0)),
                then_type_text=body.get("then_type_text"),
                clear_first=bool(body.get("clear_first", True)),
                press_enter=bool(body.get("press_enter", False)),
                hashtags=body.get("hashtags"),
                confirm_key=body.get("confirm_key", "auto"),
                site=body.get("site"),
                then_select_file=body.get("then_select_file"),
                allow_final_submit=bool(body.get("allow_final_submit", False)),
            )
        return JSONResponse(res)

    async def smart_flow_ep(req: Request) -> JSONResponse:
        body = await req.json()
        dpy = get_active_display()
        with display_lock(dpy):
            touch_display_activity(dpy)
            res = execute_smart_flow(
                steps=list(body.get("steps") or []),
                site=body.get("site"),
                speed_factor=float(body.get("speed_factor", 1.9)),
                allow_final_submit=bool(body.get("allow_final_submit", False)),
            )
        return JSONResponse(res)

    async def autopilot_ep(req: Request) -> JSONResponse:
        body = await req.json()
        dpy = get_active_display()
        with display_lock(dpy):
            touch_display_activity(dpy)
            if body.get("window_id") is not None:
                activate_window_impl(window_id=int(body["window_id"]))
            res = execute_autonomous_goal_loop(
                goal=str(body["goal"]),
                max_steps=int(body.get("max_steps", 7)),
                allow_final_submit=bool(body.get("allow_final_submit", False)),
            )
        return JSONResponse(res)

    async def windows_ep(_req: Request) -> JSONResponse:
        return JSONResponse({"ok": True, **list_windows_data()})

    async def open_tabs_ep(req: Request) -> JSONResponse:
        body = await req.json()
        dpy = get_active_display()
        with display_lock(dpy):
            touch_display_activity(dpy)
            res = open_chrome_tabs_impl(
                urls=list(body.get("urls") or []),
                profile=body.get("profile"),
                window_id=body.get("window_id"),
                new_window=body.get("new_window"),
                replace_tabs=body.get("replace_tabs"),
            )
        return JSONResponse(res)

    async def switch_desktop_ep(req: Request) -> JSONResponse:
        body = await req.json()
        return JSONResponse(switch_display_impl(str(body["display"])))

    async def raw_input_ep(req: Request) -> JSONResponse:
        body = await req.json()
        act = str(body.get("action") or "")
        dpy = get_active_display()
        with display_lock(dpy):
            touch_display_activity(dpy)
            if act == "click":
                xlib_glide(int(body["x"]), int(body["y"]), speed_factor=3.0)
                xlib_button_click(button=body.get("button", "left"), clicks=int(body.get("clicks", 1)))
                return JSONResponse({"ok": True, "action": "click"})
            if act == "scroll":
                res = xlib_scroll(
                    direction=body.get("direction", "down"),
                    notches=int(body.get("notches", 3)),
                    target_xy=(int(body["x"]), int(body["y"])) if "x" in body and "y" in body else None,
                )
                return JSONResponse(res)
            if act == "type_text":
                return JSONResponse(
                    type_text_impl(
                        str(body.get("text") or ""),
                        clear_first=bool(body.get("clear_first", False)),
                        press_enter=bool(body.get("press_enter", False)),
                    )
                )
            if act == "press_key":
                return JSONResponse(press_key_impl(str(body.get("key") or "Return")))
        return JSONResponse({"ok": False, "error": f"Unknown input action: {act}"}, status_code=400)

    routes: list[Any] = [
        Route("/health", health, methods=["GET"]),
        Route("/openapi.json", openapi_spec, methods=["GET"]),
        Route("/monitor", monitor_page, methods=["GET"]),
        Route("/v1/diagnostics", diagnostics, methods=["GET"]),
        Route("/v1/screenshot.jpg", screenshot_jpg, methods=["GET"]),
        Route("/v1/screen-map", screen_map_ep, methods=["GET", "POST"]),
        Route("/v1/click-element", click_element_ep, methods=["POST"]),
        Route("/v1/smart-flow", smart_flow_ep, methods=["POST"]),
        Route("/v1/autopilot", autopilot_ep, methods=["POST"]),
        Route("/v1/windows", windows_ep, methods=["GET"]),
        Route("/v1/open-tabs", open_tabs_ep, methods=["POST"]),
        Route("/v1/desktop/switch", switch_desktop_ep, methods=["POST"]),
        Route("/v1/input", raw_input_ep, methods=["POST"]),
    ]
    try:
        mcp_http_app = mcp.streamable_http_app()
        routes.append(Mount("/mcp", app=mcp_http_app))
    except Exception:
        pass

    middlewares = [Middleware(_BearerTokenMiddleware, expected_token=tok)] if tok else []
    return Starlette(routes=routes, middleware=middlewares)


def run_http_server(host: str = "127.0.0.1", port: int = 8765, token: str = "") -> None:
    """Start the local HTTP OpenAPI + Streamable MCP + Web PiP Monitor server via uvicorn."""
    import uvicorn

    prewarm_controller()
    prewarm_screen_dom(background=True)
    app = create_http_app(auth_token=token)
    uvicorn.run(app, host=host, port=int(port), log_level="warning")
