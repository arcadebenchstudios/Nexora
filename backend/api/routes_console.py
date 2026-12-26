"""Console API routes: FTPDLL manager, FTP file manager, local browser, transfer engine, speed test."""
from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from backend.core import config
from backend.core.database import db
from backend.core.logger import log_event
from backend.protocols.ftp_client import (
    is_protected_flash_path,
    join_remote,
    to_xbox_path,
)
from backend.services.connection_manager import connection_manager
from backend.services.speedtest_service import speedtest_service
from backend.services.transfer_engine import transfer_engine

router = APIRouter(prefix="/api")

BLOCKED_RAW_CMDS = ("DELE", "RMD", "RMDIR", "QUO SHDN")


@router.get("/console/config")
async def get_console_config() -> dict[str, Any]:
    return {"config": connection_manager.get_public_config(), "status": connection_manager.status}


@router.put("/console/config")
async def update_console_config(request: Request) -> dict[str, Any]:
    body = await request.json()
    cfg = connection_manager.update_config(body)
    return {"config": cfg}


@router.post("/console/probe")
async def probe_console() -> dict[str, Any]:
    return await connection_manager.probe_all()


@router.post("/console/simulation")
async def toggle_simulation(request: Request) -> dict[str, Any]:
    body = await request.json()
    enabled = bool(body.get("enabled", False))
    res = connection_manager.enable_simulation(enabled)
    await connection_manager.probe_all()
    if enabled:
        from backend.services.sync_service import sync_service
        asyncio.create_task(sync_service.run_sync(manual=False))
    return res


