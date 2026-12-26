"""Game Manager service: library sync, XEX metadata, covers, notes, playtime, Aurora launch."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from PIL import Image

from backend.core import config
from backend.core.database import db
from backend.core.events import event_bus
from backend.core.locks import lock_manager
from backend.core.logger import log_event
from backend.protocols.aurora_asset import AuroraAssetFile, image_to_bytes
from backend.protocols.aurora_db import read_aurora_content_db, read_aurora_settings_db
from backend.protocols.ftp_client import join_remote, to_xbox_path
from backend.protocols.xex_parser import parse_xex_bytes
from backend.services.connection_manager import connection_manager
from backend.services.notification_service import notify


def _game_id(console_id: int, path: str) -> str:
    norm = path.replace("/", "\\").strip().lower()
    return "gm-" + hashlib.sha1(f"{console_id}:{norm}".encode("utf-8")).hexdigest()[:12]


def _normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def _drive_from_path(path: str) -> str:
    p = path.replace("\\", "/").lstrip("/")
    first = p.split("/", 1)[0].rstrip(":")
    return f"{first}:" if first else ""


class GameService:
    """Comprehensive Xbox 360 game library manager backed by FTPDLL & Aurora."""

    def list_games(
        self,
        *,
        search: str = "",
        category: str = "",
        favorite_only: bool = False,
        drive: str = "",
        health: str = "",
        sort: str = "name",
        order: str = "asc",
    ) -> list[dict[str, Any]]:
        rows = db.query("SELECT * FROM games")
        out: list[dict[str, Any]] = []
        s_low = search.strip().lower()
        for r in rows:
            cats = json.loads(r.pop("categories_json") or "[]")
            raw_meta = json.loads(r.pop("raw_metadata_json") or "{}")
            r["categories"] = cats
            r["raw_metadata"] = raw_meta
            v = int(r.get("updated_at") or 0)
            r["cover_url"] = f"/api/games/{r['id']}/image/cover?v={v}" if (r.get("cover_cache_path") or r.get("has_asset_file")) else None
            r["background_url"] = f"/api/games/{r['id']}/image/background?v={v}" if (r.get("bg_cache_path") or r.get("has_asset_file")) else None
            if s_low and s_low not in r["name"].lower() and s_low not in (r["title_id"] or "").lower() and s_low not in (r["notes"] or "").lower():
                continue
            if favorite_only and not r["is_favorite"]:
                continue
            if category and category not in cats:
                continue
            if drive and r["storage_device"].lower() != drive.lower():
                continue
            if health:
                if health == "issues":
                    if r["health_status"] not in ("missing_exec", "missing_files", "empty_dir"):
                        continue
                elif r["health_status"] != health:
                    continue
            out.append(r)

        key_map = {
            "name": lambda x: (x.get("sort_name") or x["name"]).lower(),
            "size": lambda x: x.get("size_bytes") or 0,
            "last_played": lambda x: x.get("last_played_at") or 0,
            "installed": lambda x: x.get("installed_at") or 0,
            "playtime": lambda x: x.get("playtime_minutes") or -1,
            "title_id": lambda x: x.get("title_id") or "",
        }
        key_fn = key_map.get(sort, key_map["name"])
        out.sort(key=key_fn, reverse=(order.lower() == "desc"))
        return out

    def get_game(self, game_id: str) -> dict[str, Any] | None:
        r = db.query_one("SELECT * FROM games WHERE id = ?", (game_id,))
        if not r:
            return None
        r["categories"] = json.loads(r.pop("categories_json") or "[]")
        r["raw_metadata"] = json.loads(r.pop("raw_metadata_json") or "{}")
        v = int(r.get("updated_at") or 0)
        r["cover_url"] = f"/api/games/{r['id']}/image/cover?v={v}" if (r.get("cover_cache_path") or r.get("has_asset_file")) else None
        r["background_url"] = f"/api/games/{r['id']}/image/background?v={v}" if (r.get("bg_cache_path") or r.get("has_asset_file")) else None
        r["sessions"] = db.query(
            "SELECT * FROM play_sessions WHERE game_id = ? ORDER BY started_at DESC LIMIT 20",
            (game_id,),
        )
        return r

    def update_game(self, game_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        existing = db.query_one("SELECT * FROM games WHERE id = ?", (game_id,))
        if not existing:
            return None
        updates: dict[str, Any] = {"updated_at": time.time()}
        if "name" in payload and payload["name"]:
            updates["name"] = str(payload["name"]).strip()[:140]
            updates["sort_name"] = updates["name"].lower()
        if "is_favorite" in payload:
            updates["is_favorite"] = 1 if payload["is_favorite"] else 0
        if "is_protected" in payload:
            updates["is_protected"] = 1 if payload["is_protected"] else 0
        if "notes" in payload:
            updates["notes"] = str(payload["notes"])[:4000]
        if "description" in payload:
            updates["description"] = str(payload["description"])[:4000]
        if "categories" in payload and isinstance(payload["categories"], list):
            updates["categories_json"] = json.dumps([str(c).strip() for c in payload["categories"] if str(c).strip()])
        if "playtime_minutes" in payload and payload["playtime_minutes"] is not None:
            updates["playtime_minutes"] = max(0, int(payload["playtime_minutes"]))
            updates["playtime_source"] = "estimated"
        set_sql = ", ".join(f"{k} = ?" for k in updates)
        db.execute(f"UPDATE games SET {set_sql} WHERE id = ?", (*updates.values(), game_id))
        updated = self.get_game(game_id)
        if updated:
            event_bus.emit_threadsafe("library_updated", {"game_id": game_id})
        return updated

    def bulk_update(self, game_ids: list[str], action: str, value: Any = None) -> dict[str, Any]:
        changed = 0
        for gid in game_ids:
            row = db.query_one("SELECT * FROM games WHERE id = ?", (gid,))
            if not row:
                continue
            if action == "favorite":
                db.execute("UPDATE games SET is_favorite = 1, updated_at = ? WHERE id = ?", (time.time(), gid))
                changed += 1
            elif action == "unfavorite":
                db.execute("UPDATE games SET is_favorite = 0, updated_at = ? WHERE id = ?", (time.time(), gid))
                changed += 1
            elif action == "protect":
                db.execute("UPDATE games SET is_protected = 1, updated_at = ? WHERE id = ?", (time.time(), gid))
                changed += 1
            elif action == "unprotect":
                db.execute("UPDATE games SET is_protected = 0, updated_at = ? WHERE id = ?", (time.time(), gid))
                changed += 1
            elif action == "add_category" and value:
                cats = json.loads(row.get("categories_json") or "[]")
                if value not in cats:
                    cats.append(str(value))
                    db.execute("UPDATE games SET categories_json = ?, updated_at = ? WHERE id = ?", (json.dumps(cats), time.time(), gid))
                    changed += 1
        event_bus.emit_threadsafe("library_updated", {"action": action, "count": changed})
        return {"changed": changed}

    def list_categories(self) -> list[dict[str, Any]]:
        return db.query("SELECT * FROM game_categories ORDER BY name ASC")

    def add_category(self, name: str, color: str = "#6750A4") -> dict[str, Any]:
        clean = name.strip()[:48]
        cid = "cat-" + hashlib.sha1(clean.lower().encode("utf-8")).hexdigest()[:8]
        db.execute(
            "INSERT OR IGNORE INTO game_categories (id, name, color, created_at) VALUES (?, ?, ?, ?)",
            (cid, clean, color, time.time()),
        )
        return db.query_one("SELECT * FROM game_categories WHERE id = ?", (cid,)) or {"id": cid, "name": clean, "color": color}

    def delete_category(self, category_id: str) -> None:
        db.execute("DELETE FROM game_categories WHERE id = ?", (category_id,))

    def library_summary(self) -> dict[str, Any]:
        games = self.list_games()
        total_bytes = sum(g.get("size_bytes") or 0 for g in games)
        by_drive: dict[str, int] = defaultdict(int)
        by_type: dict[str, int] = defaultdict(int)
        broken = 0
        duplicates = 0
        for g in games:
            by_drive[g.get("storage_device") or "Unknown"] += 1
            by_type[g.get("game_type") or "unknown"] += 1
            if g.get("health_status") in ("missing_exec", "missing_files", "empty_dir"):
                broken += 1
            if g.get("health_status") == "duplicate":
                duplicates += 1
        recent = sorted(games, key=lambda x: x.get("installed_at") or 0, reverse=True)[:6]
        return {
            "total_games": len(games),
            "favorites": sum(1 for g in games if g.get("is_favorite")),
            "total_size_bytes": total_bytes,
            "broken_count": broken,
            "duplicate_count": duplicates,
            "by_drive": dict(by_drive),
            "by_type": dict(by_type),
            "recent_games": recent,
            "source_of_truth": "simulation" if connection_manager.is_simulation else (
                "console_live" if connection_manager.status["connected"] else "cached"
            ),
        }

    def detect_duplicates(self) -> list[dict[str, Any]]:
        games = self.list_games()
        by_tid: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for g in games:
            if g.get("title_id") and g["title_id"] not in ("00000000", "FFFE07D1"):
                by_tid[g["title_id"].upper()].append(g)
            else:
                norm = _normalize_name(g["name"])
                if norm:
                    by_name[norm].append(g)
        groups: list[dict[str, Any]] = []
        for tid, items in by_tid.items():
            if len(items) > 1:
                groups.append({"reason": "same_title_id", "key": tid, "games": items})
        for nm, items in by_name.items():
            if len(items) > 1:
                groups.append({"reason": "same_name", "key": nm, "games": items})
        return groups

    async def sync_library(self) -> dict[str, Any]:
        """Scan configured console storage locations + Aurora content.db incrementally."""
        storage_cfg = db.get_setting("storage", {})
        scan_locations: list[str] = list(storage_cfg.get("scan_locations", ["Hdd1:\\Games", "Usb0:\\Games"]))
        aurora_dir = (
            connection_manager.status.get("detected_aurora_dir")
            or storage_cfg.get("aurora_dir", "Hdd1:\\Aurora")
        ).rstrip("\\/")
        sync_covers = bool(db.get_setting("sync", {}).get("sync_covers", True))
        console = connection_manager.get_console_row()
        is_sim = connection_manager.is_simulation
        source_tag = "simulation" if is_sim else "console_live"

        async with lock_manager.acquire("aurora:library_sync", "Library Sync"):
            def _scan() -> dict[str, Any]:
                aurora_meta_by_tid: dict[str, dict[str, Any]] = {}
                aurora_db_info: dict[str, Any] = {"available": False}
                discovered: list[dict[str, Any]] = []
                discovered_by_path: dict[str, dict[str, Any]] = {}
                gamedata_map: dict[str, dict[str, str]] = {}  # title_id -> {'gc': path, 'bk': path, 'gl': path}

                # On real consoles Aurora holds settings.db/content.db open (xFTPDll returns 550);
                # always try Aurora FTP directly (even if startup probe missed it temporarily).
                with connection_manager.open_ftp("ftpdll") as cli:
                    # 0. Auto-locate Aurora if configured default does not exist
                    eff_aurora = aurora_dir
                    if not cli.exists(f"{eff_aurora}\\Data\\Databases\\content.db"):
                        try:
                            for entry in cli.list_dir("Hdd1:\\"):
                                if entry.is_dir and "aurora" in entry.name.lower():
                                    if cli.exists(f"{entry.path}\\Data\\Databases\\content.db"):
                                        eff_aurora = entry.path
                                        connection_manager.status["detected_aurora_dir"] = eff_aurora
                                        break
                        except Exception:
                            pass

                    # Index GameData/{TitleID}_{ContentId}/ (real Aurora layout) ahead of bare {TitleID}/
                    gd_root = f"{eff_aurora}\\Data\\GameData"
                    try:
                        gd_folders = sorted(
                            cli.list_dir(gd_root),
                            key=lambda f: ("_" not in f.name, f.name.lower()),
                        )
                        for folder in gd_folders:
                            if not folder.is_dir:
                                continue
                            tid = folder.name.split("_", 1)[0].upper()
                            try:
                                files = cli.list_dir(folder.path)
                            except Exception:
                                continue
                            slot_map = gamedata_map.setdefault(tid, {})
                            for af in files:
                                if af.is_dir or not af.name.lower().endswith(".asset"):
                                    continue
                                prefix = af.name[:2].lower()
                                if prefix in ("gc", "bk", "gl", "ss") and prefix not in slot_map:
                                    slot_map[prefix] = af.path
                    except Exception:
                        pass

                    # 1. Read Aurora settings.db & content.db (using Aurora FTP when reachable so open DB handles succeed)
                    sdb_info: dict[str, Any] = {"available": False, "recent_by_content_id": {}, "favorite_ids": set(), "scan_paths": []}
                    local_sdb = config.CACHE_DIR / "aurora_settings.db"
                    parsed_cdb: dict[str, Any] = {"available": False, "items": [], "mount_by_id": {}}
                    remote_cdb = f"{eff_aurora}\\Data\\Databases\\content.db"
                    local_cdb = config.CACHE_DIR / "aurora_content.db"
                    # Open one reusable Aurora FTP connection for fast bulk DB/asset reads
                    asset_cli = None
                    try:
                        cand_cli = connection_manager.open_ftp("aurora_ftp")
                        cand_cli.connect()
                        asset_cli = cand_cli
                        connection_manager.status["aurora_ftp"]["available"] = True
                    except Exception:
                        asset_cli = None

                    try:
                        db_reader = asset_cli or cli
                        try:
                            sdb_bytes = db_reader.read_bytes(f"{eff_aurora}\\Data\\Databases\\settings.db")
                            if sdb_bytes:
                                local_sdb.write_bytes(sdb_bytes)
                                sdb_info = read_aurora_settings_db(local_sdb)
                        except Exception:
                            pass
                        try:
                            cdb_bytes = db_reader.read_bytes(remote_cdb)
                            if cdb_bytes:
                                local_cdb.write_bytes(cdb_bytes)
                                parsed_cdb = read_aurora_content_db(local_cdb)
                                aurora_db_info = {
                                    "available": parsed_cdb["available"],
                                    "aurora_dir": eff_aurora,
                                    "tables": parsed_cdb.get("tables", []),
                                    "item_count": len(parsed_cdb.get("items", [])),
                                    "title_update_count": len(parsed_cdb.get("title_updates", [])),
                                }
                                for item in parsed_cdb.get("items", []):
                                    tid = (item.get("title_id") or "").upper()
                                    if tid:
                                        aurora_meta_by_tid[tid] = item
                        except Exception:
                            pass

                        # Build ScanPathId -> mount drive map from settings.db + MountedDevices
                        sp_drive: dict[int, str] = {}
                        mount_by_id = parsed_cdb.get("mount_by_id") or {}
                        for sp in sdb_info.get("scan_paths", []):
                            drv = mount_by_id.get(str(sp.get("DeviceId") or ""), "Hdd1:")
                            if drv.lower() == "game:":
                                drv = "Hdd1:"
                            sp_drive[int(sp["Id"])] = drv
                            full_sp = f"{drv.rstrip(chr(92))}\\{str(sp.get('Path') or '').lstrip(chr(92))}"
                            if full_sp not in scan_locations:
                                scan_locations.append(full_sp)

                        def _cache_art(tid: str) -> tuple[str, str, bool, str]:
                            slots = gamedata_map.get(tid, {})
                            gc_path = slots.get("gc", "")
                            bk_path = slots.get("bk", "")
                            primary_asset = gc_path or bk_path or slots.get("gl", "")
                            cov_file = config.COVERS_DIR / f"{tid}_cover.png"
                            bg_file = config.COVERS_DIR / f"{tid}_bg.png"
                            if sync_covers:
                                reader = asset_cli or cli
                                if gc_path and not cov_file.exists():
                                    try:
                                        af = AuroraAssetFile.from_bytes(reader.read_bytes(gc_path))
                                        img = af.get_image("boxart")
                                        if img is not None:
                                            img.thumbnail((720, 720), Image.Resampling.BILINEAR)
                                            cov_file.write_bytes(image_to_bytes(img, "PNG"))
                                    except Exception:
                                        pass
                                # Note: backgrounds (1280x720) are fetched lazily on demand via /api/games/{id}/image/background
                                # to keep initial console library sync fast (~10s instead of minutes).
                            return (
                                str(cov_file) if cov_file.exists() else "",
                                str(bg_file) if bg_file.exists() else "",
                                bool(primary_asset),
                                primary_asset,
                            )

                        # 3. Populate entries directly from Aurora content.db (handles GOD/XBLA/Homebrew accurately!)
                        for item in parsed_cdb.get("items", []):
                            tid = (item.get("title_id") or "").upper()
                            drv = item.get("device_hint") or sp_drive.get(int(item.get("scan_path_id") or -1), "Hdd1:")
                            if drv.lower() == "game:":
                                drv = "Hdd1:"
                            rel_dir = str(item.get("directory") or "").lstrip("\\/")
                            game_path = to_xbox_path(f"{drv}\\{rel_dir}")
                            exec_name = str(item.get("executable") or "default.xex")
                            ctype = item.get("content_type")
                            ftype = item.get("file_type")
                            if ctype == 0xD0000 or "000d0000" in rel_dir.lower():
                                gtype = "xbla"
                            elif ftype == 3 or ctype == 0x7000 or "00007000" in rel_dir.lower():
                                gtype = "god"
                            elif "homebrew" in rel_dir.lower():
                                gtype = "homebrew"
                            else:
                                gtype = "xex"

                            cid = item.get("aurora_id")
                            recent_ts = sdb_info["recent_by_content_id"].get(int(cid)) if cid is not None else None
                            last_played = recent_ts or item.get("last_played")
                            cov_c, bg_c, has_a, a_path = _cache_art(tid) if tid else ("", "", False, "")

                            entry = {
                                "id": _game_id(console["id"], game_path),
                                "title_id": tid,
                                "media_id": item.get("media_id") or "",
                                "name": item.get("title_name") or rel_dir.split("\\")[-1] or tid,
                                "storage_device": _drive_from_path(game_path),
                                "path": game_path,
                                "executable": exec_name,
                                "game_type": gtype,
                                "size_bytes": 0,
                                "file_count": 0,
                                "version": item.get("base_version") or "",
                                "base_version": item.get("base_version") or "",
                                "disc_number": item.get("disc_number") or 1,
                                "disc_count": item.get("disc_count") or 1,
                                "description": item.get("description") or "",
                                "last_played_at": last_played,
                                "playtime_minutes": int(item["playtime"] // 60) if isinstance(item.get("playtime"), (int, float)) and item["playtime"] else None,
                                "playtime_source": "aurora_verified" if item.get("playtime") else ("aurora_recent" if recent_ts else "unavailable"),
                                "installed_at": item.get("date_added") or time.time(),
                                "cover_cache_path": cov_c,
                                "bg_cache_path": bg_c,
                                "has_asset_file": 1 if has_a else 0,
                                "asset_path": a_path,
                                "health_status": "ok",
                                "health_detail": "",
                                "raw_metadata": {
                                    "aurora_db": True,
                                    "publisher": item.get("publisher") or "",
                                    "developer": item.get("developer") or "",
                                    "release_date": item.get("release_date") or "",
                                    "live_rating": item.get("live_rating"),
                                    "file_type": ftype,
                                    "content_type": ctype,
                                },
                            }
                            # Locate real files across Hdd1 / Content\0000000000000000 / OnBoardMU
                            lister = asset_cli or cli
                            candidates = [game_path]
                            if tid and "0000000000000000" not in rel_dir.lower():
                                sub_bucket = f"{int(ctype):08X}" if isinstance(ctype, int) and ctype > 0 else "00007000"
                                candidates.append(f"Hdd1:\\Content\\0000000000000000\\{tid}\\{sub_bucket}")
                            if "\\" in rel_dir:
                                for alt_drv in ("OnBoardMU:", "Usb0:", "Usb1:", "Usb2:"):
                                    alt_p = to_xbox_path(f"{alt_drv}\\{rel_dir}")
                                    if alt_p not in candidates:
                                        candidates.append(alt_p)
                            found_dir = False
                            for cand in candidates:
                                try:
                                    ch_list = lister.list_dir(cand)
                                    found_dir = True
                                    entry["id"] = _game_id(console["id"], cand)
                                    entry["path"] = cand
                                    entry["storage_device"] = _drive_from_path(cand)
                                    entry["file_count"] = len(ch_list)
                                    entry["size_bytes"] = sum(c.size for c in ch_list if not c.is_dir)
                                    if exec_name:
                                        data_sub = f"{cand}\\{exec_name}.data"
                                        if any(c.is_dir and c.name.lower() == f"{exec_name.lower()}.data" for c in ch_list):
                                            sub_parts = lister.list_dir(data_sub)
                                            entry["size_bytes"] += sum(sp.size for sp in sub_parts if not sp.is_dir)
                                            entry["file_count"] += len(sub_parts)
                                    break
                                except FileNotFoundError:
                                    continue
                                except Exception:
                                    continue
                            if not found_dir:
                                entry["health_status"] = "missing_files"
                                entry["health_detail"] = (
                                    f"Path listed in Aurora content.db ({game_path}) was not found on console storage "
                                    "(possible stale database entry or disconnected USB drive)."
                                )
                            discovered.append(entry)
                            discovered_by_path[entry["path"].lower()] = entry

                        # 4. Also scan configured folders for XEX titles not yet in content.db
                        for loc in scan_locations:
                            if loc.lower().rstrip("\\").endswith("\\content") or "content\\0000000000000000" in loc.lower():
                                # Real Aurora adds \Content & \Content\0000000000000000 to ScanPaths; skip profile/cache buckets
                                if parsed_cdb.get("items"):
                                    continue
                            try:
                                entries = cli.list_dir(loc)
                            except Exception:
                                continue
                            for entry in entries:
                                if not entry.is_dir:
                                    continue
                                if entry.name.lower() in ("cache", "login_cache", "temp", "tmp", "0000000000000000") or (len(entry.name) == 16 and all(c in "0123456789abcdefABCDEF" for c in entry.name)):
                                    continue
                                game_path = to_xbox_path(entry.path)
                                if game_path.lower() in discovered_by_path:
                                    continue
                                if any(p.startswith(game_path.lower() + "\\") for p in discovered_by_path):
                                    continue
                                total_size = 0
                                file_count = 0
                                exec_name = ""
                                xex_info: dict[str, Any] = {}
                                try:
                                    children = cli.list_dir(game_path)
                                    for ch in children:
                                        if ch.is_dir:
                                            try:
                                                sub_items = cli.list_dir(ch.path)
                                                for si in sub_items:
                                                    if not si.is_dir:
                                                        total_size += si.size
                                                        file_count += 1
                                            except Exception:
                                                pass
                                        else:
                                            total_size += ch.size
                                            file_count += 1
                                            if ch.name.lower() == "default.xex":
                                                exec_name = ch.name
                                            elif not exec_name and ch.name.lower().endswith(".xex"):
                                                exec_name = ch.name
                                except Exception:
                                    children = []

                                health_status = "ok"
                                health_detail = ""
                                game_type = "xex"
                                if file_count == 0:
                                    health_status = "empty_dir"
                                    health_detail = "Folder is empty."
                                elif not exec_name:
                                    health_status = "missing_exec"
                                    health_detail = "No .xex executable found in top-level folder."
                                else:
                                    try:
                                        hdr = cli.read_bytes(join_remote(game_path, exec_name), max_bytes=32768)
                                        xex_info = parse_xex_bytes(hdr)
                                    except Exception:
                                        xex_info = {}

                                title_id = (xex_info.get("title_id") or "").upper()
                                adb = aurora_meta_by_tid.get(title_id, {})
                                if adb.get("title_id") and not title_id:
                                    title_id = adb["title_id"]
                                if "homebrew" in loc.lower() or "homebrew" in entry.name.lower():
                                    game_type = "homebrew"

                                cov_c, bg_c, has_a, a_path = _cache_art(title_id) if title_id else ("", "", False, "")
                                item_obj = {
                                    "id": _game_id(console["id"], game_path),
                                    "title_id": title_id,
                                    "media_id": xex_info.get("media_id") or adb.get("media_id") or "",
                                    "name": adb.get("title_name") or entry.name,
                                    "storage_device": _drive_from_path(game_path),
                                    "path": game_path,
                                    "executable": exec_name or adb.get("executable") or "default.xex",
                                    "game_type": game_type,
                                    "size_bytes": total_size,
                                    "file_count": file_count,
                                    "version": xex_info.get("version") or "",
                                    "base_version": xex_info.get("base_version") or "",
                                    "disc_number": xex_info.get("disc_number") or 1,
                                    "disc_count": xex_info.get("disc_count") or 1,
                                    "description": adb.get("description") or "",
                                    "last_played_at": adb.get("last_played"),
                                    "playtime_minutes": None,
                                    "playtime_source": "unavailable",
                                    "installed_at": adb.get("date_added") or time.time(),
                                    "cover_cache_path": cov_c,
                                    "bg_cache_path": bg_c,
                                    "has_asset_file": 1 if has_a else 0,
                                    "asset_path": a_path,
                                    "health_status": health_status,
                                    "health_detail": health_detail,
                                    "raw_metadata": {"xex": xex_info, "aurora_db": bool(adb)},
                                }
                                discovered.append(item_obj)
                                discovered_by_path[game_path.lower()] = item_obj
                    finally:
                        if asset_cli is not None:
                            asset_cli.close()
                return {"discovered": discovered, "aurora_db": aurora_db_info}

            res = await asyncio.to_thread(_scan)
            discovered = res["discovered"]
            now = time.time()
            existing_rows = {r["id"]: r for r in db.query("SELECT * FROM games WHERE console_id = ?", (console["id"],))}
            aurora_available = bool(res.get("aurora_db", {}).get("available"))
            # Never wipe a previously Aurora-backed library just because Aurora FTP/content.db had a transient blip
            had_aurora_rows = any(
                (r.get("raw_metadata_json") or "").find('"aurora_db": true') != -1
                for r in existing_rows.values()
            )
            if not aurora_available and had_aurora_rows:
                log_event(
                    "sync",
                    f"Aurora content.db unavailable during sync — preserved {len(existing_rows)} existing cached game(s) instead of overwriting with raw folder scan.",
                    "WARNING",
                )
                return {
                    "total": len(existing_rows),
                    "added": 0,
                    "updated": 0,
                    "removed": 0,
                    "aurora_db": res["aurora_db"],
                    "preserved_cache": True,
                }
            seen_ids: set[str] = set()
            added = 0
            updated = 0

            # Flag duplicates across discovered entries
            tid_counts: dict[str, int] = defaultdict(int)
            for item in discovered:
                if item["title_id"] and item["title_id"] not in ("00000000", "FFFE07D1"):
                    tid_counts[item["title_id"]] += 1

            with db.transaction() as conn:
                for item in discovered:
                    gid = item["id"]
                    seen_ids.add(gid)
                    if item["health_status"] == "ok" and item["title_id"] and tid_counts[item["title_id"]] > 1:
                        item["health_status"] = "duplicate"
                        item["health_detail"] = f"Duplicate Title ID {item['title_id']} detected across installs."

                    prev = existing_rows.get(gid)
                    if prev is None:
                        conn.execute(
                            """
                            INSERT INTO games (
                                id, console_id, title_id, media_id, name, sort_name, storage_device,
                                path, executable, game_type, size_bytes, file_count, version, base_version,
                                disc_number, disc_count, description, playtime_minutes, playtime_source,
                                last_played_at, installed_at, cover_cache_path, bg_cache_path,
                                has_asset_file, asset_path, health_status, health_detail,
                                source_of_truth, raw_metadata_json, updated_at
                            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                            """,
                            (
                                gid, console["id"], item["title_id"], item["media_id"], item["name"],
                                item["name"].lower(), item["storage_device"], item["path"], item["executable"],
                                item["game_type"], item["size_bytes"], item["file_count"], item["version"],
                                item["base_version"], item["disc_number"], item["disc_count"],
                                item["description"], item["playtime_minutes"], item["playtime_source"],
                                item["last_played_at"], item["installed_at"], item["cover_cache_path"],
                                item["bg_cache_path"], item["has_asset_file"], item["asset_path"],
                                item["health_status"], item["health_detail"], source_tag,
                                json.dumps(item["raw_metadata"]), now,
                            ),
                        )
                        added += 1
                    else:
                        # Preserve user customizations (favorites, protected, categories, notes, nexora playtime)
                        pt_val = item["playtime_minutes"] if item["playtime_minutes"] is not None else prev["playtime_minutes"]
                        pt_src = item["playtime_source"] if item["playtime_minutes"] is not None else prev["playtime_source"]
                        desc = prev["description"] or item["description"]
                        conn.execute(
                            """
                            UPDATE games SET title_id=?, media_id=?, storage_device=?, executable=?, game_type=?,
                                size_bytes=?, file_count=?, version=?, base_version=?, disc_number=?, disc_count=?,
                                description=?, playtime_minutes=?, playtime_source=?,
                                cover_cache_path=COALESCE(NULLIF(?,''), cover_cache_path),
                                bg_cache_path=COALESCE(NULLIF(?,''), bg_cache_path),
                                has_asset_file=?, asset_path=?, health_status=?, health_detail=?,
                                source_of_truth=?, raw_metadata_json=?, updated_at=?
                            WHERE id=?
                            """,
                            (
                                item["title_id"], item["media_id"], item["storage_device"], item["executable"],
                                item["game_type"], item["size_bytes"], item["file_count"], item["version"],
                                item["base_version"], item["disc_number"], item["disc_count"], desc,
                                pt_val, pt_src, item["cover_cache_path"], item["bg_cache_path"],
                                item["has_asset_file"], item["asset_path"], item["health_status"],
                                item["health_detail"], source_tag, json.dumps(item["raw_metadata"]), now, gid,
                            ),
                        )
                        updated += 1

                # Remove externally deleted games from cache
                removed = 0
                for old_id in list(existing_rows.keys()):
                    if old_id not in seen_ids:
                        conn.execute("DELETE FROM games WHERE id = ?", (old_id,))
                        removed += 1

            log_event(
                "sync",
                f"Library sync complete: {len(discovered)} game(s) ({added} new, {updated} updated, {removed} removed)"
                + (" [SIMULATION]" if is_sim else ""),
                details={"aurora_db": res["aurora_db"]},
            )
            if added > 0 and existing_rows:
                notify(
                    "new_game",
                    "New Games Detected",
                    f"Detected {added} newly installed game(s) on the console.",
                    level="info",
                    target_view="games",
                )
            event_bus.emit_threadsafe("library_updated", {"added": added, "updated": updated, "removed": removed})
            try:
                from backend.services.sync_service import sync_service
                sync_service.state["last_success_at"] = now
                sync_service.state["source_of_truth"] = source_tag
            except Exception:
                pass
            return {
                "total": len(discovered),
                "added": added,
                "updated": updated,
                "removed": removed,
                "source_of_truth": source_tag,
                "aurora_db": res["aurora_db"],
            }

    async def launch_game(self, game_id: str, *, allow_ftpdll_fallback: bool = False) -> dict[str, Any]:
        """Launch a game directly through Aurora NOVA (never a parallel launcher)."""
        game = self.get_game(game_id)
        if not game:
            raise FileNotFoundError("Game not found")
        if game["health_status"] in ("missing_exec", "missing_files", "empty_dir"):
            raise ValueError(f"Cannot launch '{game['name']}': {game['health_detail']}")

        title_type = 2 if game["game_type"] == "god" else 0
        nova = connection_manager.get_nova_client()
        launched_via = ""
        error_detail = ""
        if nova is not None:
            try:
                await nova.launch_title(game["executable"], game["path"], title_type)
                launched_via = "aurora_nova"
            except Exception as err:
                error_detail = str(err)
                log_event("activity", f"Aurora NOVA launch failed for {game['name']}: {err}", "WARNING")
        else:
            error_detail = "Aurora NOVA REST API (port 9999) is not enabled or unreachable."

        if not launched_via:
            if not allow_ftpdll_fallback:
                raise RuntimeError(
                    f"Aurora game launch unavailable: {error_detail} "
                    "Ensure Aurora and its NOVA WebUI plugin (port 9999) are running, "
                    "or explicitly approve launching via FTPDLL 'quo exec'."
                )
            exec_path = join_remote(game["path"], game["executable"])
            def _exec() -> str:
                with connection_manager.open_ftp("ftpdll") as cli:
                    return cli.quo_exec(exec_path)
            await asyncio.to_thread(_exec)
            launched_via = "ftpdll_quo_exec"

        now = time.time()
        db.execute(
            "INSERT INTO play_sessions (game_id, console_id, launched_via, started_at) VALUES (?, ?, ?, ?)",
            (game_id, game["console_id"], launched_via, now),
        )
        new_src = game["playtime_source"] if game["playtime_source"] == "aurora_verified" else "nexora_tracked"
        db.execute(
            "UPDATE games SET last_played_at = ?, playtime_source = ?, updated_at = ? WHERE id = ?",
            (now, new_src, now, game_id),
        )
        log_event("activity", f"Launched '{game['name']}' via {launched_via}", details={"path": game["path"]})
        event_bus.emit_threadsafe("library_updated", {"game_id": game_id, "launched": True})
        return {"ok": True, "game": game["name"], "launched_via": launched_via}

    async def uninstall_game(self, game_id: str, *, confirm_protected: bool = False) -> dict[str, Any]:
        game = self.get_game(game_id)
        if not game:
            raise FileNotFoundError("Game not found")
        if game.get("is_protected") and not confirm_protected:
            raise PermissionError(f"'{game['name']}' is marked as protected. Confirm explicitly to uninstall.")

        async with lock_manager.acquire(game["path"], f"Uninstall {game['name']}"):
            def _delete() -> int:
                with connection_manager.open_ftp("ftpdll") as cli:
                    return cli.delete_tree(game["path"])
            deleted_count = await asyncio.to_thread(_delete)
            db.execute("DELETE FROM games WHERE id = ?", (game_id,))
            log_event(
                "activity",
                f"Uninstalled '{game['name']}' ({deleted_count} entries removed from {game['path']})",
                "WARNING",
            )
            notify(
                "uninstall",
                "Game Uninstalled",
                f"Removed {game['name']} from {game['storage_device']}.",
                level="info",
                target_view="games",
            )
            event_bus.emit_threadsafe("library_updated", {"removed_id": game_id})
            return {"ok": True, "deleted_entries": deleted_count, "freed_bytes": game.get("size_bytes", 0)}

    async def ensure_game_image(self, game_id: str, kind: str) -> Path | None:
        """Return cached cover or lazily decode BK*.asset background on demand and cache it."""
        if kind not in ("cover", "background"):
            return None
        g = db.query_one("SELECT id, title_id, cover_cache_path, bg_cache_path, asset_path FROM games WHERE id = ?", (game_id,))
        if not g:
            return None
        col = "cover_cache_path" if kind == "cover" else "bg_cache_path"
        cached = Path(g[col]) if g.get(col) else None
        if cached and cached.is_file():
            return cached
        tid = (g.get("title_id") or "").upper()
        if not tid:
            return None
        out_path = config.COVERS_DIR / f"{tid}_{'cover' if kind == 'cover' else 'bg'}.png"
        if out_path.is_file():
            db.execute(f"UPDATE games SET {col} = ? WHERE id = ?", (str(out_path), game_id))
            return out_path
        if not connection_manager.status.get("connected"):
            return None

        aurora_dir = (
            connection_manager.status.get("detected_aurora_dir")
            or db.get_setting("storage", {}).get("aurora_dir", "Hdd1:\\Aurora")
        ).rstrip("\\/")
        asset_path = g.get("asset_path") or ""
        slot_name = "boxart" if kind == "cover" else "background"
        prefix = "GC" if kind == "cover" else "BK"

        def _fetch_and_decode() -> Path | None:
            method = "aurora_ftp" if connection_manager.status["aurora_ftp"]["available"] else "ftpdll"
            with connection_manager.open_ftp(method) as cli:
                candidates: list[str] = []
                if asset_path:
                    parent = asset_path.rsplit("\\", 1)[0]
                    candidates.append(f"{parent}\\{prefix}{tid}.asset")
                    if asset_path not in candidates:
                        candidates.append(asset_path)
                else:
                    gd_root = f"{aurora_dir}\\Data\\GameData"
                    try:
                        for f in cli.list_dir(gd_root):
                            if f.is_dir and f.name.split("_", 1)[0].upper() == tid:
                                candidates.append(f"{f.path}\\{prefix}{tid}.asset")
                                if kind == "background":
                                    candidates.append(f"{f.path}\\GC{tid}.asset")
                                break
                    except Exception:
                        pass
                for cand in candidates:
                    try:
                        raw = cli.read_bytes(cand)
                        if not raw or raw[:4] != b"RXEA":
                            continue
                        af = AuroraAssetFile.from_bytes(raw)
                        img = af.get_image(slot_name)
                        if img is None:
                            continue
                        max_dim = (720, 720) if kind == "cover" else (1280, 720)
                        img.thumbnail(max_dim, Image.Resampling.BILINEAR)
                        out_path.write_bytes(image_to_bytes(img, "PNG"))
                        return out_path
                    except Exception:
                        continue
            return None

        result = await asyncio.to_thread(_fetch_and_decode)
        if result and result.is_file():
            db.execute(f"UPDATE games SET {col} = ?, updated_at = ? WHERE id = ?", (str(result), time.time(), game_id))
            return result
        return None

    async def set_game_art(self, game_id: str, slot: str, image_bytes: bytes) -> dict[str, Any]:
        """Update a game's cover or background both in local cache and inside Aurora .asset file."""
        game = self.get_game(game_id)
        if not game:
            raise FileNotFoundError("Game not found")
        if slot not in ("boxart", "cover", "background", "banner", "icon"):
            raise ValueError(f"Unsupported art slot: {slot}")
        canon = "boxart" if slot == "cover" else slot
        img = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
        tid = (game.get("title_id") or "").upper()
        if not tid:
            raise ValueError("Game has no Title ID yet; sync library first to inspect its executable.")

        # Always prefer Aurora's real GameData/{TitleID}_{ContentId}/ folder and slot-appropriate .asset file
        from backend.services.quickinstall_service import _resolve_aurora_asset_path

        def _resolve_target() -> str:
            with connection_manager.open_ftp("ftpdll") as cli:
                _eff_aurora, resolved = _resolve_aurora_asset_path(cli, tid, canon)
                if resolved is not None:
                    return resolved
            raise FileNotFoundError(
                f"Aurora has not created GameData/{tid}_<ContentId> yet. "
                "Run a content scan in Aurora on the console first, then import the artwork again."
            )

        remote_asset = await asyncio.to_thread(_resolve_target)

        async with lock_manager.acquire(remote_asset, f"Update art for {game['name']}"):
            def _push() -> None:
                if canon == "boxart" and (img.width > 900 or img.height > 600):
                    img.thumbnail((900, 600), Image.Resampling.LANCZOS)
                with connection_manager.open_ftp("ftpdll") as cli:
                    try:
                        existing = cli.read_bytes(remote_asset)
                        af = AuroraAssetFile.from_bytes(existing)
                    except Exception:
                        af = AuroraAssetFile()
                    af.set_image(canon, img)
                    payload = af.to_bytes()
                    cli.write_bytes(remote_asset, payload)
                    rsize = cli.get_size(remote_asset)
                    if rsize is not None and rsize != len(payload):
                        raise IOError(f"Artwork upload size mismatch: expected {len(payload)} B, got {rsize} B")

            await asyncio.to_thread(_push)
            png_bytes = image_to_bytes(img, "PNG")
            if canon == "boxart":
                out_path = config.COVERS_DIR / f"{tid}_cover.png"
                out_path.write_bytes(png_bytes)
                db.execute(
                    "UPDATE games SET cover_cache_path=?, has_asset_file=1, asset_path=?, updated_at=? WHERE id=?",
                    (str(out_path), remote_asset, time.time(), game_id),
                )
            elif canon == "background":
                out_path = config.COVERS_DIR / f"{tid}_bg.png"
                out_path.write_bytes(png_bytes)
                db.execute(
                    "UPDATE games SET bg_cache_path=?, has_asset_file=1, asset_path=?, updated_at=? WHERE id=?",
                    (str(out_path), remote_asset, time.time(), game_id),
                )
            log_event("activity", f"Updated {canon} artwork for '{game['name']}'")
            event_bus.emit_threadsafe("library_updated", {"game_id": game_id, "art_updated": canon})
            return {"ok": True, "asset_path": remote_asset, "slot": canon}


game_service = GameService()
