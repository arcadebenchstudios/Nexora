"""Core API routes: auth/pairing, dashboard, theme, settings, notifications, logs, diagnostics, sync."""
from __future__ import annotations

import json
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, UploadFile, File
from fastapi.responses import FileResponse

from backend.core import config
from backend.core.database import db
from backend.core.events import event_bus
from backend.core.locks import lock_manager
from backend.core.logger import (
    export_diagnostic_report,
    log_event,
    prune_logs,
    query_logs,
    save_diagnostic_export,
)
from backend.core.security import (
    SESSION_COOKIE_NAME,
    approve_device,
    create_pairing_request,
    deny_device,
    detect_device_type,
    get_device_by_token,
    get_device_status_by_token,
    is_loopback,
    list_devices,
    redact_value,
    revoke_device,
)
from backend.services.connection_manager import connection_manager
from backend.services.game_service import game_service
from backend.services.notification_service import list_notifications, mark_read, unread_count
from backend.services.quickinstall_service import quickinstall_service
from backend.services.skin_service import generate_m3_palette
from backend.services.speedtest_service import speedtest_service
from backend.services.storage_service import storage_service
from backend.services.sync_service import sync_service
from backend.services.transfer_engine import transfer_engine
from backend.services.troubleshooter_service import troubleshooter_service

router = APIRouter(prefix="/api")


def _get_token(request: Request) -> str | None:
    cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie:
        return cookie
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return request.headers.get("X-Nexora-Token")


@router.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "app": config.APP_NAME,
        "version": config.APP_VERSION,
        "simulation_mode": connection_manager.is_simulation,
    }


@router.get("/auth/session")
async def auth_session(request: Request) -> dict[str, Any]:
    client_ip = request.client.host if request.client else ""
    ua = request.headers.get("user-agent", "")
    token = _get_token(request)
    loopback = is_loopback(client_ip)
    dev = get_device_by_token(token)
    pending = get_device_status_by_token(token) if not dev else None
    gen = db.get_setting("general", {})
    require_pairing = bool(gen.get("require_pairing_for_lan", True))
    authenticated = bool(dev) or loopback or (not require_pairing)
    return {
        "authenticated": authenticated,
        "is_loopback": loopback,
        "is_host_desktop": bool((dev and dev.get("is_host_desktop")) or (loopback and "nexoradesktop" in ua.lower())),
        "device_type": detect_device_type(ua),
        "device": dev,
        "pending_device": pending if (pending and pending.get("status") == "pending") else None,
        "lan_addresses": config.get_lan_addresses(),
        "port": config.get_host_bind()[1],
        "require_pairing": require_pairing,
        "app_version": config.APP_VERSION,
    }


@router.post("/auth/pair-request")
async def pair_request(request: Request, response: Response) -> dict[str, Any]:
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    client_ip = request.client.host if request.client else ""
    ua = request.headers.get("user-agent", "")
    name = str(body.get("device_name") or "").strip()
    dev, raw_token = create_pairing_request(name, ua, client_ip)
    response.set_cookie(
        SESSION_COOKIE_NAME,
        raw_token,
        httponly=True,
        samesite="lax",
        max_age=365 * 86400,
    )
    log_event("system", f"New device pairing request: {dev['name']} ({client_ip}) code={dev['pairing_code']}")
    return {"device": dev}


@router.get("/auth/pair-status")
async def pair_status(request: Request) -> dict[str, Any]:
    token = _get_token(request)
    dev = get_device_status_by_token(token)
    if not dev:
        return {"status": "none", "device": None}
    return {"status": dev["status"], "device": dev}


@router.get("/devices")
async def get_devices() -> dict[str, Any]:
    return {
        "devices": list_devices(),
        "online_clients": event_bus.get_clients(),
        "active_locks": lock_manager.active_locks(),
    }


@router.post("/devices/{device_id}/approve")
async def approve_pairing(device_id: str, request: Request) -> dict[str, Any]:
    client_ip = request.client.host if request.client else ""
    dev = get_device_by_token(_get_token(request))
    if not is_loopback(client_ip) and not (dev and dev.get("is_host_desktop")):
        raise HTTPException(403, "Only the Linux host desktop can approve device pairing.")
    updated = approve_device(device_id)
    if not updated:
        raise HTTPException(404, "Device not found or already revoked.")
    log_event("system", f"Approved paired device: {updated['name']} ({updated['ip_address']})")
    return {"device": updated}


