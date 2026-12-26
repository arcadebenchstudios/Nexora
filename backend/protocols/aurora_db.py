"""Safe dynamic reader for Aurora content.db and settings.db SQLite databases.

Verified against real Aurora 0.7b.2 databases on Xbox 360 Trinity:
- content.db:
  * ContentItems (30 columns including FileType, ContentType, DiscNum, DiscsInSet, Publisher, Developer, LiveRating, DateAdded [Windows FILETIME])
  * MountedDevices (DeviceId, DeviceName, VirtualRoot, MountPoint)
  * TitleUpdates (12 columns)
  * DvdCache (same schema as ContentItems)
- settings.db:
  * ScanPaths (Id, Path, DeviceId, Depth, ScriptData, OptionsFlag)
  * UserRecentGames (Id, DateTime [FILETIME], ContentId, ProfileId)
  * UserFavorites, UserHidden, ActiveTitleUpdates, Profiles
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

# Difference between Windows FILETIME epoch (1601-01-01) and Unix epoch (1970-01-01) in 100ns ticks
_FILETIME_UNIX_DIFF = 116444736000000000


def filetime_to_unix(value: Any) -> float | None:
    if value is None:
        return None
    try:
        num = int(value)
    except (ValueError, TypeError):
        return None
    if num <= 0:
        return None
    if num > 10**14:
        unix_ts = (num - _FILETIME_UNIX_DIFF) / 10_000_000.0
        return unix_ts if unix_ts > 0 else None
    return float(num)


def read_aurora_content_db(db_path: Path | str) -> dict[str, Any]:
    """Read verified metadata from Aurora's Data/Databases/content.db."""
    path = Path(db_path)
    if not path.exists():
        return {"available": False, "error": "content.db not found", "items": [], "schema": {}, "mounted_devices": []}

    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        schema: dict[str, list[str]] = {}
        for t in tables:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info('{t}')").fetchall()]
            schema[t] = cols

        mounted_devices: list[dict[str, Any]] = []
        mount_by_id: dict[str, str] = {}
        if "MountedDevices" in tables:
            for row in conn.execute("SELECT * FROM MountedDevices").fetchall():
                d = dict(row)
                mounted_devices.append(d)
                dev_id = str(d.get("DeviceId") or d.get("Id") or "")
                mp = str(d.get("MountPoint") or d.get("DeviceName") or d.get("Device") or "")
                if dev_id and mp:
                    mount_by_id[dev_id] = mp if mp.endswith(":") else f"{mp}:"

        title_updates: list[dict[str, Any]] = []
        if "TitleUpdates" in tables:
            for row in conn.execute("SELECT * FROM TitleUpdates").fetchall():
                d = dict(row)
                if isinstance(d.get("TitleId"), int):
                    d["TitleIdHex"] = f"{d['TitleId'] & 0xFFFFFFFF:08X}"
                title_updates.append(d)

        items: list[dict[str, Any]] = []
        if "ContentItems" in tables:
            rows = conn.execute("SELECT * FROM ContentItems").fetchall()
            for r in rows:
                d = dict(r)
                tid_raw = d.get("TitleId")
                if isinstance(tid_raw, int):
                    title_id = f"{tid_raw & 0xFFFFFFFF:08X}"
                elif isinstance(tid_raw, str):
                    cleaned = tid_raw.replace("0x", "").strip().upper()
                    title_id = cleaned.zfill(8) if len(cleaned) <= 8 else cleaned
                else:
                    title_id = ""
                mid_raw = d.get("MediaId")
                if isinstance(mid_raw, int):
                    media_id = f"{mid_raw & 0xFFFFFFFF:08X}"
                else:
                    media_id = str(mid_raw or "").upper()
                items.append(
                    {
                        "aurora_id": d.get("Id"),
                        "title_id": title_id,
                        "media_id": media_id,
                        "title_name": str(d.get("TitleName") or d.get("Name") or ""),
                        "directory": str(d.get("Directory") or ""),
                        "executable": str(d.get("Executable") or ""),
                        "description": str(d.get("Description") or ""),
                        "publisher": str(d.get("Publisher") or ""),
                        "developer": str(d.get("Developer") or ""),
                        "release_date": str(d.get("ReleaseDate") or ""),
                        "live_rating": d.get("LiveRating"),
                        "file_type": d.get("FileType"),
                        "content_type": d.get("ContentType"),
                        "disc_number": int(d.get("DiscNum") or 0) or 1,
                        "disc_count": int(d.get("DiscsInSet") or 0) or 1,
                        "base_version": str(d.get("BaseVersion") or ""),
                        "scan_path_id": d.get("ScanPathId"),
                        "device_id": d.get("DeviceId"),
                        "device_hint": mount_by_id.get(str(d.get("DeviceId") or ""), ""),
                        "date_added": filetime_to_unix(d.get("DateAdded")),
                        "last_played": filetime_to_unix(d.get("LastPlayed") or d.get("DateLastPlayed")),
                        "playtime": d.get("PlayTime") or d.get("TimePlayed"),
                        "raw": d,
                    }
                )
        return {
            "available": True,
            "tables": sorted(tables),
            "schema": schema,
            "mounted_devices": mounted_devices,
            "mount_by_id": mount_by_id,
            "title_updates": title_updates,
            "items": items,
        }
    finally:
        conn.close()


def read_aurora_settings_db(db_path: Path | str) -> dict[str, Any]:
    """Read ScanPaths, UserRecentGames, UserFavorites, and Profiles from Aurora settings.db."""
    path = Path(db_path)
    if not path.exists():
        return {"available": False, "scan_paths": [], "recent_by_content_id": {}, "favorite_ids": set()}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        scan_paths: list[dict[str, Any]] = []
        if "ScanPaths" in tables:
            scan_paths = [dict(r) for r in conn.execute("SELECT * FROM ScanPaths").fetchall()]
        recent_by_cid: dict[int, float] = {}
        if "UserRecentGames" in tables:
            try:
                # Full scan without ORDER BY / GROUP BY avoids crashing on real consoles with a stale autoindex
                for r in conn.execute("SELECT ContentId, DateTime FROM UserRecentGames").fetchall():
                    ts = filetime_to_unix(r["DateTime"])
                    cid = r["ContentId"]
                    if ts and cid is not None:
                        c_int = int(cid)
                        if ts > recent_by_cid.get(c_int, 0.0):
                            recent_by_cid[c_int] = ts
            except sqlite3.DatabaseError:
                pass
        fav_ids: set[int] = set()
        if "UserFavorites" in tables:
            try:
                for r in conn.execute("SELECT ContentId FROM UserFavorites").fetchall():
                    if r["ContentId"] is not None:
                        fav_ids.add(int(r["ContentId"]))
            except sqlite3.DatabaseError:
                pass
        return {
            "available": True,
            "scan_paths": scan_paths,
            "recent_by_content_id": recent_by_cid,
            "favorite_ids": fav_ids,
        }
    finally:
        conn.close()
