"""Quickinstall automation engine: Linux folder watcher + safe ZIP pipeline + Android small uploads."""
from __future__ import annotations

import asyncio
import json
import secrets
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image

from backend.core import config
from backend.core.database import db
from backend.core.events import event_bus
from backend.core.logger import log_event
from backend.protocols.aurora_asset import AuroraAssetFile
from backend.protocols.ftp_client import (
    diagnose_fatx_issues,
    join_remote,
    plan_fatx_relative_paths,
    sanitize_fatx_segment,
    to_xbox_path,
)
from backend.protocols.xex_parser import parse_xex_file
from backend.services.connection_manager import connection_manager
from backend.services.notification_service import notify

ALLOWED_COVER_STEMS = {"cover", "capa"}
ALLOWED_COVER_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
COVER_DIR_NAMES = {"cover", "covers", "capa", "capas", "art", "artwork", "images", "img"}
WRAPPER_LOOSE_EXTS = {
    ".txt", ".nfo", ".url", ".png", ".jpg", ".jpeg", ".webp", ".bmp",
    ".gif", ".mp3", ".wav", ".pdf", ".md", ".ini", ".sfv", ".diz",
}
BOXART_MAX_DIMS = (900, 600)


def _is_god_tree(root: Path) -> bool:
    for p in root.rglob("*"):
        if p.is_dir() and p.name.lower() in ("00007000", "000d0000"):
            return True
    return False


def _resolve_game_root(staging_dir: Path, fallback_name: str) -> tuple[Path, str]:
    """Unwrap ripper wrapper folders safely so only the actual game folder is uploaded.

    Only unwraps when a folder has no direct .xex, exactly one child dir holds default.xex
    (or any .xex), and every other sibling is a cover/art folder or loose promo/info file.
    GOD trees and multi-disc layouts are preserved intact.
    """
    entries = [e for e in staging_dir.iterdir() if not e.name.startswith(".")]
    root = entries[0] if len(entries) == 1 and entries[0].is_dir() else staging_dir
    if not _is_god_tree(root):
        for _ in range(3):
            if any(c.is_file() and c.suffix.lower() == ".xex" for c in root.iterdir()):
                break
            children = [c for c in root.iterdir() if not c.name.startswith(".")]
            subdirs = [c for c in children if c.is_dir()]
            with_default = [d for d in subdirs if any(f.is_file() and f.name.lower() == "default.xex" for f in d.rglob("*"))]
            xex_dirs = with_default or [d for d in subdirs if any(f.is_file() and f.suffix.lower() == ".xex" for f in d.rglob("*"))]
            if len(xex_dirs) != 1:
                break
            chosen = xex_dirs[0]
            siblings = [c for c in children if c != chosen]
            all_benign = all(
                (s.is_dir() and s.name.lower() in COVER_DIR_NAMES)
                or (s.is_file() and s.suffix.lower() in WRAPPER_LOOSE_EXTS)
                for s in siblings
            )
            if not all_benign:
                break
            root = chosen
    raw_name = (root.name if root != staging_dir else fallback_name).strip()
    return root, sanitize_fatx_segment(raw_name)


def _find_cover_file(staging_dir: Path, game_root: Path) -> Path | None:
    """Find a cover/capa image inside game_root, cover subfolders, or outer wrapper folders."""
    def _is_cover(p: Path) -> bool:
        return p.is_file() and p.stem.lower() in ALLOWED_COVER_STEMS and p.suffix.lower() in ALLOWED_COVER_EXTS

    search_dirs: list[Path] = [game_root]
    for d in sorted(game_root.iterdir()):
        if d.is_dir() and d.name.lower() in COVER_DIR_NAMES:
            search_dirs.append(d)
    parent = game_root.parent
    while parent != staging_dir.parent:
        search_dirs.append(parent)
        for d in sorted(parent.iterdir()):
            if d.is_dir() and d.name.lower() in COVER_DIR_NAMES and d not in search_dirs:
                search_dirs.append(d)
        if parent == staging_dir:
            break
        parent = parent.parent

    seen_dirs: set[Path] = set()
    for d in search_dirs:
        if d in seen_dirs or not d.is_dir():
            continue
        seen_dirs.add(d)
        for candidate in sorted(d.iterdir()):
            if _is_cover(candidate):
                return candidate

    # Final fallback: shallowest matching file anywhere under staging_dir
    matches = [p for p in staging_dir.rglob("*") if _is_cover(p)]
    if matches:
        matches.sort(key=lambda p: (len(p.relative_to(staging_dir).parts), p.name.lower()))
        return matches[0]
    return None


def _resolve_aurora_asset_path(cli: Any, title_id: str, slot: str = "boxart") -> tuple[str, str | None]:
    """Detect the real Aurora directory and matching GameData/{TitleID}_*/{GC|BK|GL}{TitleID}.asset path.

    Always prefers Aurora's real `{TitleID}_{ContentIdHex}` folder over any orphaned bare `{TitleID}` folder.
    Returns `(aurora_dir, None)` when real Aurora uses `_`-suffixed folders and has not scanned `title_id` yet,
    so callers avoid creating an orphaned folder that Aurora ignores and that would shadow the real one later.
    """
    aurora_dir = (
        connection_manager.status.get("detected_aurora_dir")
        or db.get_setting("storage", {}).get("aurora_dir", "Hdd1:\\Aurora")
    ).rstrip("\\/")
    if not cli.exists(f"{aurora_dir}\\Data\\Databases\\content.db"):
        try:
            for entry in cli.list_dir("Hdd1:\\"):
                if entry.is_dir and "aurora" in entry.name.lower():
                    if cli.exists(f"{entry.path}\\Data\\Databases\\content.db"):
                        aurora_dir = entry.path.rstrip("\\/")
                        connection_manager.status["detected_aurora_dir"] = aurora_dir
                        break
        except Exception:
            pass
    prefix = {"background": "BK", "icon": "GL", "banner": "GL"}.get(slot, "GC")
    gd_root = f"{aurora_dir}\\Data\\GameData"
    tid_upper = title_id.upper()
    uses_content_id_suffix = False
    matches = []
    try:
        for folder in cli.list_dir(gd_root):
            if not folder.is_dir:
                continue
            if "_" in folder.name:
                uses_content_id_suffix = True
            if folder.name.split("_", 1)[0].upper() == tid_upper:
                matches.append(folder)
    except Exception:
        pass
    if matches:
        matches.sort(key=lambda f: ("_" not in f.name, f.name.lower()))
        return aurora_dir, f"{matches[0].path}\\{prefix}{tid_upper}.asset"
    if uses_content_id_suffix:
        return aurora_dir, None
    return aurora_dir, f"{gd_root}\\{tid_upper}\\{prefix}{tid_upper}.asset"


