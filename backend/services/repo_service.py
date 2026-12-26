"""Homebrew Downloader & Repository System (curated catalog + custom JSON repos).

Follows the specification strictly:
- NEVER fabricates fake download URLs.
- Built-in curated catalog lists real, well-known Xbox 360 homebrew/tools with real
  project reference URLs and marks entries without a verified direct binary link as
  'external_only' so the UI is 100% honest.
- Permissive basic-warning download policy: warns when source is untrusted or
  checksum/signature is missing, lets user choose to proceed, never auto-executes.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import time
from pathlib import Path
from typing import Any

import httpx

from backend.core import config
from backend.core.database import db
from backend.core.events import event_bus
from backend.core.logger import log_event
from backend.services.notification_service import notify

BUILTIN_REPO_ID = "repo-builtin-curated"

BUILTIN_CATALOG: list[dict[str, Any]] = [
    {
        "id": "cat-aurora",
        "name": "Aurora Dashboard",
        "category": "app",
        "version": "0.7b.2",
        "author": "Phoenix / XboxUnity",
        "description": "Custom Xbox 360 dashboard with NOVA WebUI/REST API, cover flow, LiNK, and plugin support.",
        "download_url": "",
        "info_url": "https://phoenix.xboxunity.net/",
        "filename": "Aurora.rar",
        "availability": "external_only",
        "install_target": "Hdd1:\\Aurora",
    },
    {
        "id": "cat-dashlaunch",
        "name": "DashLaunch",
        "category": "utility",
        "version": "3.21",
        "author": "cOz",
        "description": "Boot-time patcher, launch.ini manager, and plugin loader for RGH/JTAG Xbox 360 consoles.",
        "download_url": "",
        "info_url": "https://consolemods.org/wiki/Xbox_360:DashLaunch",
        "filename": "DashLaunch.zip",
        "availability": "external_only",
        "install_target": "Hdd1:\\Apps\\DashLaunch",
    },
    {
        "id": "cat-ftpdll",
        "name": "FTPDLL Plugin",
        "category": "plugin",
        "version": "cOz",
        "author": "cOz",
        "description": "Persistent background FTP plugin running on port 7564 with quo exec / quo shdn support.",
        "download_url": "",
        "info_url": "https://consolemods.org/wiki/Xbox_360:FTP",
        "filename": "ftpdll.xex",
        "availability": "external_only",
        "install_target": "Hdd1:\\Plugins\\ftpdll.xex",
    },
    {
        "id": "cat-xexmenu",
        "name": "XeXMenu 1.2",
        "category": "app",
        "version": "1.2",
        "author": "XeXMenu Team",
        "description": "Classic Xbox 360 file manager, disc ripper, and executable launcher.",
        "download_url": "",
        "info_url": "https://consolemods.org/wiki/Xbox_360:XeXMenu",
        "filename": "XeXMenu.zip",
        "availability": "external_only",
        "install_target": "Hdd1:\\Apps\\XeXMenu",
    },
    {
        "id": "cat-aurora-asset-editor",
        "name": "Aurora Asset Editor (Reference)",
        "category": "utility",
        "version": "XboxUnity",
        "author": "Swizzy / XboxUnity",
        "description": "Upstream open-source Aurora .asset specification & editor (integrated directly into Nexora!).",
        "download_url": "",
        "info_url": "https://github.com/XboxUnity/AuroraAssetEditor",
        "filename": "",
        "availability": "external_only",
        "install_target": "",
    },
    {
        "id": "cat-retroarch-360",
        "name": "RetroArch Xbox 360",
        "category": "homebrew",
        "version": "Community",
        "author": "Libretro",
        "description": "Multi-system emulator frontend for Xbox 360 homebrew environments.",
        "download_url": "",
        "info_url": "https://www.retroarch.com/",
        "filename": "RetroArch-360.zip",
        "availability": "external_only",
        "install_target": "Hdd1:\\Apps\\RetroArch",
    },
    {
        "id": "cat-xbdm",
        "name": "xbdm.xex (Xbox Debug Monitor)",
        "category": "plugin",
        "version": "Community",
        "author": "Microsoft / Community",
        "description": "Debug monitor plugin enabling Xbox 360 Neighborhood / diagnostic memory inspection.",
        "download_url": "",
        "info_url": "https://consolemods.org/wiki/Xbox_360:Neighborhood",
        "filename": "xbdm.xex",
        "availability": "external_only",
        "install_target": "Hdd1:\\Plugins\\xbdm.xex",
    },
    {
        "id": "cat-god2iso",
        "name": "ISO2GOD / GOD Format Guide",
        "category": "utility",
        "version": "Docs",
        "author": "ConsoleMods",
        "description": "Reference documentation for organizing Games on Demand packages under Content\\0000000000000000.",
        "download_url": "",
        "info_url": "https://consolemods.org/wiki/Xbox_360:Games_on_Demand",
        "filename": "",
        "availability": "external_only",
        "install_target": "",
    },
]


class RepoService:
    """Repository registry, JSON index parser, and permissive-warning downloader."""

    def ensure_builtin_seeded(self) -> None:
        now = time.time()
        existing = db.query_one("SELECT id FROM repositories WHERE id = ?", (BUILTIN_REPO_ID,))
        if not existing:
            db.execute(
                """
                INSERT INTO repositories (id, name, url, description, repo_type, trusted, enabled, last_refreshed_at, created_at)
                VALUES (?, ?, '', ?, 'builtin', 1, 1, ?, ?)
                """,
                (
                    BUILTIN_REPO_ID,
                    "Nexora Curated Catalog",
                    "Built-in reference catalog of verified Xbox 360 homebrew, plugins, and utilities. "
                    "Add custom JSON repositories to enable direct downloads.",
                    now,
                    now,
                ),
            )
        for item in BUILTIN_CATALOG:
            db.execute(
                """
                INSERT INTO repo_items (
                    id, repo_id, name, category, version, author, description, download_url,
                    info_url, filename, size_bytes, sha256, signature, install_target, availability, metadata_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, '', '', ?, ?, '{}', ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name, description=excluded.description, info_url=excluded.info_url,
                    availability=excluded.availability, updated_at=excluded.updated_at
                """,
                (
                    item["id"], BUILTIN_REPO_ID, item["name"], item["category"], item["version"],
                    item["author"], item["description"], item["download_url"], item["info_url"],
                    item["filename"], item["install_target"], item["availability"], now,
                ),
            )

    def list_repositories(self) -> list[dict[str, Any]]:
        self.ensure_builtin_seeded()
        repos = db.query(
            """
            SELECT r.*, (SELECT COUNT(*) FROM repo_items ri WHERE ri.repo_id = r.id) AS item_count
            FROM repositories r ORDER BY r.repo_type = 'builtin' DESC, r.name ASC
            """
        )
        return repos

    def add_repository(self, name: str, url: str, description: str = "", trusted: bool = False) -> dict[str, Any]:
        if not url.strip().startswith(("http://", "https://")):
            raise ValueError("Repository URL must start with http:// or https://")
        rid = f"repo-{secrets.token_hex(5)}"
        now = time.time()
        db.execute(
            """
            INSERT INTO repositories (id, name, url, description, repo_type, trusted, enabled, created_at)
            VALUES (?, ?, ?, ?, 'custom', ?, 1, ?)
            """,
            (rid, name.strip()[:80], url.strip(), description.strip()[:300], 1 if trusted else 0, now),
        )
        log_event("repository", f"Added custom repository '{name}' ({url})")
        return db.query_one("SELECT * FROM repositories WHERE id = ?", (rid,)) or {}

    def toggle_repository(self, repo_id: str, enabled: bool) -> dict[str, Any] | None:
        db.execute("UPDATE repositories SET enabled = ? WHERE id = ?", (1 if enabled else 0, repo_id))
        return db.query_one("SELECT * FROM repositories WHERE id = ?", (repo_id,))

    def remove_repository(self, repo_id: str) -> None:
        if repo_id == BUILTIN_REPO_ID:
            raise PermissionError("Built-in curated catalog cannot be deleted (disable it instead).")
        db.execute("DELETE FROM repo_items WHERE repo_id = ?", (repo_id,))
        db.execute("DELETE FROM repositories WHERE id = ?", (repo_id,))
        log_event("repository", f"Removed custom repository {repo_id}")

    async def refresh_repository(self, repo_id: str) -> dict[str, Any]:
        repo = db.query_one("SELECT * FROM repositories WHERE id = ?", (repo_id,))
        if not repo:
            raise FileNotFoundError("Repository not found")
        if repo["repo_type"] == "builtin":
            self.ensure_builtin_seeded()
            return {"ok": True, "item_count": len(BUILTIN_CATALOG)}

        url = repo["url"]
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                payload = resp.json()
            items = payload.get("items") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
            if not isinstance(items, list):
                raise ValueError("Repository JSON must be a list or contain an 'items' array.")
            now = time.time()
            with db.transaction() as conn:
                conn.execute("DELETE FROM repo_items WHERE repo_id = ?", (repo_id,))
                for idx, it in enumerate(items):
                    if not isinstance(it, dict) or not it.get("name"):
                        continue
                    iid = f"{repo_id}-{it.get('id') or idx}"
                    dl_url = str(it.get("download_url") or "")
                    avail = "direct" if dl_url.startswith(("http://", "https://")) else "external_only"
                    conn.execute(
                        """
                        INSERT INTO repo_items (
                            id, repo_id, name, category, version, author, description, download_url,
                            info_url, filename, size_bytes, sha256, signature, install_target, availability, metadata_json, updated_at
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            iid,
                            repo_id,
                            str(it.get("name"))[:120],
                            str(it.get("category") or "homebrew").lower(),
                            str(it.get("version") or ""),
                            str(it.get("author") or ""),
                            str(it.get("description") or "")[:1000],
                            dl_url,
                            str(it.get("info_url") or ""),
                            str(it.get("filename") or Path(dl_url.split("?")[0]).name or "download.bin"),
                            int(it["size_bytes"]) if isinstance(it.get("size_bytes"), (int, float)) else None,
                            str(it.get("sha256") or ""),
                            str(it.get("signature") or ""),
                            str(it.get("install_target") or ""),
                            avail,
                            json.dumps(it.get("metadata") or {}),
                            now,
                        ),
                    )
                conn.execute(
                    "UPDATE repositories SET last_refreshed_at = ?, last_error = '' WHERE id = ?",
                    (now, repo_id),
                )
            log_event("repository", f"Refreshed repository '{repo['name']}': {len(items)} item(s)")
            notify("repo_update", "Repository Refreshed", f"{repo['name']} synced {len(items)} item(s).", target_view="repositories")
            return {"ok": True, "item_count": len(items)}
        except Exception as err:
            db.execute("UPDATE repositories SET last_error = ? WHERE id = ?", (str(err), repo_id))
            log_event("repository", f"Repository refresh failed for '{repo['name']}': {err}", "ERROR")
            raise

    def list_items(self, *, search: str = "", category: str = "", repo_id: str = "") -> list[dict[str, Any]]:
        self.ensure_builtin_seeded()
        clauses = ["r.enabled = 1"]
        params: list[Any] = []
        if repo_id and repo_id != "all":
            clauses.append("ri.repo_id = ?")
            params.append(repo_id)
        if category and category != "all":
            clauses.append("ri.category = ?")
            params.append(category.lower())
        if search:
            clauses.append("(ri.name LIKE ? OR ri.description LIKE ? OR ri.author LIKE ?)")
            lk = f"%{search}%"
            params.extend([lk, lk, lk])
        rows = db.query(
            f"""
            SELECT ri.*, r.name AS repo_name, r.trusted AS repo_trusted, r.url AS repo_url
            FROM repo_items ri
            JOIN repositories r ON r.id = ri.repo_id
            WHERE {' AND '.join(clauses)}
            ORDER BY ri.availability = 'direct' DESC, ri.name ASC
            """,
            tuple(params),
        )
        for r in rows:
            warnings: list[str] = []
            if not r.get("repo_trusted"):
                warnings.append("Source repository is not marked trusted.")
            if not r.get("sha256"):
                warnings.append("No SHA-256 checksum provided; integrity cannot be verified.")
            if not r.get("signature"):
                warnings.append("No cryptographic signature available.")
            r["security_warnings"] = warnings
        return rows

    async def download_item(self, item_id: str, *, acknowledge_warnings: bool = False) -> dict[str, Any]:
        row = db.query_one(
            """
            SELECT ri.*, r.trusted AS repo_trusted, r.name AS repo_name
            FROM repo_items ri JOIN repositories r ON r.id = ri.repo_id
            WHERE ri.id = ?
            """,
            (item_id,),
        )
        if not row:
            raise FileNotFoundError("Repository item not found")
        url = row.get("download_url") or ""
        if not url.startswith(("http://", "https://")):
            raise ValueError(
                f"'{row['name']}' is a reference-only catalog entry with no verified direct download URL. "
                f"Visit: {row.get('info_url') or 'upstream project page'}"
            )
        warnings: list[str] = []
        if not row.get("repo_trusted"):
            warnings.append("Untrusted custom repository source")
        if not row.get("sha256"):
            warnings.append("Missing SHA-256 checksum")
        if not row.get("signature"):
            warnings.append("Missing signature")
        if warnings and not acknowledge_warnings:
            return {"ok": False, "requires_confirmation": True, "warnings": warnings, "source_url": url}

        safe_name = Path(row.get("filename") or url.split("?")[0].split("/")[-1] or "download.bin").name
        dest = config.DOWNLOADS_DIR / safe_name
        sha = hashlib.sha256()
        total = 0
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                with dest.open("wb") as wf:
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        wf.write(chunk)
                        sha.update(chunk)
                        total += len(chunk)

        actual_sha = sha.hexdigest()
        checksum_status = "unverified"
        if row.get("sha256"):
            if actual_sha.lower() != row["sha256"].lower():
                dest.unlink(missing_ok=True)
                raise ValueError(
                    f"Checksum mismatch! Expected {row['sha256']}, got {actual_sha}. Download removed for safety."
                )
            checksum_status = "verified"

        log_event(
            "repository",
            f"Downloaded '{row['name']}' ({total} B, checksum: {checksum_status}) from {row['repo_name']}",
            details={"url": url, "warnings_acknowledged": warnings, "saved_to": str(dest)},
        )
        return {
            "ok": True,
            "filename": safe_name,
            "saved_path": str(dest),
            "size_bytes": total,
            "sha256": actual_sha,
            "checksum_status": checksum_status,
            "category": row["category"],
            "warnings": warnings,
        }


repo_service = RepoService()