@router.post("/devices/{device_id}/deny")
async def deny_pairing(device_id: str, request: Request) -> dict[str, Any]:
    client_ip = request.client.host if request.client else ""
    dev = get_device_by_token(_get_token(request))
    if not is_loopback(client_ip) and not (dev and dev.get("is_host_desktop")):
        raise HTTPException(403, "Only the Linux host desktop can deny device pairing.")
    updated = deny_device(device_id)
    if not updated:
        raise HTTPException(404, "Device not found.")
    return {"device": updated}


@router.post("/devices/{device_id}/revoke")
async def revoke_pairing(device_id: str) -> dict[str, Any]:
    updated = revoke_device(device_id)
    if not updated:
        raise HTTPException(404, "Device not found.")
    log_event("system", f"Revoked device session: {updated['name']}", "WARNING")
    return {"device": updated}


@router.get("/dashboard")
async def get_dashboard() -> dict[str, Any]:
    """Consolidated real data payload for all 9 dashboard widgets."""
    console = connection_manager.get_public_config()
    dl_plugins = []
    if connection_manager.status.get("connected"):
        try:
            from backend.services.dashlaunch_service import dashlaunch_service
            dl_plugins = await dashlaunch_service.get_cached_plugins_summary()
        except Exception:
            dl_plugins = []

    lib = game_service.library_summary()
    storage = storage_service.get_cached_summary()
    transfers = transfer_engine.list_transfers(limit=12)
    trf_summary = transfer_engine.summary()
    qi = quickinstall_service.status()
    speed_hist = speedtest_service.history(limit=8)
    recent_logs = query_logs(limit=10)
    layout = db.get_setting("dashboard", {"widgets": config.DEFAULT_DASHBOARD_WIDGETS})

    return {
        "console": console,
        "connection": connection_manager.status,
        "storage": storage,
        "library": lib,
        "transfers": {"summary": trf_summary, "recent": transfers},
        "recent_logs": recent_logs,
        "quickinstall": qi,
        "system_info": connection_manager.status.get("system_info") or {},
        "dashlaunch_plugins": dl_plugins,
        "network": {
            "latest_speedtest": speed_hist[0] if speed_hist else None,
            "history": speed_hist,
            "ftpdll_latency_ms": connection_manager.status["ftpdll"].get("latency_ms"),
            "aurora_latency_ms": connection_manager.status["aurora_ftp"].get("latency_ms"),
        },
        "recent_games": lib["recent_games"],
        "sync": sync_service.state,
        "widgets": layout.get("widgets", config.DEFAULT_DASHBOARD_WIDGETS),
        "unread_notifications": unread_count(),
        "online_clients": len(event_bus.get_clients()),
    }


@router.put("/dashboard/layout")
async def save_dashboard_layout(request: Request) -> dict[str, Any]:
    body = await request.json()
    widgets = body.get("widgets", [])
    db.set_setting("dashboard", {"widgets": widgets})
    event_bus.emit_threadsafe("dashboard_layout_updated", {"widgets": widgets})
    return {"ok": True, "widgets": widgets}


@router.get("/theme")
async def get_theme() -> dict[str, Any]:
    theme = db.get_setting("theme", config.DEFAULT_THEME)
    palette = generate_m3_palette(
        theme.get("seed_color", "#6750A4"),
        theme.get("mode", "dark"),
        theme.get("variant", "tonal_spot"),
    )
    return {"theme": theme, "palette": palette}


@router.put("/theme")
async def update_theme(request: Request) -> dict[str, Any]:
    body = await request.json()
    cur = dict(db.get_setting("theme", config.DEFAULT_THEME))
    for k in (
        "mode", "variant", "seed_color", "custom_primary", "custom_secondary",
        "custom_tertiary", "density", "corner_radius", "surface_style",
        "reduced_motion", "active_source", "source_skin_name",
    ):
        if k in body:
            cur[k] = body[k]
    db.set_setting("theme", cur)
    palette = generate_m3_palette(cur["seed_color"], cur["mode"], cur["variant"])
    event_bus.emit_threadsafe("theme_updated", {"theme": cur, "palette": palette})
    return {"theme": cur, "palette": palette}


