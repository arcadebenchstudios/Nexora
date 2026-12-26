"""Feature API routes: Games, Quickinstall, Storage, Assets, Skins, DashLaunch, Repositories, Organizer."""
from __future__ import annotations

import asyncio
import json
import secrets
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from backend.core import config
from backend.core.database import db
from backend.services.asset_service import asset_service
from backend.services.connection_manager import connection_manager
from backend.services.dashlaunch_service import dashlaunch_service
from backend.services.game_service import game_service
from backend.services.organizer_service import organizer_service
from backend.services.quickinstall_service import quickinstall_service
from backend.services.repo_service import repo_service
from backend.services.skin_service import generate_m3_palette, skin_service
from backend.services.storage_service import storage_service

router = APIRouter(prefix="/api")


# ---- Game Manager ----

@router.get("/games")
async def list_games(
    search: str = "",
    category: str = "",
    favorite_only: bool = False,
    drive: str = "",
    health: str = "",
    sort: str = "name",
    order: str = "asc",
) -> dict[str, Any]:
    games = game_service.list_games(
        search=search, category=category, favorite_only=favorite_only,
        drive=drive, health=health, sort=sort, order=order,
    )
    return {
        "games": games,
        "categories": game_service.list_categories(),
        "duplicates": game_service.detect_duplicates(),
        "summary": game_service.library_summary(),
    }


@router.get("/games/{game_id}")
async def get_game(game_id: str) -> dict[str, Any]:
    g = game_service.get_game(game_id)
    if not g:
        raise HTTPException(404, "Game not found")
    return {"game": g}


