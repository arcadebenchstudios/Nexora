"""Aurora Skin Manager and Material You color extraction from skin assets."""
from __future__ import annotations

import asyncio
import base64
import colorsys
import io
import json
import secrets
import shutil
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image

from backend.core import config
from backend.core.database import db
from backend.core.events import event_bus
from backend.core.locks import lock_manager
from backend.core.logger import log_event
from backend.protocols.ftp_client import join_remote, sanitize_fatx_segment
from backend.protocols.xzp_archive import XzpArchive
from backend.services.connection_manager import connection_manager


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(
        max(0, min(255, int(rgb[0]))),
        max(0, min(255, int(rgb[1]))),
        max(0, min(255, int(rgb[2]))),
    )


def _hsl_hex(h: float, s: float, l: float) -> str:
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return _rgb_to_hex((int(round(r * 255)), int(round(g * 255)), int(round(b * 255))))


def generate_m3_palette(seed_hex: str, mode: str = "dark", variant: str = "tonal_spot") -> dict[str, Any]:
    """Generate a cohesive Material You / Material 3 tonal palette from any hex seed color."""
    cleaned = seed_hex.strip().lstrip("#")
    if len(cleaned) != 6:
        cleaned = "6750A4"
    r, g, b = (int(cleaned[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    h, l, s = colorsys.rgb_to_hls(r, g, b)

    if variant == "monochrome":
        p_sat, s_sat, t_sat = 0.0, 0.0, 0.0
    elif variant == "neutral":
        p_sat, s_sat, t_sat = min(0.28, s * 0.4), min(0.18, s * 0.25), min(0.25, s * 0.35)
    elif variant == "vibrant":
        p_sat, s_sat, t_sat = max(0.75, s), max(0.55, s * 0.7), max(0.70, s * 0.9)
    elif variant == "expressive":
        p_sat, s_sat, t_sat = max(0.68, s), max(0.45, s * 0.65), max(0.72, s * 0.85)
    else:  # tonal_spot
        p_sat, s_sat, t_sat = max(0.48, min(0.82, s)), max(0.22, min(0.42, s * 0.5)), max(0.38, min(0.65, s * 0.7))

    sec_h = h + (0.04 if variant == "expressive" else 0.0)
    ter_h = h + (0.33 if variant == "expressive" else 0.14)

    if mode == "light":
        tokens = {
            "primary": _hsl_hex(h, p_sat, 0.40),
            "on_primary": "#FFFFFF",
            "primary_container": _hsl_hex(h, min(0.85, p_sat * 0.9), 0.90),
            "on_primary_container": _hsl_hex(h, p_sat, 0.16),
            "secondary": _hsl_hex(sec_h, s_sat, 0.40),
            "on_secondary": "#FFFFFF",
            "secondary_container": _hsl_hex(sec_h, s_sat, 0.90),
            "on_secondary_container": _hsl_hex(sec_h, s_sat, 0.16),
            "tertiary": _hsl_hex(ter_h, t_sat, 0.38),
            "on_tertiary": "#FFFFFF",
            "tertiary_container": _hsl_hex(ter_h, t_sat, 0.89),
            "on_tertiary_container": _hsl_hex(ter_h, t_sat, 0.16),
            "surface": _hsl_hex(h, min(0.16, s * 0.2), 0.97),
            "surface_dim": _hsl_hex(h, min(0.16, s * 0.2), 0.90),
            "surface_container_lowest": "#FFFFFF",
            "surface_container_low": _hsl_hex(h, min(0.18, s * 0.22), 0.95),
            "surface_container": _hsl_hex(h, min(0.20, s * 0.25), 0.93),
            "surface_container_high": _hsl_hex(h, min(0.20, s * 0.25), 0.90),
            "surface_container_highest": _hsl_hex(h, min(0.22, s * 0.28), 0.87),
            "on_surface": _hsl_hex(h, 0.12, 0.12),
            "on_surface_variant": _hsl_hex(h, 0.12, 0.32),
            "outline": _hsl_hex(h, 0.10, 0.50),
            "outline_variant": _hsl_hex(h, 0.10, 0.80),
        }
    else:
        tokens = {
            "primary": _hsl_hex(h, min(0.92, p_sat), 0.78),
            "on_primary": _hsl_hex(h, p_sat, 0.18),
            "primary_container": _hsl_hex(h, p_sat, 0.30),
            "on_primary_container": _hsl_hex(h, min(0.92, p_sat), 0.90),
            "secondary": _hsl_hex(sec_h, s_sat, 0.78),
            "on_secondary": _hsl_hex(sec_h, s_sat, 0.20),
            "secondary_container": _hsl_hex(sec_h, s_sat, 0.30),
            "on_secondary_container": _hsl_hex(sec_h, s_sat, 0.90),
            "tertiary": _hsl_hex(ter_h, t_sat, 0.78),
            "on_tertiary": _hsl_hex(ter_h, t_sat, 0.20),
            "tertiary_container": _hsl_hex(ter_h, t_sat, 0.30),
            "on_tertiary_container": _hsl_hex(ter_h, t_sat, 0.90),
            "surface": _hsl_hex(h, min(0.16, s * 0.22), 0.08),
            "surface_dim": _hsl_hex(h, min(0.16, s * 0.22), 0.06),
            "surface_container_lowest": _hsl_hex(h, min(0.14, s * 0.20), 0.05),
            "surface_container_low": _hsl_hex(h, min(0.16, s * 0.22), 0.10),
            "surface_container": _hsl_hex(h, min(0.16, s * 0.22), 0.13),
            "surface_container_high": _hsl_hex(h, min(0.18, s * 0.24), 0.16),
            "surface_container_highest": _hsl_hex(h, min(0.18, s * 0.24), 0.21),
            "on_surface": _hsl_hex(h, 0.10, 0.91),
            "on_surface_variant": _hsl_hex(h, 0.10, 0.76),
            "outline": _hsl_hex(h, 0.10, 0.56),
            "outline_variant": _hsl_hex(h, 0.10, 0.28),
        }
    return {"seed_color": f"#{cleaned.upper()}", "mode": mode, "variant": variant, "tokens": tokens}


def extract_palette_from_images(image_blobs: list[bytes], *, mode: str = "dark", variant: str = "tonal_spot") -> dict[str, Any]:
    """Extract representative saturated accent colors from Aurora skin image assets."""
    swatches: list[tuple[float, tuple[int, int, int]]] = []
    for blob in image_blobs:
        try:
            with Image.open(io.BytesIO(blob)) as im:
                rgb = im.convert("RGB")
                rgb.thumbnail((128, 128), Image.Resampling.BILINEAR)
                quant = rgb.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
                pal = quant.getpalette() or []
                counts = quant.getcolors() or []
                total_px = sum(c for c, _ in counts) or 1
                for count, idx in counts:
                    r, g, b = pal[idx * 3 : idx * 3 + 3]
                    h, l, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
                    # Favor vivid, well-lit swatches over muddy greys/blacks/whites
                    weight = (count / total_px) * (0.05 + (s ** 1.4) * 3.2) * (1.0 - abs(l - 0.52) * 1.55)
                    swatches.append((weight, (r, g, b)))
        except Exception:
            continue

    swatches.sort(key=lambda x: x[0], reverse=True)
    unique_hex: list[str] = []
    for _, rgb in swatches:
        hx = _rgb_to_hex(rgb)
        if hx not in unique_hex:
            # Avoid near-duplicates
            too_close = False
            for ex in unique_hex:
                er, eg, eb = int(ex[1:3], 16), int(ex[3:5], 16), int(ex[5:7], 16)
                if abs(rgb[0] - er) + abs(rgb[1] - eg) + abs(rgb[2] - eb) < 42:
                    too_close = True
                    break
            if not too_close:
                unique_hex.append(hx)
        if len(unique_hex) >= 6:
            break

    seed = unique_hex[0] if unique_hex else "#6750A4"
    return {
        "extracted_colors": unique_hex or [seed],
        "seed_color": seed,
        "preview_dark": generate_m3_palette(seed, "dark", variant),
        "preview_light": generate_m3_palette(seed, "light", variant),
    }


def _parse_skin_xml(data: bytes) -> dict[str, str]:
    try:
        root = ET.fromstring(data.decode("utf-8", errors="replace"))
        return {
            "name": root.attrib.get("name", ""),
            "version": root.attrib.get("version", ""),
            "author": root.attrib.get("author", ""),
        }
    except Exception:
        return {}


class SkinService:
    """Manages Aurora skins (browse, validate, install, update, backup, restore, export, color extract)."""

    def _skins_root(self) -> str:
        aurora_dir = (
            connection_manager.status.get("detected_aurora_dir")
            or db.get_setting("storage", {}).get("aurora_dir", "Hdd1:\\Aurora")
        ).rstrip("\\/")
        return f"{aurora_dir}\\Skins"

    async def list_installed(self) -> list[dict[str, Any]]:
        sroot = self._skins_root()

        def _scan() -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            method = "aurora_ftp" if connection_manager.status["aurora_ftp"]["available"] else "ftpdll"
            with connection_manager.open_ftp(method) as cli:
                try:
                    entries = cli.list_dir(sroot)
                except Exception:
                    return []
                for e in entries:
                    if not (e.is_dir or e.name.lower().endswith((".xzp", ".zip"))):
                        continue
                    meta = {"name": e.name, "version": "", "author": ""}
                    preview_b64 = ""
                    if e.is_dir:
                        try:
                            children = cli.list_dir(e.path)
                            names = {c.name.lower(): c for c in children}
                            if "skin.xml" in names:
                                parsed = _parse_skin_xml(cli.read_bytes(names["skin.xml"].path, max_bytes=32768))
                                meta.update({k: v for k, v in parsed.items() if v})
                            for prev_key in ("preview.png", "preview.jpg", "background.png", "bg.png"):
                                if prev_key in names:
                                    blob = cli.read_bytes(names[prev_key].path)
                                    with Image.open(io.BytesIO(blob)) as im:
                                        im.thumbnail((420, 240), Image.Resampling.LANCZOS)
                                        buf = io.BytesIO()
                                        im.convert("RGB").save(buf, format="PNG")
                                        preview_b64 = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                                    break
                        except Exception:
                            pass
                    elif e.name.lower().endswith(".xzp"):
                        # Inspect XUIZ (.xzp) archive preview read-only without extracting or altering the file
                        try:
                            raw_xzp = cli.read_bytes(e.path, max_bytes=12 * 1024 * 1024)
                            xzp = XzpArchive(raw_xzp)
                            meta["xzp_entry_count"] = len(xzp.entries)
                            for sname, sblob in xzp.sample_images(max_images=2):
                                if "preview" in sname.lower() or not preview_b64:
                                    with Image.open(io.BytesIO(sblob)) as im:
                                        im.thumbnail((420, 240), Image.Resampling.LANCZOS)
                                        buf = io.BytesIO()
                                        im.convert("RGB").save(buf, format="PNG")
                                        preview_b64 = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                                    if "preview" in sname.lower():
                                        break
                        except Exception as err:
                            meta["xzp_error"] = str(err)
                    found.append(
                        {
                            "name": meta["name"] or e.name,
                            "folder_name": e.name,
                            "version": meta["version"],
                            "author": meta["author"],
                            "remote_path": e.path,
                            "is_archive": not e.is_dir,
                            "is_xzp": e.name.lower().endswith(".xzp"),
                            "entry_count": meta.get("xzp_entry_count"),
                            "xzp_error": meta.get("xzp_error", ""),
                            "size_bytes": e.size,
                            "preview_data_url": preview_b64,
                        }
                    )
            return found

        return await asyncio.to_thread(_scan)

    def list_local_backups(self) -> list[dict[str, Any]]:
        bdir = config.BACKUPS_DIR / "skins"
        if not bdir.exists():
            return []
        zips = sorted(bdir.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [
            {
                "filename": p.name,
                "path": str(p),
                "size_bytes": p.stat().st_size,
                "created_at": p.stat().st_mtime,
            }
            for p in zips[:60]
        ]

    @staticmethod
    def validate_skin_zip(zip_path: Path) -> dict[str, Any]:
        if not zipfile.is_zipfile(zip_path):
            return {"valid": False, "error": "File is not a valid ZIP archive."}
        with zipfile.ZipFile(zip_path, "r") as zf:
            bad = zf.testzip()
            if bad:
                return {"valid": False, "error": f"Corrupt file in skin archive: {bad}"}
            names = zf.namelist()
            if not names:
                return {"valid": False, "error": "Skin archive is empty."}
            for n in names:
                if n.startswith(("/", "\\")) or ".." in Path(n.replace("\\", "/")).parts:
                    return {"valid": False, "error": f"Unsafe path in skin archive: {n}"}
            has_skin_marker = any(
                n.lower().endswith(("skin.xml", ".xzp", ".xui", ".xur", "background.png", "preview.png"))
                for n in names
            )
            if not has_skin_marker:
                return {
                    "valid": False,
                    "error": "Archive does not appear to contain Aurora skin assets (skin.xml, .xzp, .xui, or preview images).",
                }
            meta = {"name": zip_path.stem, "version": "", "author": ""}
            for n in names:
                if n.lower().endswith("skin.xml"):
                    parsed = _parse_skin_xml(zf.read(n))
                    meta.update({k: v for k, v in parsed.items() if v})
                    break
            return {"valid": True, "entry_count": len(names), **meta}

    async def extract_skin_colors(self, skin_folder_or_path: str, *, mode: str = "dark", variant: str = "tonal_spot") -> dict[str, Any]:
        """Read installed Aurora skin image assets from console and generate a Material You palette."""
        target = skin_folder_or_path if ":" in skin_folder_or_path else join_remote(self._skins_root(), skin_folder_or_path)

        def _fetch_images() -> list[bytes]:
            blobs: list[bytes] = []
            method = "aurora_ftp" if connection_manager.status["aurora_ftp"]["available"] else "ftpdll"
            with connection_manager.open_ftp(method) as cli:
                if target.lower().endswith(".xzp"):
                    raw_xzp = cli.read_bytes(target, max_bytes=32 * 1024 * 1024)
                    xzp = XzpArchive(raw_xzp)
                    return [blob for _, blob in xzp.sample_images(max_images=8)]
                entries = cli.list_dir(target)
                for e in entries:
                    if not e.is_dir and e.name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                        try:
                            blobs.append(cli.read_bytes(e.path, max_bytes=2 * 1024 * 1024))
                        except Exception:
                            pass
                        if len(blobs) >= 4:
                            break
                if not blobs:
                    # Look one folder deeper (e.g. Media/Textures/)
                    for e in entries:
                        if e.is_dir:
                            try:
                                for sub in cli.list_dir(e.path):
                                    if not sub.is_dir and sub.name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                                        blobs.append(cli.read_bytes(sub.path, max_bytes=2 * 1024 * 1024))
                                        if len(blobs) >= 4:
                                            break
                            except Exception:
                                pass
                            if len(blobs) >= 4:
                                break
            return blobs

        blobs = await asyncio.to_thread(_fetch_images)
        if not blobs:
            raise ValueError(f"No readable PNG/JPG textures found in Aurora skin '{skin_folder_or_path}'.")
        res = extract_palette_from_images(blobs, mode=mode, variant=variant)
        res["skin_name"] = Path(target.replace("\\", "/")).name
        res["images_sampled"] = len(blobs)
        return res

    async def inspect_xzp(self, skin_name_or_path: str) -> dict[str, Any]:
        target = skin_name_or_path if ":" in skin_name_or_path else join_remote(self._skins_root(), skin_name_or_path)
        def _fetch() -> dict[str, Any]:
            with connection_manager.open_ftp("ftpdll") as cli:
                raw = cli.read_bytes(target, max_bytes=32 * 1024 * 1024)
            xzp = XzpArchive(raw)
            summ = xzp.summary()
            summ["remote_path"] = target
            summ["entries"] = summ["entries"][:120]
            return summ
        return await asyncio.to_thread(_fetch)

    async def extract_xzp_locally(self, skin_name_or_path: str) -> dict[str, Any]:
        """Download and extract an Aurora .xzp archive locally while preserving the original archive."""
        target = skin_name_or_path if ":" in skin_name_or_path else join_remote(self._skins_root(), skin_name_or_path)
        stem = Path(target.replace("\\", "/")).stem
        dest = config.SKINS_DIR / "extracted" / stem
        def _run() -> dict[str, Any]:
            with connection_manager.open_ftp("ftpdll") as cli:
                raw = cli.read_bytes(target, max_bytes=32 * 1024 * 1024)
            arch_copy = config.SKINS_DIR / f"{stem}.xzp"
            arch_copy.parent.mkdir(parents=True, exist_ok=True)
            arch_copy.write_bytes(raw)
            xzp = XzpArchive(raw)
            files = xzp.extract_all(dest)
            return {
                "ok": True,
                "archive_preserved_at": str(arch_copy),
                "extracted_dir": str(dest),
                "extracted_count": len(files),
            }
        return await asyncio.to_thread(_run)

    async def backup_skin(self, folder_name: str) -> dict[str, Any]:
        remote_target = join_remote(self._skins_root(), folder_name)
        bdir = config.BACKUPS_DIR / "skins"
        bdir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        safe = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in Path(folder_name).stem)
        out_zip = bdir / f"{safe}_{ts}.zip"

        def _zip_remote() -> int:
            count = 0
            with connection_manager.open_ftp("ftpdll") as cli, zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
                if folder_name.lower().endswith(".xzp"):
                    zf.writestr(folder_name, cli.read_bytes(remote_target))
                    return 1
                def _walk(rdir: str, rel_prefix: str) -> None:
                    nonlocal count
                    for e in cli.list_dir(rdir):
                        rel = f"{rel_prefix}/{e.name}".lstrip("/")
                        if e.is_dir:
                            _walk(e.path, rel)
                        else:
                            zf.writestr(f"{folder_name}/{rel}", cli.read_bytes(e.path))
                            count += 1
                _walk(remote_target, "")
            return count

        file_count = await asyncio.to_thread(_zip_remote)
        log_event("activity", f"Backed up Aurora skin '{folder_name}' ({file_count} files) -> {out_zip.name}")
        return {"ok": True, "filename": out_zip.name, "path": str(out_zip), "file_count": file_count, "size_bytes": out_zip.stat().st_size}

    async def install_xzp(self, raw_bytes: bytes, filename: str, *, is_update: bool = False) -> dict[str, Any]:
        """Validate and install a standalone Aurora .xzp skin directly into Aurora\\Skins\\<name>.xzp."""
        xzp = XzpArchive(raw_bytes)
        raw_name = Path(filename or "skin.xzp").name
        if not raw_name.lower().endswith(".xzp"):
            raw_name += ".xzp"
        safe_name = sanitize_fatx_segment(raw_name)
        if not safe_name.lower().endswith(".xzp"):
            safe_name = sanitize_fatx_segment(f"{Path(safe_name).stem}.xzp")
        sroot = self._skins_root()
        target_file = join_remote(sroot, safe_name)

        async with lock_manager.acquire(target_file, f"Install XZP skin {safe_name}"):
            backup_info = None
            if is_update:
                try:
                    backup_info = await self.backup_skin(safe_name)
                except Exception:
                    pass
            try:
                def _upload() -> int:
                    with connection_manager.open_ftp("ftpdll") as cli:
                        cli.makedirs(sroot)
                        cli.write_bytes(target_file, raw_bytes)
                        rsize = cli.get_size(target_file)
                        if rsize is not None and rsize != len(raw_bytes):
                            raise IOError(f"Size mismatch for {safe_name}: local {len(raw_bytes)} B vs console {rsize} B")
                        return len(raw_bytes)

                written = await asyncio.to_thread(_upload)
                log_event("activity", f"Installed Aurora XZP skin '{safe_name}' ({written} bytes, {len(xzp.entries)} entries) -> {target_file}")
                event_bus.emit_threadsafe("skins_updated", {"name": safe_name})
                return {
                    "ok": True,
                    "name": safe_name,
                    "uploaded_files": 1,
                    "entry_count": len(xzp.entries),
                    "remote_path": target_file,
                    "backup": backup_info,
                }
            except Exception as err:
                if is_update and backup_info:
                    try:
                        await self.restore_backup(backup_info["filename"])
                    except Exception:
                        pass
                raise RuntimeError(f"XZP skin installation failed: {err}") from err

    async def install_from_zip(
        self,
        zip_path: Path,
        *,
        is_update: bool = False,
        original_name: str | None = None,
    ) -> dict[str, Any]:
        check = self.validate_skin_zip(zip_path)
        if not check["valid"]:
            raise ValueError(check["error"])
        fallback_stem = Path(original_name).stem if original_name else zip_path.stem
        # Strip accidental _upload_<hex>_ temp prefixes if any caller passed a temp file path
        skin_name = check["name"] if (check.get("name") and check["name"] != zip_path.stem) else fallback_stem
        sroot = self._skins_root()
        stage = config.SKINS_DIR / f"_stage_{secrets.token_hex(4)}"

        try:
            stage.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(stage)
            all_files = [f for f in stage.rglob("*") if f.is_file() and not f.name.startswith(".")]
            xzp_files = [f for f in all_files if f.suffix.lower() == ".xzp"]
            has_folder_skin = any(f.name.lower() in ("skin.xml",) or f.suffix.lower() in (".xui", ".xur") for f in all_files)

            # Real Aurora loads .xzp files directly inside Aurora\Skins\, NOT inside a nested subfolder!
            if xzp_files and not has_folder_skin:
                installed_paths: list[str] = []
                last_res: dict[str, Any] = {}
                for xf in xzp_files:
                    last_res = await self.install_xzp(xf.read_bytes(), xf.name, is_update=is_update)
                    installed_paths.append(last_res["remote_path"])
                return {
                    "ok": True,
                    "name": last_res.get("name", skin_name),
                    "uploaded_files": len(installed_paths),
                    "remote_path": installed_paths[0],
                    "installed_paths": installed_paths,
                    "backup": last_res.get("backup"),
                }

            safe_folder = sanitize_fatx_segment(skin_name)
            target_dir = join_remote(sroot, safe_folder)
            async with lock_manager.acquire(target_dir, f"Install skin {safe_folder}"):
                backup_info = None
                if is_update:
                    try:
                        backup_info = await self.backup_skin(safe_folder)
                    except Exception:
                        pass
                try:
                    top = [e for e in stage.iterdir() if not e.name.startswith(".")]
                    src_root = top[0] if (len(top) == 1 and top[0].is_dir()) else stage

                    def _upload() -> int:
                        files = [f for f in src_root.rglob("*") if f.is_file()]
                        with connection_manager.open_ftp("ftpdll") as cli:
                            cli.makedirs(target_dir)
                            for lf in files:
                                rel = lf.relative_to(src_root).as_posix()
                                rp = join_remote(target_dir, rel)
                                cli.upload_file(lf, rp)
                            return len(files)

                    uploaded = await asyncio.to_thread(_upload)
                    log_event("activity", f"Installed Aurora skin '{safe_folder}' ({uploaded} files) -> {target_dir}")
                    event_bus.emit_threadsafe("skins_updated", {"name": safe_folder})
                    return {"ok": True, "name": safe_folder, "uploaded_files": uploaded, "remote_path": target_dir, "backup": backup_info}
                except Exception as err:
                    if is_update and backup_info:
                        try:
                            await self.restore_backup(backup_info["filename"])
                        except Exception:
                            pass
                    raise RuntimeError(f"Skin installation failed (existing installation preserved where backed up): {err}") from err
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    async def restore_backup(self, backup_filename: str) -> dict[str, Any]:
        bp = (config.BACKUPS_DIR / "skins" / Path(backup_filename).name).resolve()
        if not bp.is_file():
            raise FileNotFoundError("Skin backup not found")
        return await self.install_from_zip(bp, is_update=False)

    async def uninstall_skin(self, folder_name: str) -> dict[str, Any]:
        target = join_remote(self._skins_root(), folder_name)
        async with lock_manager.acquire(target, f"Uninstall skin {folder_name}"):
            def _rm() -> int:
                with connection_manager.open_ftp("ftpdll") as cli:
                    if folder_name.lower().endswith(".xzp"):
                        cli.delete_file(target)
                        return 1
                    return cli.delete_tree(target)
            deleted = await asyncio.to_thread(_rm)
            log_event("activity", f"Uninstalled Aurora skin '{folder_name}' ({deleted} entries removed)", "WARNING")
            event_bus.emit_threadsafe("skins_updated", {"removed": folder_name})
            return {"ok": True, "deleted": deleted}


skin_service = SkinService()
