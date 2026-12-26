"""Nexora FastAPI server entrypoint — shared backend for Native Linux and LAN Web/PWA clients."""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api import routes_console, routes_core, routes_features
from backend.core import config
from backend.core.database import db
from backend.core.events import event_bus
from backend.core.logger import log_event, prune_logs
from backend.core.security import (
    SESSION_COOKIE_NAME,
    detect_device_type,
    ensure_host_desktop_device,
    get_device_by_token,
    is_lan_ip,
    is_loopback,
)
from backend.protocols.simulator import simulator
from backend.services.connection_manager import connection_manager
from backend.services.quickinstall_service import quickinstall_service
from backend.services.repo_service import repo_service
from backend.services.sync_service import sync_service
from backend.services.transfer_engine import transfer_engine

# Endpoints accessible before LAN browser completes pairing
PUBLIC_API_PATHS = {
    "/api/health",
    "/api/auth/session",
    "/api/auth/pair-request",
    "/api/auth/pair-status",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    config.ensure_directories()
    db.initialize()
    event_bus.set_loop(asyncio.get_running_loop())
    repo_service.ensure_builtin_seeded()
    ensure_host_desktop_device(token_override=os.environ.get("NEXORA_DESKTOP_TOKEN"))
    prune_logs()

    if os.environ.get("NEXORA_DEMO") == "1" or db.get_setting("general", {}).get("simulation_auto_start", False):
        connection_manager.enable_simulation(True)

    transfer_engine.start()
    quickinstall_service.start()
    sync_service.start()
    log_event(
        "system",
        f"Nexora {config.APP_VERSION} backend started (LAN: {', '.join(config.get_lan_addresses()) or 'loopback only'})",
    )
    try:
        yield
    finally:
        await sync_service.stop()
        await quickinstall_service.stop()
        await transfer_engine.stop()
        simulator.stop()
        log_event("system", "Nexora backend stopped gracefully")


app = FastAPI(
    title="Nexora",
    version=config.APP_VERSION,
    docs_url="/api/docs",
    redoc_url=None,
    lifespan=lifespan,
)


@app.middleware("http")
async def lan_and_pairing_guard(request: Request, call_next):
    client_ip = request.client.host if request.client else ""
    path = request.url.path
    gen = db.get_setting("general", {})

    # Restrict access to local network / loopback by default
    if gen.get("restrict_to_lan", True) and not is_lan_ip(client_ip):
        # Allow TestClient synthetic host "testclient"
        if client_ip not in ("testclient", ""):
            return JSONResponse(
                {"detail": "Nexora is restricted to local network (LAN) connections by default."},
                status_code=403,
            )

    # Protect API routes for unpaired non-loopback browsers
    if path.startswith("/api/") and path not in PUBLIC_API_PATHS:
        if client_ip != "testclient" and not is_loopback(client_ip):
            if gen.get("require_pairing_for_lan", True):
                token = request.cookies.get(SESSION_COOKIE_NAME)
                if not token:
                    auth = request.headers.get("Authorization", "")
                    if auth.startswith("Bearer "):
                        token = auth[7:].strip()
                    else:
                        token = request.headers.get("X-Nexora-Token")
                dev = get_device_by_token(token)
                if not dev:
                    return JSONResponse(
                        {"detail": "Device pairing required. Approve this browser on the Linux host desktop."},
                        status_code=401,
                    )

    return await call_next(request)


app.include_router(routes_core.router)
app.include_router(routes_console.router)
app.include_router(routes_features.router)


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    client_ip = ws.client.host if ws.client else ""
    ua = ws.headers.get("user-agent", "")
    gen = db.get_setting("general", {})

    if gen.get("restrict_to_lan", True) and client_ip not in ("testclient", "") and not is_lan_ip(client_ip):
        await ws.close(code=1008)
        return

    token = ws.cookies.get(SESSION_COOKIE_NAME) or ws.query_params.get("token")
    dev = get_device_by_token(token)
    loopback = is_loopback(client_ip)
    if not loopback and gen.get("require_pairing_for_lan", True) and not dev:
        await ws.close(code=4401)
        return

    meta = {
        "device_id": dev["id"] if dev else ("host-loopback" if loopback else "lan"),
        "device_name": dev["name"] if dev else ("Linux Host" if loopback else detect_device_type(ua)),
        "is_host_desktop": bool((dev and dev.get("is_host_desktop")) or (loopback and "nexoradesktop" in ua.lower()) or loopback),
        "ip": client_ip,
    }
    await event_bus.connect(ws, meta)
    try:
        # Push initial snapshot hint
        await ws.send_json({"type": "hello", "payload": {"version": config.APP_VERSION, "clients": len(event_bus.get_clients())}})
        while True:
            _ = await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await event_bus.disconnect(ws)


# Static frontend & PWA assets
if config.FRONTEND_DIR.exists():
    app.mount("/css", StaticFiles(directory=str(config.FRONTEND_DIR / "css")), name="css")
    app.mount("/js", StaticFiles(directory=str(config.FRONTEND_DIR / "js")), name="js")
    app.mount("/assets", StaticFiles(directory=str(config.FRONTEND_DIR / "assets")), name="assets")


@app.get("/manifest.webmanifest")
async def pwa_manifest() -> FileResponse:
    return FileResponse(str(config.FRONTEND_DIR / "manifest.webmanifest"), media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    return FileResponse(str(config.FRONTEND_DIR / "sw.js"), media_type="application/javascript")


@app.get("/{full_path:path}")
async def spa_fallback(full_path: str) -> FileResponse:
    if full_path.startswith("api/"):
        raise HTTPException(404, "API route not found")
    candidate = (config.FRONTEND_DIR / full_path).resolve()
    if full_path and candidate.is_file() and str(candidate).startswith(str(config.FRONTEND_DIR.resolve())):
        return FileResponse(str(candidate))
    return FileResponse(str(config.FRONTEND_DIR / "index.html"))