def _is_safe_member_path(base_dir: Path, member_name: str) -> bool:
    """Block zip-slip directory traversal and absolute paths."""
    if member_name.startswith(("/", "\\")) or ".." in Path(member_name.replace("\\", "/")).parts:
        return False
    target = (base_dir / member_name.replace("\\", "/")).resolve()
    try:
        target.relative_to(base_dir.resolve())
        return True
    except ValueError:
        return False


def _validate_cover(path: Path) -> tuple[bool, str]:
    try:
        with Image.open(path) as img:
            w, h = img.size
            fmt = (img.format or "").upper()
            if fmt not in ("PNG", "JPEG", "WEBP", "BMP"):
                return False, f"Unsupported cover format: {fmt}"
            if w < 64 or h < 64:
                return False, f"Cover too small ({w}x{h}; minimum 64x64)"
            if w > 4096 or h > 4096:
                return False, f"Cover too large ({w}x{h}; maximum 4096x4096)"
            return True, f"Valid {fmt} ({w}x{h})"
    except Exception as err:
        return False, f"Invalid cover image: {err}"


SUPPORTED_ARCHIVE_EXTS = (".zip", ".rar", ".7z")


def _find_7z() -> str | None:
    for tool in ("7z", "7zz", "7za"):
        path = shutil.which(tool)
        if path:
            return path
    return None


def _find_unrar() -> str | None:
    for tool in ("unrar", "rar"):
        path = shutil.which(tool)
        if path:
            return path
    return None


