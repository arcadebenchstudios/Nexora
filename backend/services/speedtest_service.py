"""FTP Transfer Speed Test: measures real console upload/download throughput with guaranteed cleanup."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from backend.core import config
from backend.core.database import db
from backend.core.events import event_bus
from backend.core.logger import log_event
from backend.protocols.ftp_client import is_protected_flash_path
from backend.services.connection_manager import connection_manager


class SpeedtestService:
    """Runs FTPDLL / Aurora FTP upload & download throughput benchmarks with temp file cleanup."""

    def __init__(self) -> None:
        self._running = False
        self._cancel = False

    @property
    def is_running(self) -> bool:
        return self._running

    def cancel(self) -> None:
        self._cancel = True

    def history(self, limit: int = 30) -> list[dict[str, Any]]:
        rows = db.query("SELECT * FROM speedtest_history ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 100)),))
        for r in rows:
            r["samples"] = json.loads(r.pop("samples_json") or "[]")
        return rows

    async def run_test(
        self,
        *,
        size_mb: int = 8,
        device: str = "Hdd1:",
        method: str = "ftpdll",
        include_download: bool = True,
    ) -> dict[str, Any]:
        if self._running:
            raise RuntimeError("A speed test is already running.")
        if is_protected_flash_path(device):
            raise PermissionError("Refusing to run speed test on protected Flash partition.")

        size_mb = max(1, min(64, int(size_mb)))
        total_bytes = size_mb * 1024 * 1024
        self._running = True
        self._cancel = False

        # Check cached free space warning
        warning = ""
        cached = db.query_one("SELECT free_bytes FROM storage_cache WHERE lower(device_name)=lower(?)", (device,))
        if cached and cached.get("free_bytes") is not None and cached["free_bytes"] < total_bytes * 2:
            raise OSError(
                f"Insufficient free space on {device} for a {size_mb} MB test file "
                f"({cached['free_bytes'] / (1024*1024):.1f} MB free)."
            )

        sid = f"spd-{secrets.token_hex(5)}"
        local_src = config.SPEEDTEST_DIR / f"{sid}_up.bin"
        local_dl = config.SPEEDTEST_DIR / f"{sid}_dl.bin"
        test_dir = f"{device.rstrip(':/\\')}:\\_nexora_speedtest"
        remote_file = f"{test_dir}\\{sid}.bin"
        samples: list[dict[str, Any]] = []
        cleanup_ok = True
        cleanup_err = ""
        is_sim = connection_manager.is_simulation

        try:
            # Generate dummy random file so compression cannot skew results
            with local_src.open("wb") as wf:
                remaining = total_bytes
                while remaining > 0:
                    chunk = min(remaining, 1024 * 1024)
                    wf.write(os.urandom(chunk))
                    remaining -= chunk

            def _bench() -> dict[str, Any]:
                nonlocal cleanup_ok, cleanup_err
                up_avg = up_peak = up_elapsed = 0.0
                dl_avg = dl_peak = dl_elapsed = None
                used_method = method

                with connection_manager.open_ftp(method) as cli:
                    used_method = cli.cfg.method
                    try:
                        cli.makedirs(test_dir)
                        # Upload benchmark
                        t0 = time.perf_counter()
                        last_t = t0
                        last_b = 0

                        def _up_cb(sent: int, avg_bps: float) -> None:
                            nonlocal last_t, last_b, up_peak
                            if self._cancel:
                                raise InterruptedError("Speed test cancelled")
                            now = time.perf_counter()
                            dt = max(0.001, now - last_t)
                            inst = (sent - last_b) / dt
                            last_t = now
                            last_b = sent
                            up_peak = max(up_peak, inst, avg_bps)
                            sample = {
                                "phase": "upload",
                                "t": round(now - t0, 2),
                                "bps": round(inst, 1),
                                "avg_bps": round(avg_bps, 1),
                                "pct": round(sent / total_bytes * 100, 1),
                            }
                            samples.append(sample)
                            event_bus.emit_threadsafe("speedtest_sample", {"id": sid, "sample": sample})

                        cli.upload_file(local_src, remote_file, progress_cb=_up_cb)
                        up_elapsed = max(0.001, time.perf_counter() - t0)
                        up_avg = total_bytes / up_elapsed
                        up_peak = max(up_peak, up_avg)

                        # Optional download benchmark
                        if include_download and not self._cancel:
                            t1 = time.perf_counter()
                            last_t = t1
                            last_b = 0
                            peak_d = 0.0

                            def _dl_cb(got: int, avg_bps: float) -> None:
                                nonlocal last_t, last_b, peak_d
                                if self._cancel:
                                    raise InterruptedError("Speed test cancelled")
                                now = time.perf_counter()
                                dt = max(0.001, now - last_t)
                                inst = (got - last_b) / dt
                                last_t = now
                                last_b = got
                                peak_d = max(peak_d, inst, avg_bps)
                                sample = {
                                    "phase": "download",
                                    "t": round(now - t1, 2),
                                    "bps": round(inst, 1),
                                    "avg_bps": round(avg_bps, 1),
                                    "pct": round(got / total_bytes * 100, 1),
                                }
                                samples.append(sample)
                                event_bus.emit_threadsafe("speedtest_sample", {"id": sid, "sample": sample})

                            cli.download_file(remote_file, local_dl, progress_cb=_dl_cb)
                            dl_elapsed = max(0.001, time.perf_counter() - t1)
                            dl_avg = total_bytes / dl_elapsed
                            dl_peak = max(peak_d, dl_avg)
                    finally:
                        # Always attempt cleanup of temporary remote test file and folder
                        try:
                            cli.delete_file(remote_file)
                        except Exception as ce:
                            # File may never have been created if upload failed early
                            if cli.exists(remote_file):
                                cleanup_ok = False
                                cleanup_err = f"Could not delete remote test file {remote_file}: {ce}"
                        try:
                            rem = cli.list_dir(test_dir)
                            if not rem:
                                cli.ftp.rmd(cli._map_path_for_server(test_dir))
                        except Exception:
                            pass

                return {
                    "method": used_method,
                    "upload_avg_bps": round(up_avg, 1),
                    "upload_peak_bps": round(up_peak, 1),
                    "upload_elapsed_sec": round(up_elapsed, 3),
                    "download_avg_bps": round(dl_avg, 1) if dl_avg is not None else None,
                    "download_peak_bps": round(dl_peak, 1) if dl_peak is not None else None,
                    "download_elapsed_sec": round(dl_elapsed, 3) if dl_elapsed is not None else None,
                }

            metrics = await asyncio.to_thread(_bench)
            console = connection_manager.get_console_row()
            now = time.time()
            db.execute(
                """
                INSERT INTO speedtest_history (
                    id, console_id, method, device, file_size_bytes,
                    upload_avg_bps, upload_peak_bps, upload_elapsed_sec,
                    download_avg_bps, download_peak_bps, download_elapsed_sec,
                    cleanup_ok, cleanup_error, samples_json, is_simulation, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    sid, console["id"], metrics["method"], device, total_bytes,
                    metrics["upload_avg_bps"], metrics["upload_peak_bps"], metrics["upload_elapsed_sec"],
                    metrics["download_avg_bps"], metrics["download_peak_bps"], metrics["download_elapsed_sec"],
                    1 if cleanup_ok else 0, cleanup_err, json.dumps(samples[-160:]), 1 if is_sim else 0, now,
                ),
            )
            result = {
                "id": sid,
                "device": device,
                "file_size_bytes": total_bytes,
                "cleanup_ok": cleanup_ok,
                "cleanup_error": cleanup_err,
                "warning": warning,
                "is_simulation": is_sim,
                "samples": samples[-160:],
                "created_at": now,
                **metrics,
            }
            log_event(
                "connection",
                f"FTP speed test ({metrics['method'].upper()}, {size_mb} MB on {device}): "
                f"UP {metrics['upload_avg_bps'] / (1024*1024):.2f} MB/s"
                + (f", DOWN {metrics['download_avg_bps'] / (1024*1024):.2f} MB/s" if metrics["download_avg_bps"] else "")
                + (" [SIMULATION]" if is_sim else ""),
            )
            event_bus.emit_threadsafe("speedtest_completed", result)
            return result
        finally:
            self._running = False
            for lp in (local_src, local_dl):
                try:
                    if lp.exists():
                        lp.unlink()
                except OSError:
                    pass


speedtest_service = SpeedtestService()
