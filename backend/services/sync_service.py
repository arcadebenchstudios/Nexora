"""Automatic Console Synchronization scheduler with backoff and source-of-truth tracking."""
from __future__ import annotations

import asyncio
import time
from typing import Any

from backend.core.database import db
from backend.core.events import event_bus
from backend.core.logger import log_event
from backend.services.connection_manager import connection_manager
from backend.services.game_service import game_service
from backend.services.notification_service import notify
from backend.services.storage_service import storage_service


class SyncService:
    """Keeps local cache synchronized with console FTPDLL / Aurora state."""

    def __init__(self) -> None:
        self._task: asyncio.Task[Any] | None = None
        self._stopped = False
        self.state: dict[str, Any] = {
            "syncing": False,
            "last_sync_at": None,
            "last_success_at": None,
            "last_error": "",
            "source_of_truth": "cached",
        }

    def start(self) -> None:
        self._stopped = False
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stopped = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    async def run_sync(self, *, manual: bool = False) -> dict[str, Any]:
        if self.state["syncing"]:
            return self.state
        self.state["syncing"] = True
        self.state["last_sync_at"] = time.time()
        event_bus.emit_threadsafe("sync_state", self.state)
        try:
            conn = await connection_manager.probe_all()
            if not conn["connected"]:
                self.state["source_of_truth"] = "cached"
                self.state["last_error"] = "Console unreachable (showing cached data)."
                if manual:
                    notify("sync_failed", "Sync Failed", "Xbox 360 is unreachable. Cached data preserved.", level="warning", target_view="ftpdll")
                return self.state

            cfg = db.get_setting("sync", {})
            lib_res = await game_service.sync_library()
            if cfg.get("sync_storage", True):
                await storage_service.analyze_device()

            now = time.time()
            self.state["last_success_at"] = now
            self.state["last_error"] = ""
            self.state["source_of_truth"] = "simulation" if connection_manager.is_simulation else "console_live"
            console = connection_manager.get_console_row()
            db.execute("UPDATE consoles SET last_synced_at = ? WHERE id = ?", (now, console["id"]))
            return {**self.state, "library": lib_res}
        except Exception as err:
            self.state["last_error"] = str(err)
            log_event("sync", f"Synchronization error: {err}", "ERROR")
            if manual:
                notify("sync_failed", "Sync Error", str(err), level="error", target_view="logs")
            return self.state
        finally:
            self.state["syncing"] = False
            event_bus.emit_threadsafe("sync_state", self.state)

    async def _loop(self) -> None:
        # Initial startup check after short delay so server finishes booting cleanly
        await asyncio.sleep(1.5)
        cfg = db.get_setting("sync", {})
        if cfg.get("enabled", True) and cfg.get("on_startup", True):
            await self.run_sync(manual=False)

        while not self._stopped:
            try:
                cfg = db.get_setting("sync", {})
                interval = max(30, int(cfg.get("interval_sec", 180)))
                await asyncio.sleep(interval)
                if cfg.get("enabled", True):
                    await self.run_sync(manual=False)
            except asyncio.CancelledError:
                break
            except Exception as err:
                log_event("sync", f"Sync loop error: {err}", "ERROR")
                await asyncio.sleep(15.0)


sync_service = SyncService()
