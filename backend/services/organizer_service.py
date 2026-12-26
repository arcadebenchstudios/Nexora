"""Folder Organizer: rule-based dry-run preview, safe moves, and undo history for local/console dirs."""
from __future__ import annotations

import asyncio
import json
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

from backend.core.database import db
from backend.core.logger import log_event
from backend.protocols.ftp_client import is_protected_flash_path, join_remote
from backend.services.connection_manager import connection_manager

RULE_PRESETS = [
    {"id": "by_extension", "label": "Group files by extension (ZIP, XEX, Images, Docs)"},
    {"id": "archives_folder", "label": "Move ZIP/RAR/7Z archives into _Archives"},
    {"id": "plugins_xex", "label": "Group standalone .xex files into _XEX"},
    {"id": "alpha_folders", "label": "Organize folders alphabetically (A-Z / 0-9)"},
    {"id": "flatten_single", "label": "Flatten single-child wrapper folders (local only)"},
]

EXT_GROUPS = {
    ".zip": "Archives",
    ".rar": "Archives",
    ".7z": "Archives",
    ".xex": "Executables",
    ".asset": "Assets",
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".webp": "Images",
    ".ini": "Configs",
    ".txt": "Docs",
    ".md": "Docs",
}


class OrganizerService:
    """Previewable, non-destructive folder organizer integrated with local FS and console FTP."""

    def presets(self) -> list[dict[str, str]]:
        return RULE_PRESETS

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = db.query("SELECT * FROM organizer_history ORDER BY created_at DESC LIMIT ?", (limit,))
        for r in rows:
            r["operations"] = json.loads(r.pop("operations_json") or "[]")
        return rows

    async def preview(self, *, scope: str, target_dir: str, rule: str) -> dict[str, Any]:
        if scope == "console" and is_protected_flash_path(target_dir):
            raise PermissionError("Refusing to organize protected Flash/SysExt partition.")

        ops: list[dict[str, str]] = []
        if scope == "local":
            base = Path(target_dir).expanduser().resolve()
            if not base.is_dir():
                raise FileNotFoundError(f"Local directory not found: {base}")
            items = sorted(base.iterdir(), key=lambda p: p.name.lower())
            for it in items:
                if it.name.startswith(".") or it.name.startswith("_"):
                    continue
                if rule == "by_extension" and it.is_file():
                    grp = EXT_GROUPS.get(it.suffix.lower(), "Other")
                    ops.append({"action": "move", "source": str(it), "dest": str(base / grp / it.name), "reason": f"Extension {it.suffix or 'none'}"})
                elif rule == "archives_folder" and it.is_file() and it.suffix.lower() in (".zip", ".rar", ".7z"):
                    ops.append({"action": "move", "source": str(it), "dest": str(base / "_Archives" / it.name), "reason": "Archive file"})
                elif rule == "plugins_xex" and it.is_file() and it.suffix.lower() == ".xex":
                    ops.append({"action": "move", "source": str(it), "dest": str(base / "_XEX" / it.name), "reason": ".xex executable"})
                elif rule == "alpha_folders" and it.is_dir():
                    ch = it.name[0].upper()
                    bucket = ch if ch.isalpha() else "0-9"
                    ops.append({"action": "move", "source": str(it), "dest": str(base / bucket / it.name), "reason": f"Starts with '{ch}'"})
                elif rule == "flatten_single" and it.is_dir():
                    children = [c for c in it.iterdir() if not c.name.startswith(".")]
                    if len(children) == 1 and children[0].is_dir() and children[0].name.lower() == it.name.lower():
                        ops.append({"action": "flatten", "source": str(children[0]), "dest": str(base / f"{it.name}_flat_tmp"), "final_dest": str(it), "reason": "Redundant nested folder with identical name"})
        else:
            def _scan_remote() -> list[dict[str, str]]:
                planned: list[dict[str, str]] = []
                with connection_manager.open_ftp("ftpdll") as cli:
                    entries = cli.list_dir(target_dir)
                    for e in entries:
                        if e.name.startswith(".") or e.name.startswith("_"):
                            continue
                        if rule == "by_extension" and not e.is_dir:
                            ext = "." + e.name.rsplit(".", 1)[-1].lower() if "." in e.name else ""
                            grp = EXT_GROUPS.get(ext, "Other")
                            planned.append({"action": "move", "source": e.path, "dest": join_remote(join_remote(target_dir, grp), e.name), "reason": f"Extension {ext or 'none'}"})
                        elif rule == "archives_folder" and not e.is_dir and e.name.lower().endswith((".zip", ".rar", ".7z")):
                            planned.append({"action": "move", "source": e.path, "dest": join_remote(join_remote(target_dir, "_Archives"), e.name), "reason": "Archive file"})
                        elif rule == "plugins_xex" and not e.is_dir and e.name.lower().endswith(".xex"):
                            planned.append({"action": "move", "source": e.path, "dest": join_remote(join_remote(target_dir, "_XEX"), e.name), "reason": ".xex executable"})
                        elif rule == "alpha_folders" and e.is_dir:
                            ch = e.name[0].upper()
                            bucket = ch if ch.isalpha() else "0-9"
                            planned.append({"action": "move", "source": e.path, "dest": join_remote(join_remote(target_dir, bucket), e.name), "reason": f"Starts with '{ch}'"})
                return planned
            ops = await asyncio.to_thread(_scan_remote)
        return {"scope": scope, "target_dir": target_dir, "rule": rule, "operations": ops, "count": len(ops)}

    async def execute(self, *, scope: str, target_dir: str, rule: str, operations: list[dict[str, str]]) -> dict[str, Any]:
        if scope == "console" and is_protected_flash_path(target_dir):
            raise PermissionError("Refusing to organize protected Flash/SysExt partition.")
        executed: list[dict[str, str]] = []
        errors: list[dict[str, str]] = []
        if scope == "local":
            for op in operations:
                try:
                    src = Path(op["source"])
                    if op["action"] == "move":
                        dst = Path(op["dest"])
                        if dst.exists():
                            errors.append({"source": op["source"], "error": f"Destination already exists: {dst.name}"})
                            continue
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(src), str(dst))
                        executed.append({"action": "move", "source": str(src), "dest": str(dst)})
                    elif op["action"] == "flatten":
                        inner = Path(op["source"])
                        outer = Path(op["final_dest"])
                        for ch in list(inner.iterdir()):
                            shutil.move(str(ch), str(outer / ch.name))
                        inner.rmdir()
                        executed.append({"action": "flatten", "source": str(inner), "dest": str(outer)})
                except Exception as err:
                    errors.append({"source": op.get("source", ""), "error": str(err)})
        else:
            def _run_remote() -> None:
                with connection_manager.open_ftp("ftpdll") as cli:
                    for op in operations:
                        try:
                            dst = op["dest"]
                            parent = dst.rsplit("\\", 1)[0]
                            cli.makedirs(parent)
                            cli.rename(op["source"], dst)
                            executed.append({"action": "move", "source": op["source"], "dest": dst})
                        except Exception as err:
                            errors.append({"source": op.get("source", ""), "error": str(err)})
            await asyncio.to_thread(_run_remote)

        oid = f"org-{secrets.token_hex(5)}"
        db.execute(
            "INSERT INTO organizer_history (id, scope, rule_name, operations_json, undone, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            (oid, scope, rule, json.dumps(executed), time.time()),
        )
        log_event("activity", f"Folder Organizer ({scope}, {rule}): executed {len(executed)} move(s), {len(errors)} error(s)")
        return {"id": oid, "executed": executed, "errors": errors}

    async def undo(self, history_id: str) -> dict[str, Any]:
        row = db.query_one("SELECT * FROM organizer_history WHERE id = ?", (history_id,))
        if not row or row["undone"]:
            raise ValueError("Operation record not found or already undone.")
        ops = json.loads(row["operations_json"] or "[]")
        reverted = 0
        if row["scope"] == "local":
            for op in reversed(ops):
                if op["action"] == "move":
                    dst, src = Path(op["dest"]), Path(op["source"])
                    if dst.exists() and not src.exists():
                        src.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(dst), str(src))
                        reverted += 1
        else:
            def _undo_remote() -> int:
                cnt = 0
                with connection_manager.open_ftp("ftpdll") as cli:
                    for op in reversed(ops):
                        if op["action"] == "move":
                            try:
                                cli.rename(op["dest"], op["source"])
                                cnt += 1
                            except Exception:
                                pass
                return cnt
            reverted = await asyncio.to_thread(_undo_remote)
        db.execute("UPDATE organizer_history SET undone = 1 WHERE id = ?", (history_id,))
        log_event("activity", f"Undid organizer batch {history_id}: {reverted} item(s) restored")
        return {"ok": True, "reverted": reverted}


organizer_service = OrganizerService()