@router.put("/games/{game_id}")
async def update_game(game_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    g = game_service.update_game(game_id, body)
    if not g:
        raise HTTPException(404, "Game not found")
    return {"game": g}


@router.post("/games/sync")
async def sync_games() -> dict[str, Any]:
    try:
        return await game_service.sync_library()
    except Exception as err:
        raise HTTPException(502, str(err))


@router.post("/games/bulk")
async def bulk_games(request: Request) -> dict[str, Any]:
    body = await request.json()
    ids = body.get("game_ids", [])
    action = str(body.get("action", ""))
    if action == "uninstall":
        if not body.get("confirmed"):
            raise HTTPException(400, "Confirmation required for bulk uninstall.")
        results = []
        for gid in ids:
            try:
                results.append({"id": gid, **(await game_service.uninstall_game(gid, confirm_protected=bool(body.get("confirm_protected", False))))})
            except Exception as err:
                results.append({"id": gid, "ok": False, "error": str(err)})
        await storage_service.analyze_device()
        return {"results": results}
    return game_service.bulk_update(ids, action, body.get("value"))


@router.post("/games/{game_id}/launch")
async def launch_game(game_id: str, request: Request) -> dict[str, Any]:
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    try:
        return await game_service.launch_game(game_id, allow_ftpdll_fallback=bool(body.get("allow_ftpdll_fallback", False)))
    except Exception as err:
        raise HTTPException(502, str(err))


@router.delete("/games/{game_id}")
async def uninstall_game(game_id: str, confirmed: bool = False, confirm_protected: bool = False) -> dict[str, Any]:
    if not confirmed:
        raise HTTPException(400, "Explicit confirmation required to uninstall a game.")
    try:
        res = await game_service.uninstall_game(game_id, confirm_protected=confirm_protected)
        return res
    except PermissionError as err:
        raise HTTPException(403, str(err))
    except Exception as err:
        raise HTTPException(502, str(err))


@router.get("/games/{game_id}/image/{kind}")
async def get_game_image(game_id: str, kind: str) -> FileResponse:
    p = await game_service.ensure_game_image(game_id, kind)
    if not p or not p.is_file():
        raise HTTPException(404, "Image not available")
    return FileResponse(str(p), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@router.post("/games/{game_id}/art/{slot}")
async def upload_game_art(game_id: str, slot: str, file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    try:
        return await game_service.set_game_art(game_id, slot, data)
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/games/categories")
async def create_category(request: Request) -> dict[str, Any]:
    body = await request.json()
    return game_service.add_category(str(body.get("name", "")), str(body.get("color", "#6750A4")))


@router.delete("/games/categories/{category_id}")
async def delete_category(category_id: str) -> dict[str, Any]:
    game_service.delete_category(category_id)
    return {"ok": True}


# ---- Quickinstall ----

@router.get("/quickinstall/status")
async def qi_status() -> dict[str, Any]:
    return {
        "status": quickinstall_service.status(),
        "settings": db.get_setting("quickinstall", {}),
        "jobs": quickinstall_service.list_jobs(100),
    }


@router.post("/quickinstall/process-path")
async def qi_process_path(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        job = await quickinstall_service.enqueue_archive(
            body["path"],
            origin="manual_upload",
            override_target=body.get("target_path"),
        )
        return {"ok": True, "job": job}
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/quickinstall/upload-zip")
async def qi_upload_zip(file: UploadFile = File(...)) -> dict[str, Any]:
    fname = Path(file.filename or "game.zip").name
    if Path(fname).suffix.lower() not in (".zip", ".rar", ".7z"):
        raise HTTPException(400, "Only .zip, .rar, and .7z game archives are accepted.")
    dest = config.QUICKINSTALL_WATCH_DIR / fname
    data = await file.read()
    dest.write_bytes(data)
    job = await quickinstall_service.enqueue_archive(dest, origin="manual_upload")
    return {"ok": True, "job": job}


@router.post("/quickinstall/upload-xex")
async def qi_upload_xex(kind: str = Form("plugin"), file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    try:
        job = await quickinstall_service.install_small_xex(file.filename or "app.xex", data, kind=kind, origin="android_upload")
        return {"ok": True, "job": job}
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/quickinstall/jobs/{job_id}/retry")
async def qi_retry(job_id: str) -> dict[str, Any]:
    asyncio.create_task(quickinstall_service.process_job(job_id))
    return {"ok": True, "job_id": job_id}


@router.post("/quickinstall/jobs/{job_id}/resend-cover")
async def qi_resend_cover(job_id: str) -> dict[str, Any]:
    try:
        return await quickinstall_service.resend_cover(job_id)
    except FileNotFoundError as err:
        raise HTTPException(404, str(err))
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/quickinstall/jobs/{job_id}/password")
async def qi_submit_password(job_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    password = str(body.get("password", ""))
    try:
        job = quickinstall_service.submit_password(job_id, password)
        return {"ok": True, "job": job}
    except FileNotFoundError as err:
        raise HTTPException(404, str(err))
    except Exception as err:
        raise HTTPException(400, str(err))


@router.delete("/quickinstall/jobs/{job_id}/staging")
async def qi_cleanup_staging(job_id: str) -> dict[str, Any]:
    job = quickinstall_service.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    sdir = Path(job["staging_dir"]) if job.get("staging_dir") else None
    if sdir and sdir.exists():
        shutil.rmtree(sdir, ignore_errors=True)
        db.execute("UPDATE quickinstall_jobs SET extracted_deleted=1 WHERE id=?", (job_id,))
    return {"ok": True}


# ---- Storage Manager ----

@router.get("/storage/summary")
async def storage_summary() -> dict[str, Any]:
    return {
        **storage_service.get_cached_summary(),
        "recommendations": storage_service.uninstall_recommendations(),
    }


@router.get("/storage/tree/{device_name}")
async def storage_tree(device_name: str) -> dict[str, Any]:
    return storage_service.get_device_tree(device_name)


@router.post("/storage/analyze")
async def analyze_storage(request: Request) -> dict[str, Any]:
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    try:
        res = await storage_service.analyze_device(
            device_name=body.get("device_name"),
            max_depth=max(1, min(6, int(body.get("max_depth", 4)))),
        )
        return {**res, "recommendations": storage_service.uninstall_recommendations()}
    except Exception as err:
        raise HTTPException(502, str(err))


@router.post("/storage/move")
async def move_storage_item(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return await storage_service.move_between_devices(body["source_path"], body["dest_dir"])
    except Exception as err:
        raise HTTPException(502, str(err))


# ---- Aurora Asset Editor ----

@router.get("/assets/list")
async def list_assets() -> dict[str, Any]:
    try:
        items = await asyncio.to_thread(asset_service.list_console_assets)
        return {"assets": items, "backups": asset_service.list_backups()}
    except Exception as err:
        raise HTTPException(502, str(err))


@router.get("/assets/inspect")
async def inspect_asset(remote_path: str) -> dict[str, Any]:
    try:
        return await asset_service.inspect_remote_asset(remote_path)
    except Exception as err:
        raise HTTPException(502, str(err))


@router.post("/assets/inspect-local")
async def inspect_local_asset(file: UploadFile = File(...)) -> dict[str, Any]:
    raw = await file.read()
    try:
        return asset_service.inspect_asset_bytes(raw, include_previews=True)
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/assets/preview-edit")
async def preview_asset_edit(opts: str = Form("{}"), file: UploadFile = File(...)) -> dict[str, Any]:
    raw = await file.read()
    try:
        return asset_service.preview_edit(raw, json.loads(opts or "{}"))
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/assets/replace")
async def replace_asset_slot(
    remote_path: str = Form(...),
    slot: str = Form(...),
    opts: str = Form("{}"),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    raw = await file.read()
    try:
        return await asset_service.replace_slot(remote_path, slot, raw, edit_opts=json.loads(opts or "{}"))
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/assets/clear-slot")
async def clear_asset_slot(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return await asset_service.clear_slot(body["remote_path"], body["slot"])
    except Exception as err:
        raise HTTPException(400, str(err))


@router.get("/assets/export")
async def export_asset_slot(remote_path: str, slot: str = "boxart", fmt: str = "PNG") -> StreamingResponse:
    try:
        data, mime, fname = await asset_service.export_slot(remote_path, slot, fmt)
    except Exception as err:
        raise HTTPException(400, str(err))
    return StreamingResponse(
        iter([data]),
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/assets/restore-backup")
async def restore_asset_backup(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return await asset_service.restore_backup(body["backup_filename"], body["remote_path"])
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/assets/batch-export")
async def batch_export_assets(request: Request) -> dict[str, Any]:
    body = await request.json()
    return await asset_service.batch_resize_export(
        body.get("remote_paths", []),
        str(body.get("slot", "boxart")),
        int(body.get("width", 420)),
        int(body.get("height", 600)),
        str(body.get("fmt", "PNG")),
    )


# ---- Aurora Skin Manager & Material You Extraction ----

@router.get("/skins")
async def list_skins() -> dict[str, Any]:
    backups = skin_service.list_local_backups()
    installed = []
    err = ""
    if connection_manager.status.get("connected"):
        try:
            installed = await skin_service.list_installed()
        except Exception as e:
            err = str(e)
    return {"installed": installed, "backups": backups, "error": err}


@router.post("/skins/install-zip")
async def install_skin_zip(is_update: bool = Form(False), file: UploadFile = File(...)) -> dict[str, Any]:
    orig_name = Path(file.filename or "skin.zip").name
    tmp = config.SKINS_DIR / f"_upload_{secrets.token_hex(4)}_{orig_name}"
    tmp.write_bytes(await file.read())
    try:
        if orig_name.lower().endswith(".xzp"):
            return await skin_service.install_xzp(tmp.read_bytes(), orig_name, is_update=is_update)
        return await skin_service.install_from_zip(tmp, is_update=is_update, original_name=orig_name)
    except Exception as err:
        raise HTTPException(400, str(err))
    finally:
        tmp.unlink(missing_ok=True)


@router.post("/skins/install-xzp")
async def install_skin_xzp(is_update: bool = Form(False), file: UploadFile = File(...)) -> dict[str, Any]:
    orig_name = Path(file.filename or "skin.xzp").name
    raw = await file.read()
    try:
        return await skin_service.install_xzp(raw, orig_name, is_update=is_update)
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/skins/{folder_name}/backup")
async def backup_skin(folder_name: str) -> dict[str, Any]:
    try:
        return await skin_service.backup_skin(folder_name)
    except Exception as err:
        raise HTTPException(502, str(err))


@router.get("/skins/backups/{filename}")
async def download_skin_backup(filename: str) -> FileResponse:
    p = (config.BACKUPS_DIR / "skins" / Path(filename).name).resolve()
    if not p.is_file():
        raise HTTPException(404, "Skin backup not found")
    return FileResponse(str(p), filename=p.name, media_type="application/zip")


@router.post("/skins/restore")
async def restore_skin(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return await skin_service.restore_backup(body["filename"])
    except Exception as err:
        raise HTTPException(400, str(err))


@router.delete("/skins/{folder_name}")
async def uninstall_skin(folder_name: str, confirmed: bool = False) -> dict[str, Any]:
    if not confirmed:
        raise HTTPException(400, "Confirmation required to uninstall a skin.")
    try:
        return await skin_service.uninstall_skin(folder_name)
    except Exception as err:
        raise HTTPException(502, str(err))


@router.post("/skins/extract-palette")
async def extract_skin_palette(request: Request) -> dict[str, Any]:
    body = await request.json()
    target = str(body.get("skin", "")).strip()
    mode = str(body.get("mode", "dark"))
    variant = str(body.get("variant", "tonal_spot"))
    try:
        return await skin_service.extract_skin_colors(target, mode=mode, variant=variant)
    except Exception as err:
        raise HTTPException(400, str(err))


@router.get("/skins/xzp/inspect")
async def inspect_xzp_skin(skin: str) -> dict[str, Any]:
    try:
        return await skin_service.inspect_xzp(skin)
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/skins/xzp/extract")
async def extract_xzp_skin(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return await skin_service.extract_xzp_locally(str(body.get("skin", "")))
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/skins/xzp/inspect-local")
async def inspect_local_xzp(file: UploadFile = File(...)) -> dict[str, Any]:
    from backend.protocols.xzp_archive import XzpArchive
    from backend.services.skin_service import extract_palette_from_images
    raw = await file.read()
    try:
        xzp = XzpArchive(raw)
        summ = xzp.summary()
        summ["entries"] = summ["entries"][:120]
        imgs = [b for _, b in xzp.sample_images(max_images=6)]
        if imgs:
            summ["palette"] = extract_palette_from_images(imgs)
        return summ
    except Exception as err:
        raise HTTPException(400, str(err))


# ---- DashLaunch Manager ----

@router.get("/dashlaunch")
async def get_dashlaunch() -> dict[str, Any]:
    try:
        return await dashlaunch_service.load_config()
    except Exception as err:
        return {
            "error": str(err),
            "backups": dashlaunch_service.list_backups(),
            "catalog": dashlaunch_service.catalog(),
            "plugins": [],
            "settings": {},
            "quick_launch": {},
            "raw": "",
        }


@router.post("/dashlaunch/preview")
async def preview_dashlaunch(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return await dashlaunch_service.preview_updates(body.get("updates", {}))
    except Exception as err:
        raise HTTPException(502, str(err))


@router.put("/dashlaunch")
async def save_dashlaunch(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        res = await dashlaunch_service.save_updates(
            updates=body.get("updates"),
            raw_text=body.get("raw_text"),
            label=str(body.get("label", "")),
        )
        return res
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/dashlaunch/restore/{backup_id}")
async def restore_dashlaunch_backup(backup_id: str) -> dict[str, Any]:
    try:
        return await dashlaunch_service.restore_backup(backup_id)
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/dashlaunch/plugins/upload")
async def upload_dashlaunch_plugin(slot: int = Form(0), file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    try:
        return await dashlaunch_service.upload_plugin(file.filename or "plugin.xex", data, slot=slot or None)
    except Exception as err:
        raise HTTPException(400, str(err))


# ---- Repositories & Homebrew Downloader ----

@router.get("/repositories")
async def list_repos() -> dict[str, Any]:
    return {"repositories": repo_service.list_repositories()}


@router.post("/repositories")
async def add_repo(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return {"repository": repo_service.add_repository(body["name"], body["url"], body.get("description", ""), bool(body.get("trusted", False)))}
    except Exception as err:
        raise HTTPException(400, str(err))


@router.put("/repositories/{repo_id}/toggle")
async def toggle_repo(repo_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    return {"repository": repo_service.toggle_repository(repo_id, bool(body.get("enabled", True)))}


@router.delete("/repositories/{repo_id}")
async def remove_repo(repo_id: str) -> dict[str, Any]:
    try:
        repo_service.remove_repository(repo_id)
        return {"ok": True}
    except PermissionError as err:
        raise HTTPException(403, str(err))


@router.post("/repositories/{repo_id}/refresh")
async def refresh_repo(repo_id: str) -> dict[str, Any]:
    try:
        return await repo_service.refresh_repository(repo_id)
    except Exception as err:
        raise HTTPException(502, str(err))


@router.get("/repositories/items")
async def list_repo_items(search: str = "", category: str = "all", repo_id: str = "all") -> dict[str, Any]:
    return {"items": repo_service.list_items(search=search, category=category, repo_id=repo_id)}


@router.post("/repositories/items/{item_id}/download")
async def download_repo_item(item_id: str, request: Request) -> dict[str, Any]:
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    try:
        return await repo_service.download_item(item_id, acknowledge_warnings=bool(body.get("acknowledge_warnings", False)))
    except Exception as err:
        raise HTTPException(400, str(err))


# ---- Folder Organizer ----

@router.get("/organizer/presets")
async def org_presets() -> dict[str, Any]:
    return {"presets": organizer_service.presets(), "history": organizer_service.history()}


@router.post("/organizer/preview")
async def org_preview(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return await organizer_service.preview(
            scope=str(body.get("scope", "local")),
            target_dir=str(body.get("target_dir", "")),
            rule=str(body.get("rule", "by_extension")),
        )
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/organizer/execute")
async def org_execute(request: Request) -> dict[str, Any]:
    body = await request.json()
    if not body.get("confirmed"):
        raise HTTPException(400, "Confirmation required before moving files.")
    try:
        return await organizer_service.execute(
            scope=str(body.get("scope", "local")),
            target_dir=str(body.get("target_dir", "")),
            rule=str(body.get("rule", "")),
            operations=body.get("operations", []),
        )
    except Exception as err:
        raise HTTPException(400, str(err))


@router.post("/organizer/undo/{history_id}")
async def org_undo(history_id: str) -> dict[str, Any]:
    try:
        return await organizer_service.undo(history_id)
    except Exception as err:
        raise HTTPException(400, str(err))