@router.post("/console/return-to-aurora")
async def return_to_aurora(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return await connection_manager.return_to_aurora_for_ftp(approved=bool(body.get("approved", False)))
    except PermissionError as err:
        raise HTTPException(403, str(err))


@router.post("/console/power")
async def console_power(request: Request) -> dict[str, Any]:
    body = await request.json()
    if not body.get("confirmed"):
        raise HTTPException(400, "Explicit confirmation required for console power actions.")
    action = str(body.get("action", ""))
    method = str(body.get("method", "auto"))
    try:
        return await connection_manager.power_action(action, method)
    except Exception as err:
        raise HTTPException(502, str(err))


@router.post("/ftpdll/raw")
async def ftpdll_raw_command(request: Request) -> dict[str, Any]:
    body = await request.json()
    cmd = str(body.get("command", "")).strip()
    method = str(body.get("method", "ftpdll"))
    allow_risky = bool(body.get("allow_risky", False))
    if not cmd:
        raise HTTPException(400, "Empty FTP command.")
    upper = cmd.upper()
    if any(upper.startswith(b) for b in BLOCKED_RAW_CMDS) and not allow_risky:
        raise HTTPException(400, f"Command '{cmd}' requires explicit risky-command confirmation.")
    def _run() -> str:
        with connection_manager.open_ftp(method) as cli:
            return cli.send_raw(cmd)
    try:
        resp = await asyncio.to_thread(_run)
        log_event("connection", f"Raw FTP ({method.upper()}): {cmd} -> {resp}")
        return {"ok": True, "command": cmd, "response": resp}
    except Exception as err:
        raise HTTPException(502, str(err))


# ---- FTP File Manager ----

@router.get("/files/remote/list")
async def list_remote_files(path: str = "/", method: str = "ftpdll") -> dict[str, Any]:
    def _ls() -> tuple[list[dict[str, Any]], str]:
        with connection_manager.open_ftp(method) as cli:
            entries = cli.list_dir(path)
            return [e.to_dict() for e in entries], cli.cfg.method
    try:
        entries, used = await asyncio.to_thread(_ls)
        norm = to_xbox_path(path)
        return {
            "path": norm,
            "entries": entries,
            "method": used,
            "is_flash_protected": is_protected_flash_path(norm),
        }
    except Exception as err:
        raise HTTPException(502, f"FTP list failed for '{path}': {err}")


@router.get("/files/remote/search")
async def search_remote_files(path: str = "Hdd1:\\", query: str = "", max_depth: int = 3) -> dict[str, Any]:
    q = query.strip().lower()
    if not q:
        return {"results": []}
    def _search() -> list[dict[str, Any]]:
        matches: list[dict[str, Any]] = []
        with connection_manager.open_ftp("ftpdll") as cli:
            def _walk(cur: str, depth: int) -> None:
                if depth > max_depth or len(matches) >= 150:
                    return
                try:
                    entries = cli.list_dir(cur)
                except Exception:
                    return
                for e in entries:
                    if q in e.name.lower():
                        matches.append(e.to_dict())
                    if e.is_dir and len(matches) < 150:
                        _walk(e.path, depth + 1)
            _walk(path, 0)
        return matches
    return {"query": query, "results": await asyncio.to_thread(_search)}


@router.post("/files/remote/mkdir")
async def remote_mkdir(request: Request) -> dict[str, Any]:
    body = await request.json()
    path = str(body.get("path", "")).strip()
    if not path:
        raise HTTPException(400, "Path required")
    def _mk() -> None:
        with connection_manager.open_ftp("ftpdll") as cli:
            cli.makedirs(path)
    try:
        await asyncio.to_thread(_mk)
        log_event("activity", f"Created remote folder: {path}")
        return {"ok": True, "path": to_xbox_path(path)}
    except PermissionError as err:
        raise HTTPException(403, str(err))
    except Exception as err:
        raise HTTPException(502, str(err))


@router.post("/files/remote/create-file")
async def remote_create_file(request: Request) -> dict[str, Any]:
    body = await request.json()
    path = str(body.get("path", "")).strip()
    content = str(body.get("content", "")).encode("utf-8")
    def _wf() -> None:
        with connection_manager.open_ftp("ftpdll") as cli:
            cli.write_bytes(path, content)
    try:
        await asyncio.to_thread(_wf)
        log_event("activity", f"Created remote file: {path}")
        return {"ok": True, "path": to_xbox_path(path)}
    except PermissionError as err:
        raise HTTPException(403, str(err))
    except Exception as err:
        raise HTTPException(502, str(err))


@router.post("/files/remote/rename")
async def remote_rename(request: Request) -> dict[str, Any]:
    body = await request.json()
    old_path = str(body.get("old_path", ""))
    new_path = str(body.get("new_path", ""))
    def _mv() -> None:
        with connection_manager.open_ftp("ftpdll") as cli:
            cli.rename(old_path, new_path)
    try:
        await asyncio.to_thread(_mv)
        log_event("activity", f"Renamed/moved remote: {old_path} -> {new_path}")
        return {"ok": True, "new_path": to_xbox_path(new_path)}
    except PermissionError as err:
        raise HTTPException(403, str(err))
    except Exception as err:
        raise HTTPException(502, str(err))


@router.post("/files/remote/copy")
async def remote_copy(request: Request) -> dict[str, Any]:
    body = await request.json()
    source_path = str(body.get("source_path", ""))
    dest_path = str(body.get("dest_path", ""))
    if is_protected_flash_path(dest_path):
        raise HTTPException(403, "Refusing to copy into protected Flash/SysExt partition.")
    def _cp() -> None:
        with connection_manager.open_ftp("ftpdll") as cli:
            data = cli.read_bytes(source_path)
            cli.write_bytes(dest_path, data)
    try:
        await asyncio.to_thread(_cp)
        log_event("activity", f"Copied remote file: {source_path} -> {dest_path}")
        return {"ok": True, "dest_path": to_xbox_path(dest_path)}
    except Exception as err:
        raise HTTPException(502, str(err))


@router.post("/files/remote/delete")
async def remote_delete(request: Request) -> dict[str, Any]:
    body = await request.json()
    paths = body.get("paths", [])
    if not body.get("confirmed"):
        raise HTTPException(400, "Confirmation required for deletion.")
    deleted = 0
    errors: list[dict[str, str]] = []
    def _del() -> None:
        nonlocal deleted
        with connection_manager.open_ftp("ftpdll") as cli:
            for p in paths:
                try:
                    deleted += cli.delete_tree(p)
                except Exception as err:
                    errors.append({"path": p, "error": str(err)})
    await asyncio.to_thread(_del)
    log_event("activity", f"Deleted {deleted} remote entry/entries", "WARNING", {"paths": paths, "errors": errors})
    return {"ok": len(errors) == 0, "deleted": deleted, "errors": errors}


@router.get("/files/remote/properties")
async def remote_properties(path: str) -> dict[str, Any]:
    def _prop() -> dict[str, Any]:
        with connection_manager.open_ftp("ftpdll") as cli:
            sz = cli.get_size(path)
            if sz is not None:
                return {"path": to_xbox_path(path), "is_dir": False, "size_bytes": sz, "flash_protected": is_protected_flash_path(path)}
            entries = cli.list_dir(path)
            return {
                "path": to_xbox_path(path),
                "is_dir": True,
                "item_count": len(entries),
                "shallow_bytes": sum(e.size for e in entries if not e.is_dir),
                "flash_protected": is_protected_flash_path(path),
            }
    try:
        return await asyncio.to_thread(_prop)
    except Exception as err:
        raise HTTPException(502, str(err))


@router.get("/files/remote/download")
async def remote_download_stream(path: str) -> StreamingResponse:
    def _grab() -> bytes:
        with connection_manager.open_ftp("ftpdll") as cli:
            return cli.read_bytes(path)
    try:
        data = await asyncio.to_thread(_grab)
    except Exception as err:
        raise HTTPException(502, str(err))
    fname = path.replace("\\", "/").split("/")[-1] or "download.bin"
    return StreamingResponse(
        iter([data]),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/files/remote/upload")
async def remote_direct_upload(
    remote_dir: str = Form(...),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    fname = Path(file.filename or "upload.bin").name
    dest = join_remote(remote_dir, fname)
    if is_protected_flash_path(dest):
        raise HTTPException(403, "Refusing to upload to protected Flash/SysExt partition.")
    tmp = config.DOWNLOADS_DIR / f"_up_{secrets.token_hex(4)}_{fname}"
    data = await file.read()
    tmp.write_bytes(data)
    job = transfer_engine.enqueue(
        direction="upload",
        source_path=str(tmp),
        dest_path=dest,
        filename=fname,
        total_bytes=len(data),
        overwrite_policy="overwrite",
        source_module="file_manager_upload",
    )
    return {"ok": True, "transfer": job}


# ---- Local host filesystem browser (for dual-pane file manager on Linux host) ----

@router.get("/files/local/list")
async def list_local_files(path: str = "") -> dict[str, Any]:
    target = Path(path or str(Path.home())).expanduser().resolve()
    if not target.exists() or not target.is_dir():
        raise HTTPException(404, f"Local directory not found: {target}")
    entries: list[dict[str, Any]] = []
    for ch in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        try:
            st = ch.stat()
            entries.append({
                "name": ch.name,
                "path": str(ch),
                "is_dir": ch.is_dir(),
                "size": 0 if ch.is_dir() else st.st_size,
                "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
            })
        except OSError:
            continue
    return {"path": str(target), "parent": str(target.parent) if target.parent != target else str(target), "entries": entries}


# ---- Bookmarks ----

@router.get("/files/bookmarks")
async def list_bookmarks(pane: str = "") -> dict[str, Any]:
    if pane in ("console", "local"):
        rows = db.query("SELECT * FROM bookmarks WHERE pane = ? ORDER BY label ASC", (pane,))
    else:
        rows = db.query("SELECT * FROM bookmarks ORDER BY pane ASC, label ASC")
    return {"bookmarks": rows}


@router.post("/files/bookmarks")
async def add_bookmark(request: Request) -> dict[str, Any]:
    body = await request.json()
    bid = f"bm-{secrets.token_hex(4)}"
    pane = "local" if body.get("pane") == "local" else "console"
    db.execute(
        "INSERT INTO bookmarks (id, pane, label, path, created_at) VALUES (?, ?, ?, ?, ?)",
        (bid, pane, str(body["label"]).strip()[:60], str(body["path"]).strip(), time.time()),
    )
    return {"id": bid, "pane": pane, "label": body["label"], "path": body["path"]}


@router.delete("/files/bookmarks/{bookmark_id}")
async def remove_bookmark(bookmark_id: str) -> dict[str, Any]:
    db.execute("DELETE FROM bookmarks WHERE id = ?", (bookmark_id,))
    return {"ok": True}


# ---- Shared Transfer Engine ----

@router.get("/transfers")
async def get_transfers(direction: str = "", status: str = "all", limit: int = 150) -> dict[str, Any]:
    return {
        "summary": transfer_engine.summary(),
        "items": transfer_engine.list_transfers(direction=direction or None, status=status, limit=limit),
    }


@router.post("/transfers/enqueue")
async def enqueue_transfer(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        item = transfer_engine.enqueue(
            direction=body["direction"],
            source_path=body["source_path"],
            dest_path=body["dest_path"],
            filename=body.get("filename"),
            total_bytes=body.get("total_bytes"),
            method=body.get("method", "auto"),
            overwrite_policy=body.get("overwrite_policy"),
            source_module=body.get("source_module", "file_manager"),
        )
        return {"ok": True, "transfer": item}
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/transfers/{transfer_id}/pause")
async def pause_transfer(transfer_id: str) -> dict[str, Any]:
    row = transfer_engine.pause(transfer_id)
    if not row:
        raise HTTPException(404, "Transfer not found")
    return {"transfer": row}


@router.post("/transfers/{transfer_id}/resume")
async def resume_transfer(transfer_id: str) -> dict[str, Any]:
    row = transfer_engine.resume(transfer_id)
    if not row:
        raise HTTPException(404, "Transfer not found")
    return {"transfer": row}


@router.post("/transfers/{transfer_id}/cancel")
async def cancel_transfer(transfer_id: str) -> dict[str, Any]:
    row = transfer_engine.cancel(transfer_id)
    if not row:
        raise HTTPException(404, "Transfer not found")
    return {"transfer": row}


@router.post("/transfers/clear-history")
async def clear_transfer_history() -> dict[str, Any]:
    return {"ok": True, "deleted": transfer_engine.clear_history()}


# ---- FTP Speed Test ----

@router.get("/speedtest/history")
async def get_speedtest_history() -> dict[str, Any]:
    return {"running": speedtest_service.is_running, "history": speedtest_service.history()}


@router.post("/speedtest/run")
async def run_speedtest(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        res = await speedtest_service.run_test(
            size_mb=int(body.get("size_mb", 4)),
            device=str(body.get("device", "Hdd1:")),
            method=str(body.get("method", "ftpdll")),
            include_download=bool(body.get("include_download", True)),
        )
        return res
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/speedtest/cancel")
async def cancel_speedtest() -> dict[str, Any]:
    speedtest_service.cancel()
    return {"ok": True}
