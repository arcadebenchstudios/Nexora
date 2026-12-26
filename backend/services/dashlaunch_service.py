"""DashLaunch Manager: lossless launch.ini editing, plugin slots, missing-file checks, backups."""
from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
from typing import Any

from backend.core.database import db
from backend.core.events import event_bus
from backend.core.locks import lock_manager
from backend.core.logger import log_event
from backend.protocols.dashlaunch_ini import (
    DASHLAUNCH_OPTION_CATALOG,
    apply_launch_ini_updates,
    diff_launch_ini,
    is_valid_xbox_path,
    parse_launch_ini,
    validate_launch_ini,
)
from backend.services.connection_manager import connection_manager
from backend.services.notification_service import notify


class DashLaunchService:
    """Safe DashLaunch 3.21 configuration and plugin slot manager."""

    def _ini_path(self) -> str:
        return db.get_setting("storage", {}).get("dashlaunch_ini_path", "Hdd1:\\launch.ini")

    def catalog(self) -> dict[str, Any]:
        return DASHLAUNCH_OPTION_CATALOG

    async def load_config(self) -> dict[str, Any]:
        ini_path = self._ini_path()

        def _fetch() -> tuple[str, list[dict[str, Any]], list[str]]:
            with connection_manager.open_ftp("ftpdll") as cli:
                raw_bytes = cli.read_bytes(ini_path)
                text = raw_bytes.decode("utf-8", errors="replace")
                parsed = parse_launch_ini(text)
                plugin_status: list[dict[str, Any]] = []
                for p in parsed["plugins"]:
                    path = p["path"].strip()
                    exists = None
                    valid_path = is_valid_xbox_path(path)
                    if path and valid_path:
                        exists = cli.exists(path)
                    plugin_status.append(
                        {
                            "slot": p["slot"],
                            "key": p["key"],
                            "path": path,
                            "valid_path": valid_path,
                            "exists_on_console": exists,
                            "missing": bool(path and valid_path and not exists),
                        }
                    )
                available_plugins: list[str] = []
                try:
                    for e in cli.list_dir("Hdd1:\\Plugins"):
                        if not e.is_dir and e.name.lower().endswith(".xex"):
                            available_plugins.append(e.path)
                except Exception:
                    pass
                return text, plugin_status, available_plugins

        text, plugin_status, available_plugins = await asyncio.to_thread(_fetch)
        parsed = parse_launch_ini(text)
        validation = validate_launch_ini(text)
        backups = self.list_backups()
        return {
            "remote_path": ini_path,
            "raw": text,
            "sha256": parsed["sha256"],
            "sections": parsed["sections"],
            "section_order": parsed["section_order"],
            "settings": parsed["settings"],
            "quick_launch": parsed["quick_launch"],
            "paths_section_name": parsed.get("paths_section_name", "Paths"),
            "externals": parsed.get("externals", {}),
            "plugins": plugin_status,
            "available_plugins": available_plugins,
            "unknown_sections": parsed["unknown_sections"],
            "unknown_keys": parsed["unknown_keys"],
            "validation": validation,
            "catalog": DASHLAUNCH_OPTION_CATALOG,
            "backups": backups,
            "source_of_truth": "simulation" if connection_manager.is_simulation else "console_live",
        }

    def list_backups(self, limit: int = 30) -> list[dict[str, Any]]:
        rows = db.query(
            "SELECT id, label, remote_path, sha256, reason, created_at FROM dashlaunch_backups ORDER BY created_at DESC LIMIT ?",
            (max(1, min(limit, 100)),),
        )
        return rows

    def get_backup(self, backup_id: str) -> dict[str, Any] | None:
        return db.query_one("SELECT * FROM dashlaunch_backups WHERE id = ?", (backup_id,))

    def _save_backup(self, remote_path: str, content: str, reason: str, label: str = "") -> dict[str, Any]:
        console = connection_manager.get_console_row()
        bid = f"dlb-{secrets.token_hex(5)}"
        sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
        now = time.time()
        db.execute(
            """
            INSERT INTO dashlaunch_backups (id, console_id, label, remote_path, content, sha256, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (bid, console["id"], label or reason, remote_path, content, sha, reason, now),
        )
        return {"id": bid, "sha256": sha, "reason": reason, "created_at": now}

    async def preview_updates(self, updates: dict[str, dict[str, str]]) -> dict[str, Any]:
        ini_path = self._ini_path()
        def _fetch() -> str:
            with connection_manager.open_ftp("ftpdll") as cli:
                return cli.read_bytes(ini_path).decode("utf-8", errors="replace")
        current = await asyncio.to_thread(_fetch)
        proposed = apply_launch_ini_updates(current, updates)
        return {
            "diff": diff_launch_ini(current, proposed),
            "proposed_raw": proposed,
            "validation": validate_launch_ini(proposed),
        }

    async def save_updates(
        self,
        *,
        updates: dict[str, dict[str, str]] | None = None,
        raw_text: str | None = None,
        label: str = "",
    ) -> dict[str, Any]:
        ini_path = self._ini_path()
        async with lock_manager.acquire(ini_path, "DashLaunch Save"):
            def _fetch_cur() -> str:
                with connection_manager.open_ftp("ftpdll") as cli:
                    return cli.read_bytes(ini_path).decode("utf-8", errors="replace")

            current = await asyncio.to_thread(_fetch_cur)
            if raw_text is not None:
                proposed = raw_text
            elif updates is not None:
                proposed = apply_launch_ini_updates(current, updates)
            else:
                raise ValueError("Provide either structured 'updates' or 'raw_text'.")

            validation = validate_launch_ini(proposed)
            if not validation["valid"]:
                return {"ok": False, "validation": validation, "error": "Validation failed; launch.ini was not modified."}

            # Always back up current console launch.ini before modifying!
            backup = self._save_backup(ini_path, current, "auto_before_save", label=label)
            data_bytes = proposed.encode("utf-8")
            expected_sha = hashlib.sha256(data_bytes).hexdigest()

            def _write_and_verify() -> bool:
                with connection_manager.open_ftp("ftpdll") as cli:
                    cli.write_bytes(ini_path, data_bytes)
                    readback = cli.read_bytes(ini_path)
                    actual_sha = hashlib.sha256(readback).hexdigest()
                    if actual_sha != expected_sha:
                        raise IOError("Read-back verification failed: console launch.ini checksum mismatch after write.")
                    return True

            await asyncio.to_thread(_write_and_verify)
            log_event("dashlaunch", f"Saved and verified {ini_path} (backup {backup['id']})", details={"sha256": expected_sha})
            notify(
                "dashlaunch",
                "DashLaunch Updated",
                f"Saved and verified {ini_path}. Reboot console if plugin changes should take effect.",
                level="success",
                target_view="dashlaunch",
            )
            event_bus.emit_threadsafe("dashlaunch_updated", {"path": ini_path, "backup_id": backup["id"]})
            return {"ok": True, "backup": backup, "sha256": expected_sha, "validation": validation}

    async def restore_backup(self, backup_id: str) -> dict[str, Any]:
        bk = self.get_backup(backup_id)
        if not bk:
            raise FileNotFoundError("Backup not found")
        return await self.save_updates(raw_text=bk["content"], label=f"restore:{backup_id}")

    async def upload_plugin(self, filename: str, content: bytes, slot: int | None = None) -> dict[str, Any]:
        if not filename.lower().endswith(".xex"):
            raise ValueError("DashLaunch plugins must be .xex files.")
        safe = filename.replace("/", "\\").split("\\")[-1]
        remote = f"Hdd1:\\Plugins\\{safe}"
        async with lock_manager.acquire(remote, f"Upload plugin {safe}"):
            def _push() -> None:
                with connection_manager.open_ftp("ftpdll") as cli:
                    cli.write_bytes(remote, content)
                    if cli.get_size(remote) not in (None, len(content)):
                        raise IOError("Plugin upload verification mismatch.")
            await asyncio.to_thread(_push)
        if slot and 1 <= int(slot) <= 5:
            await self.save_updates(updates={"Plugins": {f"plugin{int(slot)}": remote}}, label=f"plugin{slot}:{safe}")
        log_event("dashlaunch", f"Uploaded plugin {safe} to {remote}")
        return {"ok": True, "remote_path": remote, "slot": slot}

    async def get_cached_plugins_summary(self) -> list[dict[str, Any]]:
        try:
            cfg = await self.load_config()
            return [p for p in cfg["plugins"] if p["path"]]
        except Exception:
            return []


dashlaunch_service = DashLaunchService()
