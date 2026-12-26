"""Storage Manager: drive stats, treemap tree, large files, duplicate detector, uninstall recommendations."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import defaultdict
from typing import Any

from backend.core.database import db
from backend.core.events import event_bus
from backend.core.logger import log_event
from backend.protocols.ftp_client import join_remote, to_xbox_path
from backend.services.connection_manager import connection_manager
from backend.services.game_service import game_service
from backend.services.notification_service import notify


class StorageService:
    """Console storage analyzer without any destructive formatting or health-check tools."""

    def get_cached_summary(self) -> dict[str, Any]:
        console = connection_manager.get_console_row()
        rows = db.query("SELECT * FROM storage_cache WHERE console_id = ? ORDER BY device_name", (console["id"],))
        low_cfg = db.get_setting("storage", {})
        low_gb = float(low_cfg.get("low_space_warning_gb", 10.0))
        low_pct = float(low_cfg.get("low_space_warning_pct", 10.0))
        devices: list[dict[str, Any]] = []
        for r in rows:
            total = r.get("total_bytes")
            free = r.get("free_bytes")
            used = r.get("used_bytes")
            pct_used = round(used / total * 100.0, 1) if (total and used is not None and total > 0) else None
            pct_free = round(free / total * 100.0, 1) if (total and free is not None and total > 0) else None
            is_low = False
            if free is not None and (free / (1024**3) < low_gb):
                is_low = True
            if pct_free is not None and pct_free < low_pct:
                is_low = True
            devices.append(
                {
                    "device_name": r["device_name"],
                    "total_bytes": total,
                    "used_bytes": used,
                    "free_bytes": free,
                    "pct_used": pct_used,
                    "pct_free": pct_free,
                    "is_low": is_low,
                    "size_source": r["size_source"],
                    "updated_at": r["updated_at"],
                    "large_files": json.loads(r.get("large_files_json") or "[]"),
                    "duplicates": json.loads(r.get("duplicates_json") or "[]"),
                }
            )
        return {"devices": devices, "low_warning_gb": low_gb, "low_warning_pct": low_pct}

    def get_device_tree(self, device_name: str) -> dict[str, Any]:
        console = connection_manager.get_console_row()
        norm = device_name if device_name.endswith(":") else f"{device_name}:"
        row = db.query_one(
            "SELECT * FROM storage_cache WHERE console_id = ? AND lower(device_name) = lower(?)",
            (console["id"], norm),
        )
        if not row:
            return {"name": norm, "path": f"{norm}\\", "size": 0, "children": [], "updated_at": None}
        tree = json.loads(row.get("tree_json") or "{}")
        return {
            "device_name": row["device_name"],
            "total_bytes": row.get("total_bytes"),
            "used_bytes": row.get("used_bytes"),
            "free_bytes": row.get("free_bytes"),
            "size_source": row["size_source"],
            "updated_at": row["updated_at"],
            "tree": tree,
            "large_files": json.loads(row.get("large_files_json") or "[]"),
            "duplicates": json.loads(row.get("duplicates_json") or "[]"),
        }

    async def analyze_device(self, device_name: str | None = None, max_depth: int = 4) -> dict[str, Any]:
        """Recursively scan console storage device(s) to build treemap, large-file & duplicate data."""
        console = connection_manager.get_console_row()
        # Also note Aurora's real path when analyzing; keep max_depth bounded on real HDDs
        nova_drives: dict[str, dict[str, Any]] = {}
        sys_info = connection_manager.status.get("system_info") or {}
        for drv in (sys_info.get("system") or {}).get("drives", []) if isinstance(sys_info.get("system"), dict) else []:
            nm = str(drv.get("name", "")).rstrip(":\\/").lower()
            if nm:
                nova_drives[nm] = drv

        def _scan() -> list[dict[str, Any]]:
            results: list[dict[str, Any]] = []
            with connection_manager.open_ftp("ftpdll") as cli:
                root_entries = cli.list_dir("/")
                target_drives = [e.name for e in root_entries if e.is_dir]
                if device_name:
                    want = device_name.rstrip(":\\/").lower()
                    target_drives = [d for d in target_drives if d.rstrip(":").lower() == want] or [device_name.rstrip(":\\/")]

                for drv_name in target_drives:
                    drv_clean = drv_name.rstrip(":")
                    if drv_clean.lower() in ("flash", "fflash", "sysext", "system", "fhddsysex", "fintmusys", "fintmusysex", "nand", "game"):
                        # Skip protected/virtual system partitions during recursive scan
                        continue
                    drv_label = f"{drv_clean}:"
                    all_files: list[dict[str, Any]] = []

                    def _walk(path: str, depth: int) -> dict[str, Any]:
                        node_name = path.replace("\\", "/").rstrip("/").split("/")[-1] or drv_label
                        node: dict[str, Any] = {
                            "name": node_name,
                            "path": to_xbox_path(path),
                            "is_dir": True,
                            "size": 0,
                            "children": [],
                        }
                        if depth > max_depth:
                            return node
                        try:
                            entries = cli.list_dir(path)
                        except Exception:
                            return node
                        for e in entries:
                            if e.is_dir:
                                child = _walk(e.path, depth + 1)
                                node["size"] += child["size"]
                                node["children"].append(child)
                            else:
                                fnode = {
                                    "name": e.name,
                                    "path": e.path,
                                    "is_dir": False,
                                    "size": e.size,
                                    "ext": e.name.rsplit(".", 1)[-1].lower() if "." in e.name else "",
                                }
                                node["size"] += e.size
                                node["children"].append(fnode)
                                all_files.append(fnode)
                        node["children"].sort(key=lambda x: x["size"], reverse=True)
                        return node

                    tree = _walk(f"{drv_label}\\", 0)
                    # Large files
                    large_files = sorted(all_files, key=lambda f: f["size"], reverse=True)[:40]

                    # Smart duplicate detection: group by exact size (>0), then hash only colliding small/medium files
                    by_size: dict[int, list[dict[str, Any]]] = defaultdict(list)
                    for f in all_files:
                        if f["size"] > 0:
                            by_size[f["size"]].append(f)
                    duplicates: list[dict[str, Any]] = []
                    for sz, group in by_size.items():
                        if len(group) < 2:
                            continue
                        if sz <= 4 * 1024 * 1024 and len(group) <= 10:
                            by_hash: dict[str, list[dict[str, Any]]] = defaultdict(list)
                            for f in group:
                                try:
                                    # Hash first 256 KB + size for fast low-load duplicate verification
                                    chunk = cli.read_bytes(f["path"], max_bytes=262144)
                                    h = hashlib.sha1(chunk).hexdigest()
                                    by_hash[h].append(f)
                                except Exception:
                                    pass
                            for h, hgroup in by_hash.items():
                                if len(hgroup) > 1:
                                    duplicates.append(
                                        {
                                            "size_bytes": sz,
                                            "wasted_bytes": sz * (len(hgroup) - 1),
                                            "hash_prefix": h[:10],
                                            "verified": "partial_sha1" if sz > 262144 else "exact_sha1",
                                            "files": hgroup,
                                        }
                                    )
                        else:
                            duplicates.append(
                                {
                                    "size_bytes": sz,
                                    "wasted_bytes": sz * (len(group) - 1),
                                    "hash_prefix": "",
                                    "verified": "size_match_only",
                                    "files": group,
                                }
                            )
                    duplicates.sort(key=lambda d: d["wasted_bytes"], reverse=True)

                    nd = nova_drives.get(drv_clean.lower())
                    if nd and nd.get("total"):
                        total_b = int(nd["total"])
                        free_b = int(nd.get("free", max(0, total_b - tree["size"])))
                        used_b = total_b - free_b
                        src = "simulation" if connection_manager.is_simulation else "nova"
                    else:
                        total_b = None
                        free_b = None
                        used_b = tree["size"]
                        src = "simulation" if connection_manager.is_simulation else "scan_sum"

                    results.append(
                        {
                            "device_name": drv_label,
                            "total_bytes": total_b,
                            "used_bytes": used_b,
                            "free_bytes": free_b,
                            "size_source": src,
                            "tree": tree,
                            "large_files": large_files,
                            "duplicates": duplicates[:40],
                        }
                    )
            return results

        scanned = await asyncio.to_thread(_scan)
        now = time.time()
        low_gb = float(db.get_setting("storage", {}).get("low_space_warning_gb", 10.0))
        with db.transaction() as conn:
            for item in scanned:
                conn.execute(
                    """
                    INSERT INTO storage_cache (
                        console_id, device_name, total_bytes, used_bytes, free_bytes,
                        size_source, tree_json, large_files_json, duplicates_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(console_id, device_name) DO UPDATE SET
                        total_bytes=excluded.total_bytes,
                        used_bytes=excluded.used_bytes,
                        free_bytes=excluded.free_bytes,
                        size_source=excluded.size_source,
                        tree_json=excluded.tree_json,
                        large_files_json=excluded.large_files_json,
                        duplicates_json=excluded.duplicates_json,
                        updated_at=excluded.updated_at
                    """,
                    (
                        console["id"],
                        item["device_name"],
                        item["total_bytes"],
                        item["used_bytes"],
                        item["free_bytes"],
                        item["size_source"],
                        json.dumps(item["tree"]),
                        json.dumps(item["large_files"]),
                        json.dumps(item["duplicates"]),
                        now,
                    ),
                )
                if item["free_bytes"] is not None and item["free_bytes"] / (1024**3) < low_gb:
                    notify(
                        "low_storage",
                        f"Low Storage on {item['device_name']}",
                        f"Only {item['free_bytes'] / (1024**3):.1f} GB free remaining.",
                        level="warning",
                        target_view="storage",
                    )

        log_event("sync", f"Analyzed storage for {len(scanned)} device(s): {[i['device_name'] for i in scanned]}")
        event_bus.emit_threadsafe("storage_updated", {"devices": [i["device_name"] for i in scanned]})
        return self.get_cached_summary()

    def uninstall_recommendations(self) -> list[dict[str, Any]]:
        """Transparently rank candidate games for removal, excluding favorites/protected games."""
        games = game_service.list_games()
        now = time.time()
        recs: list[dict[str, Any]] = []
        for g in games:
            if g.get("is_favorite") or g.get("is_protected"):
                continue
            size = int(g.get("size_bytes") or 0)
            last_played = g.get("last_played_at")
            playtime = g.get("playtime_minutes")
            reasons: list[str] = []
            score = 0.0

            size_mb = size / (1024 * 1024)
            if size_mb >= 4000:
                score += 35
                reasons.append(f"Large install ({size_mb / 1024:.1f} GB)")
            elif size_mb >= 1000:
                score += 20
                reasons.append(f"Substantial size ({size_mb / 1024:.1f} GB)")
            elif size_mb > 0:
                score += min(15, size_mb / 50)

            if last_played:
                days_ago = (now - last_played) / 86400
                if days_ago >= 180:
                    score += 35
                    reasons.append(f"Not played in {int(days_ago)} days")
                elif days_ago >= 60:
                    score += 22
                    reasons.append(f"Last played {int(days_ago)} days ago")
                elif days_ago >= 30:
                    score += 10
                    reasons.append(f"Last played {int(days_ago)} days ago")
            else:
                score += 18
                reasons.append("No recorded play history (playtime data unavailable)")

            if playtime is not None and playtime <= 30:
                score += 20
                reasons.append(f"Low recorded playtime ({playtime} min, {g.get('playtime_source')})")
            elif playtime is None:
                score += 5

            if g.get("health_status") == "duplicate":
                score += 30
                reasons.append("Duplicate installation detected")

            if score >= 20:
                recs.append(
                    {
                        "game_id": g["id"],
                        "name": g["name"],
                        "title_id": g.get("title_id", ""),
                        "storage_device": g.get("storage_device", ""),
                        "path": g["path"],
                        "recoverable_bytes": size,
                        "last_played_at": last_played,
                        "playtime_minutes": playtime,
                        "playtime_source": g.get("playtime_source", "unavailable"),
                        "health_status": g.get("health_status", "ok"),
                        "score": round(min(100.0, score), 1),
                        "reasons": reasons,
                    }
                )
        recs.sort(key=lambda x: (x["score"], x["recoverable_bytes"]), reverse=True)
        return recs

    async def move_between_devices(self, source_path: str, dest_dir: str) -> dict[str, Any]:
        """Move a file or folder between console storage devices safely."""
        name = source_path.replace("\\", "/").rstrip("/").split("/")[-1]
        dest_path = join_remote(dest_dir, name)
        def _move() -> str:
            with connection_manager.open_ftp("ftpdll") as cli:
                try:
                    cli.rename(source_path, dest_path)
                    return "rename"
                except Exception:
                    # Fallback cross-device copy-then-delete via temp buffer/local staging
                    import shutil
                    from backend.core import config
                    tmp = config.CACHE_DIR / f"_move_{int(time.time()*1000)}"
                    tmp.mkdir(parents=True, exist_ok=True)
                    try:
                        def _dl_dir(rdir: str, ldir: Path) -> None:
                            ldir.mkdir(parents=True, exist_ok=True)
                            for e in cli.list_dir(rdir):
                                if e.is_dir:
                                    _dl_dir(e.path, ldir / e.name)
                                else:
                                    cli.download_file(e.path, ldir / e.name)
                        def _ul_dir(ldir: Path, rdir: str) -> None:
                            cli.makedirs(rdir)
                            for item in ldir.iterdir():
                                if item.is_dir():
                                    _ul_dir(item, join_remote(rdir, item.name))
                                else:
                                    rp = join_remote(rdir, item.name)
                                    cli.upload_file(item, rp)
                                    rsize = cli.get_size(rp)
                                    if rsize is not None and rsize != item.stat().st_size:
                                        raise IOError(f"Copy verification failed for {item.name}")
                        if cli.get_size(source_path) is not None:
                            lf = tmp / name
                            cli.download_file(source_path, lf)
                            cli.upload_file(lf, dest_path)
                            if cli.get_size(dest_path) != lf.stat().st_size:
                                raise IOError("Move copy verification failed")
                            cli.delete_file(source_path)
                        else:
                            _dl_dir(source_path, tmp / name)
                            _ul_dir(tmp / name, dest_path)
                            cli.delete_tree(source_path)
                        return "copy_verify_delete"
                    finally:
                        shutil.rmtree(tmp, ignore_errors=True)
        how = await asyncio.to_thread(_move)
        log_event("activity", f"Moved '{source_path}' -> '{dest_path}' ({how})")
        await self.analyze_device()
        return {"ok": True, "source": source_path, "dest": dest_path, "method": how}


storage_service = StorageService()