@router.get("/settings")
async def get_settings() -> dict[str, Any]:
    return {
        "settings": db.get_all_settings(),
        "console": connection_manager.get_public_config(),
        "version": config.APP_VERSION,
        "lan_addresses": config.get_lan_addresses(),
        "data_dir": str(config.DATA_DIR),
        "cache_size_bytes": sum(f.stat().st_size for f in config.CACHE_DIR.rglob("*") if f.is_file()) if config.CACHE_DIR.exists() else 0,
    }


@router.put("/settings")
async def update_settings(request: Request) -> dict[str, Any]:
    body = await request.json()
    for section, value in body.items():
        if section in config.DEFAULT_SETTINGS and isinstance(value, dict):
            existing = db.get_setting(section, {})
            merged = {**existing, **value}
            db.set_setting(section, merged)
    event_bus.emit_threadsafe("settings_updated", {"sections": list(body.keys())})
    log_event("system", f"Updated settings section(s): {', '.join(body.keys())}")
    return {"ok": True, "settings": db.get_all_settings()}


@router.post("/settings/cache/clear")
async def clear_cache() -> dict[str, Any]:
    freed = 0
    for f in config.CACHE_DIR.rglob("*"):
        if f.is_file():
            freed += f.stat().st_size
            f.unlink(missing_ok=True)
    db.execute("UPDATE games SET cover_cache_path = '', bg_cache_path = ''")
    log_event("system", f"Cleared local cache ({freed} bytes)")
    return {"ok": True, "freed_bytes": freed}


@router.get("/settings/export")
async def export_config() -> dict[str, Any]:
    """Export Nexora configuration backup (credentials redacted)."""
    return {
        "app": config.APP_NAME,
        "version": config.APP_VERSION,
        "exported_at": time.time(),
        "settings": db.get_all_settings(),
        "console": redact_value(connection_manager.get_public_config()),
        "bookmarks": db.query("SELECT * FROM bookmarks"),
        "game_categories": db.query("SELECT * FROM game_categories"),
        "repositories": db.query("SELECT * FROM repositories WHERE repo_type = 'custom'"),
    }


@router.post("/settings/import")
async def import_config(request: Request) -> dict[str, Any]:
    payload = await request.json()
    if isinstance(payload.get("settings"), dict):
        for k, v in payload["settings"].items():
            if k in config.DEFAULT_SETTINGS and isinstance(v, dict):
                db.set_setting(k, v)
    log_event("system", "Imported Nexora configuration backup")
    return {"ok": True, "settings": db.get_all_settings()}


@router.post("/sync")
async def trigger_sync() -> dict[str, Any]:
    return await sync_service.run_sync(manual=True)


@router.get("/sync/status")
async def sync_status() -> dict[str, Any]:
    return sync_service.state


@router.get("/notifications")
async def get_notifications(unread_only: bool = False, limit: int = 80) -> dict[str, Any]:
    return {"items": list_notifications(limit=limit, unread_only=unread_only), "unread_count": unread_count()}


@router.post("/notifications/read")
async def read_notifications(request: Request) -> dict[str, Any]:
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    mark_read(body.get("id"))
    return {"ok": True, "unread_count": unread_count()}


@router.get("/logs")
async def get_logs(
    category: str = "all",
    level: str = "all",
    search: str = "",
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    return {"items": query_logs(category=category, level=level, search=search, limit=limit, offset=offset)}


@router.post("/logs/prune")
async def prune_old_logs() -> dict[str, Any]:
    deleted = prune_logs()
    return {"ok": True, "deleted": deleted}


@router.get("/diagnostics/report")
async def diagnostic_report() -> dict[str, Any]:
    return export_diagnostic_report()


@router.post("/diagnostics/export")
async def diagnostic_export_file() -> FileResponse:
    path = save_diagnostic_export()
    return FileResponse(str(path), filename=path.name, media_type="application/json")


@router.get("/troubleshoot")
async def run_troubleshoot() -> dict[str, Any]:
    return await troubleshooter_service.diagnose()
