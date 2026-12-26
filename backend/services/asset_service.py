"""Aurora Asset Editor service: browse, inspect, preview, edit, backup-replace, export, batch."""
from __future__ import annotations

import asyncio
import base64
import io
import secrets
import time
from pathlib import Path
from typing import Any

from PIL import Image

from backend.core import config
from backend.core.database import db
from backend.core.locks import lock_manager
from backend.core.logger import log_event
from backend.protocols.aurora_asset import (
    ASSET_NAME_TO_INDEX,
    ASSET_TYPE_NAMES,
    RECOMMENDED_DIMENSIONS,
    AuroraAssetFile,
    image_to_bytes,
    transform_image,
)
from backend.services.connection_manager import connection_manager


def _safe_b64_png(img: Image.Image) -> str:
    return "data:image/png;base64," + base64.b64encode(image_to_bytes(img, "PNG")).decode("ascii")


def _backup_asset(label: str, data: bytes) -> Path:
    bdir = config.BACKUPS_DIR / "assets"
    bdir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    safe = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in label)
    path = bdir / f"{safe}_{ts}.asset"
    path.write_bytes(data)
    return path


class AssetService:
    """Comprehensive recreation of Aurora Asset Editor user-facing capabilities."""

    def list_console_assets(self) -> list[dict[str, Any]]:
        storage_cfg = db.get_setting("storage", {})
        aurora_dir = (connection_manager.status.get("detected_aurora_dir") or storage_cfg.get("aurora_dir", "Hdd1:\\Aurora")).rstrip("\\/")
        games_by_tid = {
            (g.get("title_id") or "").upper(): g["name"]
            for g in db.query("SELECT title_id, name FROM games WHERE title_id != ''")
        }
        gd_root = f"{aurora_dir}\\Data\\GameData"
        results: list[dict[str, Any]] = []
        with connection_manager.open_ftp("ftpdll") as cli:
            try:
                folders = sorted(
                    cli.list_dir(gd_root),
                    key=lambda f: ("_" not in f.name, f.name.lower()),
                )
            except Exception:
                return []
            for f in folders:
                if not f.is_dir:
                    continue
                # Real Aurora uses GameData/{TitleID}_{ContentIdHex}/ while older setups use {TitleID}/
                tid = f.name.split("_", 1)[0].upper()
                try:
                    files = cli.list_dir(f.path)
                except Exception:
                    continue
                for af in files:
                    if not af.is_dir and af.name.lower().endswith(".asset"):
                        results.append(
                            {
                                "title_id": tid,
                                "folder_name": f.name,
                                "game_name": games_by_tid.get(tid, f"Title {tid}"),
                                "filename": af.name,
                                "remote_path": af.path,
                                "size_bytes": af.size,
                            }
                        )
        results.sort(key=lambda x: (x["game_name"].lower(), x["filename"].lower()))
        return results

    def inspect_asset_bytes(self, data: bytes, *, include_previews: bool = True) -> dict[str, Any]:
        af = AuroraAssetFile.from_bytes(data)
        summary = af.summary()
        summary["recommended_dimensions"] = {k: list(v) for k, v in RECOMMENDED_DIMENSIONS.items()}
        summary["total_file_bytes"] = len(data)
        if include_previews:
            for entry_info in summary["entries"]:
                if entry_info.get("present"):
                    img = af.get_image(entry_info["index"])
                    if img is not None:
                        prev = img.copy()
                        prev.thumbnail((640, 640), Image.Resampling.LANCZOS)
                        entry_info["preview_data_url"] = _safe_b64_png(prev)
        return summary

    async def inspect_remote_asset(self, remote_path: str) -> dict[str, Any]:
        def _fetch() -> bytes:
            with connection_manager.open_ftp("ftpdll") as cli:
                return cli.read_bytes(remote_path)

        raw = await asyncio.to_thread(_fetch)
        info = self.inspect_asset_bytes(raw, include_previews=True)
        info["remote_path"] = remote_path
        return info

    async def replace_slot(
        self,
        remote_path: str,
        slot: str,
        image_bytes: bytes,
        *,
        edit_opts: dict[str, Any] | None = None,
        create_new_if_missing: bool = True,
    ) -> dict[str, Any]:
        if slot not in ASSET_NAME_TO_INDEX:
            raise ValueError(f"Unknown Aurora asset slot '{slot}'. Valid slots include icon, banner, boxart, slot, background, screenshot_1..20.")
        opts = edit_opts or {}
        img = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
        # Default to recommended dimensions when user asks for auto_fit
        w = opts.get("width")
        h = opts.get("height")
        if opts.get("use_recommended") and slot in RECOMMENDED_DIMENSIONS:
            w, h = RECOMMENDED_DIMENSIONS[slot]
        edited = transform_image(
            img,
            width=int(w) if w else None,
            height=int(h) if h else None,
            fit_mode=str(opts.get("fit_mode", "cover")),
            brightness=float(opts.get("brightness", 1.0)),
            contrast=float(opts.get("contrast", 1.0)),
            saturation=float(opts.get("saturation", 1.0)),
            rotate_deg=int(opts.get("rotate_deg", 0)),
            flip_h=bool(opts.get("flip_h", False)),
            flip_v=bool(opts.get("flip_v", False)),
        )

        async with lock_manager.acquire(remote_path, f"Asset Editor ({slot})"):
            def _update() -> tuple[str, int]:
                backup_path = ""
                with connection_manager.open_ftp("ftpdll") as cli:
                    try:
                        existing_bytes = cli.read_bytes(remote_path)
                        backup_path = str(_backup_asset(Path(remote_path.replace("\\", "/")).stem, existing_bytes))
                        af = AuroraAssetFile.from_bytes(existing_bytes)
                    except Exception:
                        if not create_new_if_missing:
                            raise
                        af = AuroraAssetFile()
                    af.set_image(slot, edited)
                    out_bytes = af.to_bytes()
                    cli.write_bytes(remote_path, out_bytes)
                    rsize = cli.get_size(remote_path)
                    if rsize is not None and rsize != len(out_bytes):
                        raise IOError(f"Asset upload size mismatch: expected {len(out_bytes)} B, got {rsize} B")
                    return backup_path, len(out_bytes)

            backup_path, new_size = await asyncio.to_thread(_update)
            # Refresh local game cover/bg cache if matching Title ID
            stem = Path(remote_path.replace("\\", "/")).stem
            if stem.upper().startswith("GC") and len(stem) >= 10:
                tid = stem[2:].upper()
                if slot == "boxart":
                    (config.COVERS_DIR / f"{tid}_cover.png").write_bytes(image_to_bytes(edited, "PNG"))
                elif slot == "background":
                    (config.COVERS_DIR / f"{tid}_bg.png").write_bytes(image_to_bytes(edited, "PNG"))
            log_event("activity", f"Replaced Aurora asset slot '{slot}' in {remote_path} ({new_size} B)")
            return {
                "ok": True,
                "remote_path": remote_path,
                "slot": slot,
                "width": edited.width,
                "height": edited.height,
                "new_size_bytes": new_size,
                "backup_path": backup_path,
                "preview_data_url": _safe_b64_png(edited),
            }

    async def clear_slot(self, remote_path: str, slot: str) -> dict[str, Any]:
        if slot not in ASSET_NAME_TO_INDEX:
            raise ValueError(f"Invalid asset slot: {slot}")
        async with lock_manager.acquire(remote_path, f"Asset Clear ({slot})"):
            def _clear() -> str:
                with connection_manager.open_ftp("ftpdll") as cli:
                    raw = cli.read_bytes(remote_path)
                    bpath = str(_backup_asset(Path(remote_path.replace("\\", "/")).stem, raw))
                    af = AuroraAssetFile.from_bytes(raw)
                    af.clear_slot(slot)
                    cli.write_bytes(remote_path, af.to_bytes())
                    return bpath
            bpath = await asyncio.to_thread(_clear)
            log_event("activity", f"Cleared Aurora asset slot '{slot}' in {remote_path}")
            return {"ok": True, "backup_path": bpath}

    async def export_slot(self, remote_path: str, slot: str, fmt: str = "PNG") -> tuple[bytes, str, str]:
        def _fetch() -> bytes:
            with connection_manager.open_ftp("ftpdll") as cli:
                return cli.read_bytes(remote_path)
        raw = await asyncio.to_thread(_fetch)
        if fmt.lower() == "asset":
            name = Path(remote_path.replace("\\", "/")).name
            return raw, "application/octet-stream", name
        af = AuroraAssetFile.from_bytes(raw)
        img = af.get_image(slot)
        if img is None:
            raise FileNotFoundError(f"Slot '{slot}' is empty in {remote_path}")
        ext = fmt.lower().replace("jpeg", "jpg")
        mime = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}.get(ext, "image/png")
        stem = Path(remote_path.replace("\\", "/")).stem
        return image_to_bytes(img, fmt), mime, f"{stem}_{slot}.{ext}"

    def preview_edit(self, image_bytes: bytes, edit_opts: dict[str, Any]) -> dict[str, Any]:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
        slot = edit_opts.get("slot")
        w = edit_opts.get("width")
        h = edit_opts.get("height")
        if edit_opts.get("use_recommended") and slot in RECOMMENDED_DIMENSIONS:
            w, h = RECOMMENDED_DIMENSIONS[slot]
        edited = transform_image(
            img,
            width=int(w) if w else None,
            height=int(h) if h else None,
            fit_mode=str(edit_opts.get("fit_mode", "cover")),
            brightness=float(edit_opts.get("brightness", 1.0)),
            contrast=float(edit_opts.get("contrast", 1.0)),
            saturation=float(edit_opts.get("saturation", 1.0)),
            rotate_deg=int(edit_opts.get("rotate_deg", 0)),
            flip_h=bool(edit_opts.get("flip_h", False)),
            flip_v=bool(edit_opts.get("flip_v", False)),
        )
        return {
            "width": edited.width,
            "height": edited.height,
            "preview_data_url": _safe_b64_png(edited),
        }

    def list_backups(self) -> list[dict[str, Any]]:
        bdir = config.BACKUPS_DIR / "assets"
        if not bdir.exists():
            return []
        files = sorted(bdir.glob("*.asset"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [
            {"filename": p.name, "path": str(p), "size_bytes": p.stat().st_size, "created_at": p.stat().st_mtime}
            for p in files[:50]
        ]

    async def restore_backup(self, backup_filename: str, remote_path: str) -> dict[str, Any]:
        bp = (config.BACKUPS_DIR / "assets" / Path(backup_filename).name).resolve()
        if not bp.is_file():
            raise FileNotFoundError("Backup file not found")
        raw = bp.read_bytes()
        # Verify backup integrity before pushing
        AuroraAssetFile.from_bytes(raw)
        async with lock_manager.acquire(remote_path, "Asset Backup Restore"):
            def _push() -> None:
                with connection_manager.open_ftp("ftpdll") as cli:
                    cli.write_bytes(remote_path, raw)
            await asyncio.to_thread(_push)
        log_event("activity", f"Restored asset backup {bp.name} -> {remote_path}")
        return {"ok": True, "restored_from": bp.name, "remote_path": remote_path}

    async def batch_resize_export(self, remote_paths: list[str], slot: str, width: int, height: int, fmt: str = "PNG") -> dict[str, Any]:
        out_dir = config.EXPORTS_DIR / f"batch_assets_{secrets.token_hex(3)}"
        out_dir.mkdir(parents=True, exist_ok=True)
        exported: list[str] = []
        errors: list[dict[str, str]] = []
        for rp in remote_paths[:40]:
            try:
                def _grab() -> bytes:
                    with connection_manager.open_ftp("ftpdll") as cli:
                        return cli.read_bytes(rp)
                raw = await asyncio.to_thread(_grab)
                af = AuroraAssetFile.from_bytes(raw)
                img = af.get_image(slot)
                if img is None:
                    errors.append({"path": rp, "error": f"Slot '{slot}' missing"})
                    continue
                resized = transform_image(img, width=width, height=height, fit_mode="cover")
                ext = fmt.lower().replace("jpeg", "jpg")
                fname = f"{Path(rp.replace(chr(92), '/')).stem}_{slot}.{ext}"
                (out_dir / fname).write_bytes(image_to_bytes(resized, fmt))
                exported.append(fname)
            except Exception as err:
                errors.append({"path": rp, "error": str(err)})
        return {"output_dir": str(out_dir), "exported": exported, "errors": errors}


asset_service = AssetService()
