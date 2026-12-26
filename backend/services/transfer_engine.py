"""Shared concurrent transfer engine with pause/resume/cancel, retry, verification, and history."""
from __future__ import annotations

import asyncio
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from backend.core.database import db
from backend.core.events import event_bus
from backend.core.logger import log_event
from backend.protocols.ftp_client import is_protected_flash_path, to_xbox_path
from backend.services.connection_manager import connection_manager
from backend.services.notification_service import notify


class TransferEngine:
    """Bounded-concurrency upload/download queue shared across all Nexora modules."""

    def __init__(self) -> None:
        self._running_tasks: dict[str, asyncio.Task[Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._pause_events: dict[str, threading.Event] = {}
        self._scheduler_task: asyncio.Task[Any] | None = None
        self._wakeup = asyncio.Event()
        self._stopped = False

    def start(self) -> None:
        # Recover any interrupted transfers left active from a crash/restart
        recovered = db.execute(
            """
            UPDATE transfers SET status = 'queued', speed_bps = 0, updated_at = ?
            WHERE status = 'active'
            """,
            (time.time(),),
        )
        if recovered:
            log_event("transfer", f"Recovered {recovered} interrupted transfer(s) back to queue", "WARNING")
        self._stopped = False
        if self._scheduler_task is None or self._scheduler_task.done():
            self._scheduler_task = asyncio.create_task(self._scheduler_loop())

    async def stop(self) -> None:
        self._stopped = True
        for ev in self._pause_events.values():
            ev.set()
        self._wakeup.set()
        if self._scheduler_task:
            self._scheduler_task.cancel()
            try:
                await self._scheduler_task
            except (asyncio.CancelledError, Exception):
                pass
        for t in list(self._running_tasks.values()):
            t.cancel()

    def enqueue(
        self,
        *,
        direction: str,
        source_path: str,
        dest_path: str,
        filename: str | None = None,
        total_bytes: int | None = None,
        method: str = "auto",
        overwrite_policy: str | None = None,
        source_module: str = "file_manager",
        group_id: str = "",
        verify_integrity: bool | None = None,
    ) -> dict[str, Any]:
        if direction not in ("upload", "download"):
            raise ValueError("direction must be 'upload' or 'download'")
        if direction == "upload" and is_protected_flash_path(dest_path):
            raise PermissionError("Refusing to queue upload to protected Flash/SysExt partition.")

        tcfg = db.get_setting("transfers", {})
        if overwrite_policy is None:
            overwrite_policy = tcfg.get("default_overwrite", "ask")
        if verify_integrity is None:
            verify_integrity = bool(tcfg.get("verify_size", True))
        if total_bytes is None and direction == "upload":
            p = Path(source_path)
            total_bytes = p.stat().st_size if p.is_file() else 0
        total_bytes = int(total_bytes or 0)

        choice = connection_manager.select_transfer_method(method, total_bytes)
        chosen_method = choice["method"]
        fname = filename or Path(source_path.replace("\\", "/")).name
        tid = f"trf-{secrets.token_hex(6)}"
        now = time.time()
        console = connection_manager.get_console_row()
        db.execute(
            """
            INSERT INTO transfers (
                id, console_id, direction, source_path, dest_path, filename,
                total_bytes, transferred_bytes, status, method, overwrite_policy,
                verify_integrity, verified, source_module, group_id, speed_bps,
                retries, max_retries, error_message, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'queued', ?, ?, ?, 0, ?, ?, 0, 0, ?, '', ?, ?)
            """,
            (
                tid,
                console["id"],
                direction,
                source_path,
                to_xbox_path(dest_path) if direction == "upload" else dest_path,
                fname,
                total_bytes,
                chosen_method,
                overwrite_policy,
                1 if verify_integrity else 0,
                source_module,
                group_id,
                int(tcfg.get("max_retries", 3)),
                now,
                now,
            ),
        )
        row = self.get_transfer(tid)
        assert row is not None
        log_event(
            "transfer",
            f"Queued {direction}: {fname} ({chosen_method.upper()})",
            details={"id": tid, "source_module": source_module, "method_reason": choice.get("reason")},
        )
        event_bus.emit_threadsafe("transfer_updated", row)
        self._wakeup.set()
        return row

    def get_transfer(self, transfer_id: str) -> dict[str, Any] | None:
        row = db.query_one("SELECT * FROM transfers WHERE id = ?", (transfer_id,))
        return self._enrich(row) if row else None

    @staticmethod
    def _enrich(row: dict[str, Any]) -> dict[str, Any]:
        total = max(0, int(row.get("total_bytes") or 0))
        done = max(0, int(row.get("transferred_bytes") or 0))
        speed = float(row.get("speed_bps") or 0)
        row["progress_pct"] = round(min(100.0, (done / total * 100.0)), 1) if total > 0 else (100.0 if row["status"] == "completed" else 0.0)
        row["eta_sec"] = round((total - done) / speed, 1) if (speed > 0 and total > done) else None
        return row

    def list_transfers(
        self,
        *,
        direction: str | None = None,
        status: str | None = None,
        limit: int = 150,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if direction and direction in ("upload", "download"):
            clauses.append("direction = ?")
            params.append(direction)
        if status and status != "all":
            if status == "active_queue":
                clauses.append("status IN ('queued', 'active', 'paused')")
            elif status == "history":
                clauses.append("status IN ('completed', 'failed', 'cancelled')")
            else:
                clauses.append("status = ?")
                params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        rows = db.query(f"SELECT * FROM transfers {where} ORDER BY created_at DESC LIMIT ?", tuple(params))
        return [self._enrich(r) for r in rows]

    def summary(self) -> dict[str, Any]:
        rows = self.list_transfers(status="active_queue", limit=300)
        uploads = [r for r in rows if r["direction"] == "upload"]
        downloads = [r for r in rows if r["direction"] == "download"]
        total_bytes = sum(r["total_bytes"] for r in rows)
        done_bytes = sum(r["transferred_bytes"] for r in rows)
        speed = sum(r["speed_bps"] for r in rows if r["status"] == "active")
        return {
            "active_count": sum(1 for r in rows if r["status"] == "active"),
            "queued_count": sum(1 for r in rows if r["status"] == "queued"),
            "paused_count": sum(1 for r in rows if r["status"] == "paused"),
            "upload_count": len(uploads),
            "download_count": len(downloads),
            "total_bytes": total_bytes,
            "transferred_bytes": done_bytes,
            "overall_pct": round(done_bytes / total_bytes * 100.0, 1) if total_bytes > 0 else 0.0,
            "total_speed_bps": speed,
            "eta_sec": round((total_bytes - done_bytes) / speed, 1) if (speed > 0 and total_bytes > done_bytes) else None,
        }

    def pause(self, transfer_id: str) -> dict[str, Any] | None:
        ev = self._pause_events.get(transfer_id)
        if ev:
            ev.set()
        db.execute(
            "UPDATE transfers SET status = 'paused', speed_bps = 0, updated_at = ? WHERE id = ? AND status IN ('queued', 'active')",
            (time.time(), transfer_id),
        )
        row = self.get_transfer(transfer_id)
        if row:
            event_bus.emit_threadsafe("transfer_updated", row)
        return row

    def resume(self, transfer_id: str) -> dict[str, Any] | None:
        db.execute(
            "UPDATE transfers SET status = 'queued', error_message = '', updated_at = ? WHERE id = ? AND status IN ('paused', 'failed')",
            (time.time(), transfer_id),
        )
        row = self.get_transfer(transfer_id)
        if row:
            event_bus.emit_threadsafe("transfer_updated", row)
            self._wakeup.set()
        return row

    def cancel(self, transfer_id: str) -> dict[str, Any] | None:
        ev = self._cancel_events.get(transfer_id)
        if ev:
            ev.set()
        db.execute(
            "UPDATE transfers SET status = 'cancelled', speed_bps = 0, updated_at = ? WHERE id = ? AND status IN ('queued', 'active', 'paused')",
            (time.time(), transfer_id),
        )
        row = self.get_transfer(transfer_id)
        if row:
            event_bus.emit_threadsafe("transfer_updated", row)
        return row

    def clear_history(self) -> int:
        return db.execute("DELETE FROM transfers WHERE status IN ('completed', 'failed', 'cancelled')")

    async def _scheduler_loop(self) -> None:
        while not self._stopped:
            try:
                tcfg = db.get_setting("transfers", {})
                max_conc = max(1, min(6, int(tcfg.get("max_concurrent", 2))))
                # Clean finished tasks
                done_ids = [k for k, t in self._running_tasks.items() if t.done()]
                for k in done_ids:
                    self._running_tasks.pop(k, None)
                    self._cancel_events.pop(k, None)
                    self._pause_events.pop(k, None)

                slots = max_conc - len(self._running_tasks)
                if slots > 0:
                    queued = db.query(
                        "SELECT id FROM transfers WHERE status = 'queued' ORDER BY created_at ASC LIMIT ?",
                        (slots,),
                    )
                    for q in queued:
                        tid = q["id"]
                        if tid in self._running_tasks:
                            continue
                        cancel_ev = threading.Event()
                        pause_ev = threading.Event()
                        self._cancel_events[tid] = cancel_ev
                        self._pause_events[tid] = pause_ev
                        self._running_tasks[tid] = asyncio.create_task(
                            self._run_transfer(tid, cancel_ev, pause_ev)
                        )
                self._wakeup.clear()
                try:
                    await asyncio.wait_for(self._wakeup.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
            except asyncio.CancelledError:
                break
            except Exception as err:
                log_event("transfer", f"Transfer scheduler error: {err}", "ERROR")
                await asyncio.sleep(1.5)

    async def _run_transfer(
        self,
        tid: str,
        cancel_ev: threading.Event,
        pause_ev: threading.Event,
    ) -> None:
        row = db.query_one("SELECT * FROM transfers WHERE id = ?", (tid,))
        if not row:
            return
        now = time.time()
        db.execute(
            "UPDATE transfers SET status = 'active', started_at = COALESCE(started_at, ?), updated_at = ? WHERE id = ?",
            (now, now, tid),
        )
        tcfg = db.get_setting("transfers", {})
        chunk_size = max(16384, min(524288, int(tcfg.get("chunk_size_kb", 64)) * 1024))
        last_db_write = 0.0

        def _on_progress(done: int, speed: float) -> None:
            nonlocal last_db_write
            ts = time.time()
            if ts - last_db_write < 0.18:
                return
            last_db_write = ts
            db.execute(
                "UPDATE transfers SET transferred_bytes = ?, speed_bps = ?, updated_at = ? WHERE id = ?",
                (done, speed, ts, tid),
            )
            cur = self.get_transfer(tid)
            if cur:
                event_bus.emit_threadsafe("transfer_updated", cur)

        def _execute_sync() -> tuple[int, str, bool]:
            used_method = row["method"]
            resume_off = int(row.get("transferred_bytes") or 0) if tcfg.get("auto_resume", True) else 0
            with connection_manager.open_ftp(row["method"]) as cli:
                used_method = cli.cfg.method
                if row["direction"] == "upload":
                    src = Path(row["source_path"])
                    if not src.is_file():
                        raise FileNotFoundError(f"Local source missing: {src}")
                    total = src.stat().st_size
                    if row["total_bytes"] != total:
                        db.execute("UPDATE transfers SET total_bytes = ? WHERE id = ?", (total, tid))
                    if resume_off >= total:
                        resume_off = 0
                    if row["overwrite_policy"] == "skip" and cli.exists(row["dest_path"]):
                        return total, used_method, True
                    written = cli.upload_file(
                        src,
                        row["dest_path"],
                        resume_offset=resume_off,
                        chunk_size=chunk_size,
                        progress_cb=_on_progress,
                        cancel_event=cancel_ev,
                        pause_event=pause_ev,
                    )
                    verified = False
                    if row["verify_integrity"]:
                        rsize = cli.get_size(row["dest_path"])
                        verified = rsize is not None and rsize == total
                        if rsize is not None and rsize != total:
                            raise IOError(f"Integrity size mismatch: expected {total} bytes, console reports {rsize} bytes")
                    return written, used_method, verified
                else:
                    dest = Path(row["dest_path"])
                    if row["overwrite_policy"] == "skip" and dest.exists():
                        return dest.stat().st_size, used_method, True
                    rsize = cli.get_size(row["source_path"])
                    if rsize is not None:
                        db.execute("UPDATE transfers SET total_bytes = ? WHERE id = ?", (rsize, tid))
                    if dest.exists() and resume_off > 0 and resume_off != dest.stat().st_size:
                        resume_off = dest.stat().st_size if (rsize and dest.stat().st_size < rsize) else 0
                    elif not dest.exists():
                        resume_off = 0
                    got = cli.download_file(
                        row["source_path"],
                        dest,
                        resume_offset=resume_off,
                        chunk_size=chunk_size,
                        progress_cb=_on_progress,
                        cancel_event=cancel_ev,
                        pause_event=pause_ev,
                    )
                    verified = False
                    if row["verify_integrity"]:
                        actual = dest.stat().st_size if dest.exists() else -1
                        verified = rsize is None or actual == rsize
                        if rsize is not None and actual != rsize:
                            raise IOError(f"Integrity size mismatch: expected {rsize} bytes, got {actual} bytes")
                    return got, used_method, verified

        try:
            transferred, used_method, verified = await asyncio.to_thread(_execute_sync)
            done_ts = time.time()
            db.execute(
                """
                UPDATE transfers SET status = 'completed', transferred_bytes = ?, total_bytes = MAX(total_bytes, ?),
                    method = ?, verified = ?, speed_bps = 0, error_message = '', completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (transferred, transferred, used_method, 1 if verified else 0, done_ts, done_ts, tid),
            )
            fin = self.get_transfer(tid)
            if fin:
                event_bus.emit_threadsafe("transfer_updated", fin)
            log_event(
                "transfer",
                f"Completed {row['direction']}: {row['filename']} ({transferred} B via {used_method.upper()})",
                details={"verified": verified, "source_module": row["source_module"]},
            )
            if row["source_module"] not in ("speedtest", "quickinstall_internal"):
                notify(
                    "transfer_success",
                    f"{row['direction'].title()} Complete",
                    f"{row['filename']} finished via {used_method.upper()}.",
                    level="success",
                    target_view="transfers",
                )
        except InterruptedError as err:
            status = "cancelled" if cancel_ev.is_set() else "paused"
            db.execute(
                "UPDATE transfers SET status = ?, speed_bps = 0, error_message = ?, updated_at = ? WHERE id = ?",
                (status, str(err), time.time(), tid),
            )
            cur = self.get_transfer(tid)
            if cur:
                event_bus.emit_threadsafe("transfer_updated", cur)
        except Exception as err:
            retries = int(row.get("retries") or 0)
            max_retries = int(row.get("max_retries") or 3)
            if retries < max_retries and not cancel_ev.is_set() and not pause_ev.is_set():
                db.execute(
                    "UPDATE transfers SET status = 'queued', retries = ?, speed_bps = 0, error_message = ?, updated_at = ? WHERE id = ?",
                    (retries + 1, f"Retry {retries + 1}/{max_retries}: {err}", time.time(), tid),
                )
                log_event("transfer", f"Retrying {row['filename']} ({retries + 1}/{max_retries}): {err}", "WARNING")
                await asyncio.sleep(min(4.0, 1.0 + retries))
                self._wakeup.set()
            else:
                db.execute(
                    "UPDATE transfers SET status = 'failed', speed_bps = 0, error_message = ?, updated_at = ? WHERE id = ?",
                    (str(err), time.time(), tid),
                )
                cur = self.get_transfer(tid)
                if cur:
                    event_bus.emit_threadsafe("transfer_updated", cur)
                log_event("transfer", f"Transfer failed for {row['filename']}: {err}", "ERROR")
                notify(
                    "transfer_failed",
                    f"{row['direction'].title()} Failed",
                    f"{row['filename']}: {err}",
                    level="error",
                    target_view="transfers",
                )


transfer_engine = TransferEngine()