def _parse_7z_slt_entries(archive_path: Path, password: str | None = None) -> list[tuple[str, int, bool, bool, bool]]:
    """Return list of (name, size_bytes, is_dir, is_encrypted, is_symlink) via `7z l -slt`."""
    seven_z = _find_7z()
    if not seven_z:
        raise RuntimeError("System extractor '7z' is not installed; install p7zip-full / 7zip to process .rar/.7z archives.")
    pw_arg = f"-p{password}" if password else "-p-"
    proc = subprocess.run(
        [seven_z, "l", "-slt", pw_arg, str(archive_path)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=120,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        low = err.lower()
        if any(tok in low for tok in ("wrong password", "encrypted", "headers error", "can not open encrypted")):
            if password:
                raise PermissionError("Incorrect password for encrypted archive.")
            raise PermissionError("Archive is password-protected.")
        raise ValueError(f"Could not read archive listing: {err[-300:] or f'exit code {proc.returncode}'}")

    parts = proc.stdout.split("\n----------\n", 1)
    if len(parts) < 2:
        return []
    entries: list[tuple[str, int, bool, bool, bool]] = []
    cur: dict[str, str] = {}
    for raw_line in parts[1].splitlines() + [""]:
        line = raw_line.strip()
        if not line:
            if "Path" in cur:
                name = cur["Path"]
                sz_str = cur.get("Size", "0").strip()
                sz = int(sz_str) if sz_str.isdigit() else 0
                is_dir = cur.get("Folder", "-") == "+" or cur.get("Attributes", "").startswith("D")
                is_enc = cur.get("Encrypted", "-") == "+"
                is_link = bool(cur.get("Symbolic Link", "").strip()) or bool(cur.get("Hard Link", "").strip())
                entries.append((name, sz, is_dir, is_enc, is_link))
            cur = {}
            continue
        if " = " in raw_line:
            k, v = raw_line.split(" = ", 1)
            cur[k.strip()] = v.strip()
    return entries


def _validate_archive_entries(
    entries: list[tuple[str, int, bool, bool, bool]],
    size_bytes: int,
    *,
    password_provided: bool = False,
) -> dict[str, Any]:
    if not entries:
        return {"valid": False, "error": "Archive is empty"}
    total_uncompressed = 0
    has_xex = False
    has_god = False
    cover_member = None
    dummy_base = config.QUICKINSTALL_STAGING_DIR / "_check"
    top_dirs: set[str] = set()
    for name, fsize, is_dir, is_enc, is_link in entries:
        if is_enc and not password_provided:
            return {
                "valid": False,
                "needs_password": True,
                "error": "Archive is password-protected. Enter the password to continue.",
            }
        if is_link:
            return {"valid": False, "error": f"Blocked symlink/hardlink entry in archive: {name}"}
        if not _is_safe_member_path(dummy_base, name):
            return {"valid": False, "error": f"Unsafe path in archive (path traversal blocked): {name}"}
        if fsize > 12 * 1024 * 1024 * 1024:
            return {"valid": False, "error": f"Suspiciously large entry: {name}"}
        total_uncompressed += fsize
        norm = name.replace("\\", "/")
        parts = [p for p in norm.split("/") if p]
        if parts and not is_dir:
            top_dirs.add(parts[0])
        lower = norm.lower()
        if lower.endswith(".xex"):
            has_xex = True
        if "00007000" in lower or "000d0000" in lower:
            has_god = True
        p = Path(norm)
        if p.stem.lower() in ALLOWED_COVER_STEMS and p.suffix.lower() in ALLOWED_COVER_EXTS:
            cover_member = name
    if size_bytes > 0 and total_uncompressed > size_bytes * 150 and total_uncompressed > 512 * 1024 * 1024:
        return {"valid": False, "error": "Suspicious compression ratio detected (zip-bomb guard)"}
    if not (has_xex or has_god):
        return {"valid": False, "error": "Archive does not appear to contain an Xbox 360 game (.xex or GOD structure)"}
    return {
        "valid": True,
        "archive_size_bytes": size_bytes,
        "uncompressed_bytes": total_uncompressed,
        "entry_count": len(entries),
        "has_xex": has_xex,
        "has_god": has_god,
        "cover_member": cover_member,
        "top_dirs": sorted(top_dirs),
    }


def _extract_archive_to_staging(archive_path: Path, staging_dir: Path, password: str | None = None) -> None:
    """Safely extract a .zip, .rar, or .7z archive into staging_dir (blocks traversal & symlinks)."""
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    ext = archive_path.suffix.lower()

    if ext == ".zip":
        pw_bytes = password.encode("utf-8") if password else None
        try:
            with zipfile.ZipFile(archive_path, "r") as zf:
                for m in zf.infolist():
                    if not _is_safe_member_path(staging_dir, m.filename):
                        raise ValueError(f"Blocked unsafe archive path: {m.filename}")
                    zf.extract(m, staging_dir, pwd=pw_bytes)
        except RuntimeError as err:
            if "password" in str(err).lower():
                raise PermissionError("Incorrect password for encrypted ZIP archive." if password else "Archive is password-protected.") from err
            raise
        return

    pw_arg = f"-p{password}" if password else "-p-"
    if ext == ".rar":
        unrar = _find_unrar()
        if unrar:
            proc = subprocess.run(
                [unrar, "x", pw_arg, "-o+", "-y", str(archive_path), f"{staging_dir}/"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=900,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip()
                if any(tok in err.lower() for tok in ("wrong password", "incorrect password", "password", "encrypted")):
                    raise PermissionError("Incorrect password for encrypted RAR archive." if password else "Archive is password-protected.")
                raise RuntimeError(f"unrar failed: {err[-400:]}")
        else:
            seven_z = _find_7z()
            if not seven_z:
                raise RuntimeError("Neither 'unrar' nor '7z' is installed to extract .rar archives.")
            proc = subprocess.run(
                [seven_z, "x", pw_arg, "-y", f"-o{staging_dir}", str(archive_path)],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=900,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip()
                if any(tok in err.lower() for tok in ("wrong password", "encrypted", "headers error")):
                    raise PermissionError("Incorrect password for encrypted RAR archive." if password else "Archive is password-protected.")
                raise RuntimeError(f"7z failed: {err[-400:]}")
    elif ext == ".7z":
        seven_z = _find_7z()
        if not seven_z:
            raise RuntimeError("System extractor '7z' is not installed to extract .7z archives.")
        proc = subprocess.run(
            [seven_z, "x", pw_arg, "-y", f"-o{staging_dir}", str(archive_path)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=900,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            if any(tok in err.lower() for tok in ("wrong password", "encrypted", "headers error")):
                raise PermissionError("Incorrect password for encrypted 7z archive." if password else "Archive is password-protected.")
            raise RuntimeError(f"7z failed: {err[-400:]}")
    else:
        raise ValueError(f"Unsupported archive format: {ext}")

    # Post-extraction guard: reject any symlink that slipped through
    for item in staging_dir.rglob("*"):
        if item.is_symlink():
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise ValueError(f"Blocked symlink created during extraction: {item.name}")


def inspect_archive_structure(archive_path: Path, max_archive_mb: int, password: str | None = None) -> dict[str, Any]:
    """Validate .zip/.rar/.7z integrity, path-traversal/bomb safety, game structure, and cover image."""
    size_bytes = archive_path.stat().st_size
    if size_bytes > max_archive_mb * 1024 * 1024:
        return {"valid": False, "error": f"Archive exceeds max size limit ({max_archive_mb} MB)"}
    ext = archive_path.suffix.lower()

    if ext == ".zip":
        if not zipfile.is_zipfile(archive_path):
            return {"valid": False, "error": "File is not a valid ZIP archive"}
        with zipfile.ZipFile(archive_path, "r") as zf:
            if password:
                zf.setpassword(password.encode("utf-8"))
            infos = zf.infolist()
            has_encrypted = any(bool(info.flag_bits & 0x1) for info in infos)
            if has_encrypted and not password:
                return {
                    "valid": False,
                    "needs_password": True,
                    "error": "Archive is password-protected. Enter the password to continue.",
                }
            try:
                bad = zf.testzip()
            except RuntimeError as err:
                if "password" in str(err).lower():
                    return {
                        "valid": False,
                        "needs_password": True,
                        "error": "Incorrect password. Please try again." if password else "Archive is password-protected.",
                    }
                raise
            if bad is not None:
                return {"valid": False, "error": f"Corrupt archive entry detected: {bad}"}
            entries = [
                (info.filename, info.file_size, info.is_dir(), bool(info.flag_bits & 0x1), False)
                for info in infos
            ]
        return _validate_archive_entries(entries, size_bytes, password_provided=bool(password))

    if ext in (".rar", ".7z"):
        try:
            entries = _parse_7z_slt_entries(archive_path, password=password)
            res = _validate_archive_entries(entries, size_bytes, password_provided=bool(password))
            if not res["valid"]:
                return res
            pw_arg = f"-p{password}" if password else "-p-"
            # Integrity test before extraction
            if ext == ".rar" and _find_unrar():
                cmd = [_find_unrar(), "t", pw_arg, "-y", str(archive_path)]
            elif _find_7z():
                cmd = [_find_7z(), "t", pw_arg, "-y", str(archive_path)]
            else:
                return {"valid": False, "error": "No system extractor ('unrar' or '7z') available."}
            tproc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=300)
            if tproc.returncode != 0:
                err = (tproc.stderr or tproc.stdout or "").strip()
                low = err.lower()
                if any(tok in low for tok in ("wrong password", "incorrect password", "password", "encrypted", "headers error")):
                    return {
                        "valid": False,
                        "needs_password": True,
                        "error": "Incorrect password. Please try again." if password else "Archive is password-protected. Enter the password to continue.",
                    }
                return {"valid": False, "error": f"Corrupt or unreadable {ext} archive: {err[-300:]}"}
            return res
        except PermissionError as err:
            return {"valid": False, "needs_password": True, "error": str(err)}
        except Exception as err:
            return {"valid": False, "error": str(err)}

    return {"valid": False, "error": f"Unsupported archive extension: {ext}"}


def inspect_zip_structure(zip_path: Path, max_archive_mb: int) -> dict[str, Any]:
    """Backwards-compatible alias for inspect_archive_structure()."""
    return inspect_archive_structure(zip_path, max_archive_mb)


class QuickinstallService:
    """Watches local Linux folder and processes game archives safely end-to-end."""

    def __init__(self) -> None:
        self._watcher_task: asyncio.Task[Any] | None = None
        self._seen_signatures: dict[str, tuple[int, float]] = {}
        self._active_jobs: set[str] = set()
        self._job_passwords: dict[str, str] = {}
        self._stopped = False

    def start(self) -> None:
        self._stopped = False
        if self._watcher_task is None or self._watcher_task.done():
            self._watcher_task = asyncio.create_task(self._watch_loop())

    async def stop(self) -> None:
        self._stopped = True
        if self._watcher_task:
            self._watcher_task.cancel()
            try:
                await self._watcher_task
            except (asyncio.CancelledError, Exception):
                pass

    def _append_log(self, job_id: str, message: str) -> None:
        row = db.query_one("SELECT logs_json FROM quickinstall_jobs WHERE id = ?", (job_id,))
        logs = json.loads(row["logs_json"]) if row and row["logs_json"] else []
        logs.append({"ts": time.time(), "msg": message})
        db.execute(
            "UPDATE quickinstall_jobs SET logs_json = ?, stage_message = ?, updated_at = ? WHERE id = ?",
            (json.dumps(logs[-100:]), message, time.time(), job_id),
        )

    def _emit_job(self, job_id: str) -> dict[str, Any] | None:
        job = self.get_job(job_id)
        if job:
            event_bus.emit_threadsafe("quickinstall_updated", job)
        return job

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = db.query_one("SELECT * FROM quickinstall_jobs WHERE id = ?", (job_id,))
        if not row:
            return None
        row["logs"] = json.loads(row.pop("logs_json") or "[]")
        return row

    def list_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = db.query("SELECT * FROM quickinstall_jobs ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 300)),))
        for r in rows:
            r["logs"] = json.loads(r.pop("logs_json") or "[]")
        return rows

    def status(self) -> dict[str, Any]:
        cfg = db.get_setting("quickinstall", {})
        jobs = self.list_jobs(50)
        watch_dir = Path(cfg.get("watch_dir") or config.QUICKINSTALL_WATCH_DIR)
        free_mb = 0
        try:
            target = watch_dir if watch_dir.exists() else config.DATA_DIR
            free_mb = shutil.disk_usage(target).free // (1024 * 1024)
        except OSError:
            pass
        return {
            "enabled": bool(cfg.get("enabled", True)),
            "watch_dir": str(watch_dir),
            "watch_dir_exists": watch_dir.exists(),
            "free_disk_mb": free_mb,
            "active_count": sum(1 for j in jobs if j["status"] in ("detected", "validating", "extracting", "transferring", "applying_cover", "verifying")),
            "completed_count": sum(1 for j in jobs if j["status"] == "completed"),
            "failed_count": sum(1 for j in jobs if j["status"] == "failed"),
            "recent_jobs": jobs[:8],
        }

    async def _watch_loop(self) -> None:
        while not self._stopped:
            try:
                cfg = db.get_setting("quickinstall", {})
                interval = max(2, int(cfg.get("poll_interval_sec", 4)))
                if cfg.get("enabled", True):
                    watch_dir = Path(cfg.get("watch_dir") or config.QUICKINSTALL_WATCH_DIR)
                    if watch_dir.exists() and watch_dir.is_dir():
                        allowed_exts = {e.lower() for e in cfg.get("allowed_extensions", list(SUPPORTED_ARCHIVE_EXTS))}
                        for item in sorted(watch_dir.iterdir()):
                            if not item.is_file() or item.name.startswith("."):
                                continue
                            if item.suffix.lower() not in allowed_exts:
                                continue
                            st = item.stat()
                            sig = (st.st_size, st.st_mtime)
                            prev_sig = self._seen_signatures.get(str(item))
                            if prev_sig == sig:
                                # Already queued or seen; skip
                                continue
                            # Wait one poll cycle if file looks brand new / still being written
                            if time.time() - st.st_mtime < 1.5:
                                continue
                            # Avoid re-creating job if already active/completed for same source_path & size
                            existing = db.query_one(
                                "SELECT id FROM quickinstall_jobs WHERE source_path = ? AND archive_size_bytes = ? AND status NOT IN ('failed', 'cancelled') LIMIT 1",
                                (str(item), st.st_size),
                            )
                            self._seen_signatures[str(item)] = sig
                            if existing:
                                continue
                            asyncio.create_task(self.enqueue_archive(item, origin="linux_watcher"))
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
            except Exception as err:
                log_event("quickinstall", f"Folder watcher error: {err}", "ERROR")
                await asyncio.sleep(5.0)

    async def enqueue_archive(
        self,
        zip_path: Path | str,
        *,
        origin: str = "manual_upload",
        override_target: str | None = None,
    ) -> dict[str, Any]:
        zp = Path(zip_path)
        if not zp.is_file():
            raise FileNotFoundError(f"Archive not found: {zp}")
        jid = f"qi-{secrets.token_hex(6)}"
        now = time.time()
        db.execute(
            """
            INSERT INTO quickinstall_jobs (
                id, source_path, filename, job_type, origin, status, stage_message,
                progress_pct, archive_size_bytes, created_at, updated_at
            ) VALUES (?, ?, ?, 'zip_game', ?, 'detected', 'Archive detected', 0, ?, ?, ?)
            """,
            (jid, str(zp), zp.name, origin, zp.stat().st_size, now, now),
        )
        self._append_log(jid, f"Detected archive {zp.name} ({zp.stat().st_size} bytes)")
        self._emit_job(jid)
        asyncio.create_task(self.process_job(jid, override_target=override_target))
        job = self.get_job(jid)
        assert job is not None
        return job

    def submit_password(self, job_id: str, password: str) -> dict[str, Any]:
        """Store an archive password in memory only and resume processing the job."""
        job = self.get_job(job_id)
        if not job:
            raise FileNotFoundError(f"Quickinstall job not found: {job_id}")
        if not password:
            raise ValueError("Password cannot be empty.")
        self._job_passwords[job_id] = password
        db.execute(
            "UPDATE quickinstall_jobs SET status='detected', error_message='', updated_at=? WHERE id=?",
            (time.time(), job_id),
        )
        self._append_log(job_id, "Password provided; retrying archive validation and extraction...")
        updated = self._emit_job(job_id) or {}
        asyncio.create_task(self.process_job(job_id))
        return updated

    async def process_job(self, job_id: str, *, override_target: str | None = None) -> dict[str, Any]:
        if job_id in self._active_jobs:
            return self.get_job(job_id) or {}
        self._active_jobs.add(job_id)
        try:
            row = db.query_one("SELECT * FROM quickinstall_jobs WHERE id = ?", (job_id,))
            if not row:
                return {}
            cfg = db.get_setting("quickinstall", {})
            zip_path = Path(row["source_path"])
            staging_dir = Path(row["staging_dir"]) if row.get("staging_dir") else (config.QUICKINSTALL_STAGING_DIR / job_id)
            min_free_bytes = int(cfg.get("min_free_disk_mb", 2048)) * 1024 * 1024
            max_archive_mb = int(cfg.get("max_archive_size_mb", 20480))
            target_storage = cfg.get("target_storage", "Hdd1:").rstrip("\\/")
            target_games_dir = cfg.get("target_games_dir", "Games").strip("\\/")

            # Step 1-6: Validate archive & cover if not already extracted (supports retry!)
            game_root: Path | None = None
            cover_path: Path | None = None

            if not (staging_dir.exists() and any(staging_dir.iterdir())):
                if not zip_path.is_file():
                    raise FileNotFoundError(f"Source archive no longer exists: {zip_path}")
                db.execute("UPDATE quickinstall_jobs SET status='validating', progress_pct=5, updated_at=? WHERE id=?", (time.time(), job_id))
                self._append_log(job_id, "Validating archive integrity and Xbox 360 structure...")
                self._emit_job(job_id)

                pw = self._job_passwords.get(job_id)
                info = await asyncio.to_thread(inspect_archive_structure, zip_path, max_archive_mb, pw)
                if not info["valid"]:
                    if info.get("needs_password"):
                        self._job_passwords.pop(job_id, None)
                        db.execute(
                            "UPDATE quickinstall_jobs SET status='awaiting_password', error_message=?, updated_at=? WHERE id=?",
                            (info["error"], time.time(), job_id),
                        )
                        self._append_log(job_id, info["error"])
                        notify(
                            "quickinstall",
                            "Archive Password Required",
                            f"Enter password for '{zip_path.name}' in Quickinstall to continue.",
                            level="warning",
                            target_view="quickinstall",
                        )
                        return self._emit_job(job_id) or {}
                    raise ValueError(info["error"])

                # Disk space safeguard
                free_local = shutil.disk_usage(config.QUICKINSTALL_STAGING_DIR).free
                required = info["uncompressed_bytes"] + min_free_bytes
                if free_local < required:
                    raise OSError(
                        f"Insufficient local disk space: {free_local // (1024*1024)} MB free, "
                        f"need {required // (1024*1024)} MB (archive + safety margin)."
                    )

                # Step 7-8: Extract to dedicated temp staging directory
                db.execute("UPDATE quickinstall_jobs SET status='extracting', progress_pct=15, updated_at=? WHERE id=?", (time.time(), job_id))
                self._append_log(job_id, f"Extracting {info['entry_count']} entries to staging directory...")
                self._emit_job(job_id)

                try:
                    await asyncio.to_thread(_extract_archive_to_staging, zip_path, staging_dir, pw)
                except PermissionError as err:
                    self._job_passwords.pop(job_id, None)
                    db.execute(
                        "UPDATE quickinstall_jobs SET status='awaiting_password', error_message=?, updated_at=? WHERE id=?",
                        (str(err), time.time(), job_id),
                    )
                    self._append_log(job_id, str(err))
                    return self._emit_job(job_id) or {}
                finally:
                    # Drop in-memory password immediately after extraction attempt
                    self._job_passwords.pop(job_id, None)
                extracted_size = sum(f.stat().st_size for f in staging_dir.rglob("*") if f.is_file())
                db.execute(
                    "UPDATE quickinstall_jobs SET staging_dir=?, extracted_size_bytes=?, progress_pct=35, updated_at=? WHERE id=?",
                    (str(staging_dir), extracted_size, time.time(), job_id),
                )
                self._append_log(job_id, f"Extraction verified ({extracted_size} bytes).")
                # Keep original ZIP intact until transfer & verification succeed so failures never lose the source archive.
            else:
                self._append_log(job_id, "Reusing preserved extracted staging files for retry.")

            # Detect actual game root (unwrapping ripper promo wrappers safely) & cover image
            game_root, game_name = _resolve_game_root(staging_dir, zip_path.stem)
            outer_entries = [e for e in staging_dir.iterdir() if not e.name.startswith(".")]
            if len(outer_entries) == 1 and outer_entries[0].is_dir() and game_root != outer_entries[0]:
                self._append_log(
                    job_id,
                    f"Detected wrapper folder '{outer_entries[0].name}'; using game root '{game_root.relative_to(staging_dir).as_posix()}'.",
                )
            cover_path = _find_cover_file(staging_dir, game_root)
            cover_valid = False
            if cover_path is not None:
                ok, reason = _validate_cover(cover_path)
                cover_valid = ok
                self._append_log(job_id, f"Cover '{cover_path.relative_to(staging_dir).as_posix()}': {reason}")
                db.execute(
                    "UPDATE quickinstall_jobs SET cover_found=?, cover_valid=? WHERE id=?",
                    (cover_path.name, 1 if ok else 0, job_id),
                )

            # Parse XEX2 metadata if present
            title_id = ""
            xex_files = list(game_root.rglob("default.xex")) or list(game_root.rglob("*.xex"))
            if xex_files:
                xmeta = parse_xex_file(xex_files[0])
                title_id = (xmeta.get("title_id") or "").upper()
            target_path = override_target or f"{target_storage}\\{target_games_dir}\\{game_name}"
            prev_status = row.get("status") or ""
            prev_target = row.get("target_path") or ""
            prev_method = row.get("transfer_method") or ""
            is_resuming_own_partial = (
                prev_status == "failed" and bool(prev_target) and prev_target == target_path and bool(prev_method)
            )
            db.execute(
                "UPDATE quickinstall_jobs SET game_name=?, title_id=?, target_path=?, progress_pct=45, status='transferring', updated_at=? WHERE id=?",
                (game_name, title_id, target_path, time.time(), job_id),
            )
            self._append_log(job_id, f"Uploading '{game_name}' to {target_path}...")
            self._emit_job(job_id)

            # Build deterministic, FATX-safe upload plan (<=42 ASCII chars per segment, collision-free)
            raw_files = sorted(
                (f for f in game_root.rglob("*") if f.is_file() and f != cover_path),
                key=lambda p: p.relative_to(game_root).as_posix().lower(),
            )
            rel_to_local = {f.relative_to(game_root).as_posix(): f for f in raw_files}
            upload_plan = plan_fatx_relative_paths(list(rel_to_local.keys()))
            renamed_entries = [(orig, safe) for orig, safe, changed in upload_plan if changed]
            if renamed_entries:
                sample = "; ".join(f"{o} -> {s}" for o, s in renamed_entries[:5])
                extra = f" (+{len(renamed_entries) - 5} more)" if len(renamed_entries) > 5 else ""
                self._append_log(
                    job_id,
                    f"FATX-sanitized {len(renamed_entries)} path(s) for Xbox 360 compatibility: {sample}{extra}",
                )

            total_send_bytes = sum(f.stat().st_size for f in raw_files)
            choice = connection_manager.select_transfer_method(cfg.get("preferred_method", "auto"), total_send_bytes)
            used_method = choice["method"]

            def _upload_and_verify() -> tuple[str, int, int]:
                nonlocal used_method
                with connection_manager.open_ftp(used_method) as cli:
                    used_method = cli.cfg.method
                    if (
                        not cfg.get("overwrite_existing", False)
                        and not is_resuming_own_partial
                        and cli.exists(target_path)
                    ):
                        raise FileExistsError(
                            f"Target folder already exists on console: {target_path}. "
                            "Enable overwrite in Quickinstall settings or rename/remove existing game first."
                        )
                    cli.makedirs(target_path)
                    sent_bytes = 0
                    skipped_files = 0
                    total_count = max(1, len(upload_plan))
                    for idx, (orig_rel, safe_rel, _changed) in enumerate(upload_plan):
                        lf = rel_to_local[orig_rel]
                        lsize = lf.stat().st_size
                        rpath = to_xbox_path(join_remote(target_path, safe_rel))
                        try:
                            if is_resuming_own_partial and cli.get_size(rpath) == lsize:
                                skipped_files += 1
                            else:
                                cli.upload_file(lf, rpath)
                                rsize = cli.get_size(rpath)
                                if rsize is not None and rsize != lsize:
                                    raise IOError(
                                        f"Verification mismatch on {safe_rel}: local {lsize} B vs console {rsize} B"
                                    )
                        except Exception as upload_err:
                            issues = diagnose_fatx_issues(orig_rel)
                            hint = f" [FATX hint: {'; '.join(issues)}]" if issues else ""
                            raise IOError(
                                f"Upload failed via {used_method.upper()} on '{orig_rel}' -> '{rpath}': {upload_err}{hint}"
                            ) from upload_err
                        sent_bytes += lsize
                        pct = 45.0 + (idx + 1) / total_count * 40.0
                        if idx == 0 or (idx + 1) == total_count or (idx + 1) % 10 == 0:
                            db.execute(
                                "UPDATE quickinstall_jobs SET progress_pct=?, transfer_method=?, updated_at=? WHERE id=?",
                                (round(pct, 1), used_method, time.time(), job_id),
                            )
                            self._emit_job(job_id)
                    return used_method, sent_bytes, skipped_files

            used_method, sent_bytes, skipped_files = await asyncio.to_thread(_upload_and_verify)
            skip_note = f", resumed {skipped_files} verified file(s)" if skipped_files else ""
            self._append_log(
                job_id,
                f"Transfer & size verification complete ({sent_bytes} bytes via {used_method.upper()}{skip_note}).",
            )

            # Step 12: Automatically import/apply valid cover into Aurora .asset
            cover_applied = False
            if cover_path and cover_valid and cfg.get("auto_apply_cover", True) and title_id:
                db.execute("UPDATE quickinstall_jobs SET status='applying_cover', progress_pct=90, updated_at=? WHERE id=?", (time.time(), job_id))
                self._append_log(job_id, f"Applying validated cover into Aurora .asset for Title ID {title_id}...")
                self._emit_job(job_id)

                def _apply_cover() -> str | None:
                    with Image.open(cover_path) as im:
                        rgba = im.convert("RGBA")
                        if rgba.width > BOXART_MAX_DIMS[0] or rgba.height > BOXART_MAX_DIMS[1]:
                            rgba.thumbnail(BOXART_MAX_DIMS, Image.Resampling.LANCZOS)
                        # Always cache locally so Nexora displays the cover even before Aurora scans the title
                        cov_out = config.COVERS_DIR / f"{title_id}_cover.png"
                        rgba.save(cov_out, format="PNG")
                        with connection_manager.open_ftp("ftpdll") as cli:
                            _eff_aurora, remote_asset = _resolve_aurora_asset_path(cli, title_id, "boxart")
                            if remote_asset is None:
                                return None
                            try:
                                existing = cli.read_bytes(remote_asset)
                                af = AuroraAssetFile.from_bytes(existing)
                            except Exception:
                                af = AuroraAssetFile()
                            af.set_image("boxart", rgba)
                            cli.write_bytes(remote_asset, af.to_bytes())
                        return remote_asset

                remote_asset = await asyncio.to_thread(_apply_cover)
                if remote_asset is not None:
                    cover_applied = True
                    db.execute("UPDATE quickinstall_jobs SET cover_applied=1 WHERE id=?", (job_id,))
                    self._append_log(job_id, f"Applied cover to {remote_asset}.")
                else:
                    self._append_log(
                        job_id,
                        f"Cover cached locally for Title ID {title_id}; Aurora has not created GameData/{title_id}_<ContentId> yet. "
                        "Scan in Aurora on the console, then import/apply the cover from Game Manager.",
                    )

            # Delete original ZIP ONLY AFTER verified transfer completes (when enabled)
            if (
                cfg.get("delete_zip_after_extract", False)
                and row["origin"] in ("linux_watcher", "manual_upload")
                and not row.get("zip_deleted")
                and zip_path.is_file()
            ):
                try:
                    zip_path.unlink()
                    db.execute("UPDATE quickinstall_jobs SET zip_deleted=1 WHERE id=?", (job_id,))
                    self._append_log(job_id, "Deleted original ZIP archive after verified transfer.")
                except OSError as err:
                    self._append_log(job_id, f"Warning: could not delete original ZIP: {err}")

            # Clean up extracted staging dir ONLY AFTER verified transfer!
            extracted_deleted = False
            if cfg.get("delete_extracted_after_transfer", True) and cfg.get("auto_cleanup", True):
                shutil.rmtree(staging_dir, ignore_errors=True)
                extracted_deleted = not staging_dir.exists()
                db.execute("UPDATE quickinstall_jobs SET extracted_deleted=? WHERE id=?", (1 if extracted_deleted else 0, job_id))
                if extracted_deleted:
                    self._append_log(job_id, "Cleaned up temporary extracted directory after verified transfer.")

            now = time.time()
            db.execute(
                """
                UPDATE quickinstall_jobs SET status='completed', progress_pct=100, transfer_method=?,
                    error_message='', completed_at=?, updated_at=? WHERE id=?
                """,
                (used_method, now, now, job_id),
            )
            self._append_log(job_id, f"Quickinstall completed for '{game_name}'.")
            log_event("quickinstall", f"Completed Quickinstall: '{game_name}' -> {target_path} ({used_method.upper()})")
            notify(
                "quickinstall",
                "Quickinstall Complete",
                f"Installed '{game_name}' to {target_storage}" + (" with cover." if cover_applied else "."),
                level="success",
                target_view="quickinstall",
            )
            return self._emit_job(job_id) or {}
        except Exception as err:
            # Preserve extracted files on failure for easy retry!
            db.execute(
                "UPDATE quickinstall_jobs SET status='failed', error_message=?, updated_at=? WHERE id=?",
                (str(err), time.time(), job_id),
            )
            self._append_log(job_id, f"FAILED (extracted files preserved for retry): {err}")
            log_event("quickinstall", f"Quickinstall job {job_id} failed: {err}", "ERROR")
            notify(
                "quickinstall",
                "Quickinstall Failed",
                f"Job failed: {err}",
                level="error",
                target_view="quickinstall",
            )
            return self._emit_job(job_id) or {}
        finally:
            self._active_jobs.discard(job_id)

    async def install_small_xex(
        self,
        filename: str,
        content: bytes,
        *,
        kind: str = "plugin",  # plugin | standalone_xex
        origin: str = "android_upload",
    ) -> dict[str, Any]:
        """Support small standalone .xex apps and DashLaunch plugins (used by Android & desktop)."""
        if not filename.lower().endswith(".xex"):
            raise ValueError("Only .xex files are allowed for Quickinstall small-file uploads.")
        if len(content) > 64 * 1024 * 1024:
            raise ValueError("Small-file Quickinstall is limited to 64 MB. Use Linux Quickinstall for full games.")
        if content[:4] != b"XEX2":
            log_event("quickinstall", f"Uploaded file '{filename}' lacks standard XEX2 header; proceeding with warning", "WARNING")
        safe_name = Path(filename).name
        target_dir = "Hdd1:\\Plugins" if kind == "plugin" else "Hdd1:\\Apps"
        target_path = f"{target_dir}\\{safe_name}"
        jid = f"qi-{secrets.token_hex(6)}"
        now = time.time()
        db.execute(
            """
            INSERT INTO quickinstall_jobs (
                id, source_path, filename, job_type, origin, status, stage_message,
                progress_pct, archive_size_bytes, target_path, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'transferring', 'Uploading XEX...', 30, ?, ?, ?, ?)
            """,
            (jid, f"upload:{safe_name}", safe_name, "plugin_xex" if kind == "plugin" else "standalone_xex", origin, len(content), target_path, now, now),
        )
        try:
            def _push() -> str:
                with connection_manager.open_ftp("ftpdll") as cli:
                    cli.write_bytes(target_path, content)
                    rsize = cli.get_size(target_path)
                    if rsize is not None and rsize != len(content):
                        raise IOError(f"Size mismatch after upload: expected {len(content)}, got {rsize}")
                    return cli.cfg.method
            method = await asyncio.to_thread(_push)
            db.execute(
                "UPDATE quickinstall_jobs SET status='completed', progress_pct=100, transfer_method=?, completed_at=?, updated_at=? WHERE id=?",
                (method, time.time(), time.time(), jid),
            )
            self._append_log(jid, f"Uploaded and verified {safe_name} at {target_path} ({method.upper()}).")
            notify("quickinstall", "XEX Installed", f"{safe_name} uploaded to {target_dir}.", level="success", target_view="quickinstall")
        except Exception as err:
            db.execute(
                "UPDATE quickinstall_jobs SET status='failed', error_message=?, updated_at=? WHERE id=?",
                (str(err), time.time(), jid),
            )
            self._append_log(jid, f"Upload failed: {err}")
            raise
        return self._emit_job(jid) or {}

    async def resend_cover(self, job_id: str) -> dict[str, Any]:
        """Re-upload a job's locally saved cover PNG into Aurora's GameData/{TitleID}_*/GC{TitleID}.asset."""
        job = self.get_job(job_id)
        if not job:
            raise FileNotFoundError(f"Quickinstall job not found: {job_id}")
        title_id = (job.get("title_id") or "").upper()
        if not title_id:
            raise ValueError("This Quickinstall job has no Title ID recorded.")
        cov_path = config.COVERS_DIR / f"{title_id}_cover.png"
        if not cov_path.is_file():
            raise FileNotFoundError(f"No saved cover image found locally at {cov_path}")

        def _push() -> tuple[str, int]:
            with Image.open(cov_path) as im:
                rgba = im.convert("RGBA")
                if rgba.width > BOXART_MAX_DIMS[0] or rgba.height > BOXART_MAX_DIMS[1]:
                    rgba.thumbnail(BOXART_MAX_DIMS, Image.Resampling.LANCZOS)
                with connection_manager.open_ftp("ftpdll") as cli:
                    _eff_aurora, remote_asset = _resolve_aurora_asset_path(cli, title_id, "boxart")
                    if remote_asset is None:
                        raise FileNotFoundError(
                            f"Aurora has not created GameData/{title_id}_<ContentId> yet. "
                            "Run a content scan in Aurora on the console first, then click Resend Cover again."
                        )
                    try:
                        existing = cli.read_bytes(remote_asset)
                        af = AuroraAssetFile.from_bytes(existing)
                    except Exception:
                        af = AuroraAssetFile()
                    af.set_image("boxart", rgba)
                    payload = af.to_bytes()
                    cli.write_bytes(remote_asset, payload)
                    rsize = cli.get_size(remote_asset)
                    if rsize is not None and rsize != len(payload):
                        raise IOError(f"Cover upload size mismatch: expected {len(payload)} B, got {rsize} B")
                    return remote_asset, len(payload)

        remote_asset, payload_size = await asyncio.to_thread(_push)
        now = time.time()
        db.execute("UPDATE quickinstall_jobs SET cover_applied=1, updated_at=? WHERE id=?", (now, job_id))
        db.execute(
            "UPDATE games SET cover_cache_path=?, has_asset_file=1, asset_path=?, updated_at=? WHERE UPPER(title_id)=?",
            (str(cov_path), remote_asset, now, title_id),
        )
        self._append_log(job_id, f"Resent saved cover ({payload_size} bytes) to {remote_asset}.")
        log_event("quickinstall", f"Resent cover for '{job.get('game_name') or title_id}' -> {remote_asset}")
        updated = self._emit_job(job_id) or {}
        return {"ok": True, "job": updated, "remote_path": remote_asset, "size_bytes": payload_size}


quickinstall_service = QuickinstallService()
