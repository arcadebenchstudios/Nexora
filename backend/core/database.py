"""SQLite persistence layer with WAL mode and thread-safe access."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from backend.core import config

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS consoles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL DEFAULT 'Xbox 360',
    host TEXT NOT NULL DEFAULT '',
    ftpdll_port INTEGER NOT NULL DEFAULT 7564,
    ftpdll_user TEXT NOT NULL DEFAULT 'xbox',
    ftpdll_pass TEXT NOT NULL DEFAULT 'xbox',
    ftpdll_passive INTEGER NOT NULL DEFAULT 0,
    aurora_ftp_port INTEGER NOT NULL DEFAULT 21,
    aurora_ftp_user TEXT NOT NULL DEFAULT 'xboxftp',
    aurora_ftp_pass TEXT NOT NULL DEFAULT 'xboxftp',
    aurora_ftp_passive INTEGER NOT NULL DEFAULT 1,
    nova_enabled INTEGER NOT NULL DEFAULT 1,
    nova_port INTEGER NOT NULL DEFAULT 9999,
    nova_user TEXT NOT NULL DEFAULT 'xboxhttp',
    nova_pass TEXT NOT NULL DEFAULT 'xboxhttp',
    timeout_sec REAL NOT NULL DEFAULT 12.0,
    is_active INTEGER NOT NULL DEFAULT 1,
    last_connected_at REAL,
    last_synced_at REAL,
    last_capabilities_json TEXT DEFAULT '{}',
    system_info_json TEXT DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    device_type TEXT NOT NULL DEFAULT 'browser',
    user_agent TEXT DEFAULT '',
    ip_address TEXT DEFAULT '',
    pairing_code TEXT,
    status TEXT NOT NULL DEFAULT 'pending', -- pending | approved | revoked | denied
    token_hash TEXT,
    is_host_desktop INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    approved_at REAL,
    last_seen_at REAL,
    revoked_at REAL
);

CREATE TABLE IF NOT EXISTS games (
    id TEXT PRIMARY KEY,
    console_id INTEGER NOT NULL DEFAULT 1,
    title_id TEXT DEFAULT '',
    media_id TEXT DEFAULT '',
    name TEXT NOT NULL,
    sort_name TEXT DEFAULT '',
    storage_device TEXT DEFAULT '',
    path TEXT NOT NULL,
    executable TEXT DEFAULT 'default.xex',
    game_type TEXT DEFAULT 'xex', -- xex | god | xbla | homebrew | emulator | unknown
    size_bytes INTEGER NOT NULL DEFAULT 0,
    file_count INTEGER NOT NULL DEFAULT 0,
    version TEXT DEFAULT '',
    base_version TEXT DEFAULT '',
    disc_number INTEGER DEFAULT 1,
    disc_count INTEGER DEFAULT 1,
    is_favorite INTEGER NOT NULL DEFAULT 0,
    is_protected INTEGER NOT NULL DEFAULT 0,
    categories_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    playtime_minutes INTEGER,
    playtime_source TEXT NOT NULL DEFAULT 'unavailable', -- aurora_verified | nexora_tracked | estimated | unavailable
    last_played_at REAL,
    installed_at REAL,
    cover_cache_path TEXT DEFAULT '',
    bg_cache_path TEXT DEFAULT '',
    has_asset_file INTEGER NOT NULL DEFAULT 0,
    asset_path TEXT DEFAULT '',
    health_status TEXT NOT NULL DEFAULT 'ok', -- ok | missing_exec | empty_dir | duplicate | unknown
    health_detail TEXT DEFAULT '',
    source_of_truth TEXT NOT NULL DEFAULT 'cached', -- console_live | aurora_db | cached | simulation
    raw_metadata_json TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL,
    UNIQUE(console_id, path)
);

CREATE TABLE IF NOT EXISTS game_categories (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    color TEXT DEFAULT '#6750A4',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS play_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id TEXT NOT NULL,
    console_id INTEGER NOT NULL DEFAULT 1,
    launched_via TEXT NOT NULL, -- aurora_nova | ftpdll_quo_exec
    started_at REAL NOT NULL,
    ended_at REAL,
    duration_minutes INTEGER
);

CREATE TABLE IF NOT EXISTS transfers (
    id TEXT PRIMARY KEY,
    console_id INTEGER NOT NULL DEFAULT 1,
    direction TEXT NOT NULL, -- upload | download
    source_path TEXT NOT NULL,
    dest_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    transferred_bytes INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued', -- queued | active | paused | completed | failed | cancelled
    method TEXT NOT NULL DEFAULT 'ftpdll', -- ftpdll | aurora_ftp | local
    overwrite_policy TEXT NOT NULL DEFAULT 'ask',
    verify_integrity INTEGER NOT NULL DEFAULT 1,
    verified INTEGER NOT NULL DEFAULT 0,
    source_module TEXT NOT NULL DEFAULT 'file_manager',
    group_id TEXT DEFAULT '',
    speed_bps REAL NOT NULL DEFAULT 0,
    retries INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    error_message TEXT DEFAULT '',
    created_at REAL NOT NULL,
    started_at REAL,
    completed_at REAL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS quickinstall_jobs (
    id TEXT PRIMARY KEY,
    source_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    job_type TEXT NOT NULL DEFAULT 'zip_game', -- zip_game | plugin_xex | standalone_xex
    origin TEXT NOT NULL DEFAULT 'linux_watcher', -- linux_watcher | manual_upload | android_upload | repository
    status TEXT NOT NULL DEFAULT 'detected',
    -- detected | validating | extracting | ready_transfer | transferring | applying_cover | verifying | completed | failed | cancelled
    stage_message TEXT DEFAULT '',
    progress_pct REAL NOT NULL DEFAULT 0,
    archive_size_bytes INTEGER NOT NULL DEFAULT 0,
    extracted_size_bytes INTEGER NOT NULL DEFAULT 0,
    staging_dir TEXT DEFAULT '',
    game_name TEXT DEFAULT '',
    title_id TEXT DEFAULT '',
    target_path TEXT DEFAULT '',
    cover_found TEXT DEFAULT '',
    cover_valid INTEGER NOT NULL DEFAULT 0,
    cover_applied INTEGER NOT NULL DEFAULT 0,
    zip_deleted INTEGER NOT NULL DEFAULT 0,
    extracted_deleted INTEGER NOT NULL DEFAULT 0,
    transfer_method TEXT DEFAULT '',
    transfer_group_id TEXT DEFAULT '',
    error_message TEXT DEFAULT '',
    logs_json TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    completed_at REAL
);

CREATE TABLE IF NOT EXISTS storage_cache (
    console_id INTEGER NOT NULL DEFAULT 1,
    device_name TEXT NOT NULL,
    total_bytes INTEGER,
    used_bytes INTEGER,
    free_bytes INTEGER,
    size_source TEXT NOT NULL DEFAULT 'unknown', -- nova | ftp_stat | scan_sum | simulation | unknown
    tree_json TEXT NOT NULL DEFAULT '{}',
    large_files_json TEXT NOT NULL DEFAULT '[]',
    duplicates_json TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL,
    PRIMARY KEY(console_id, device_name)
);

CREATE TABLE IF NOT EXISTS speedtest_history (
    id TEXT PRIMARY KEY,
    console_id INTEGER NOT NULL DEFAULT 1,
    method TEXT NOT NULL, -- ftpdll | aurora_ftp
    device TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL,
    upload_avg_bps REAL,
    upload_peak_bps REAL,
    upload_elapsed_sec REAL,
    download_avg_bps REAL,
    download_peak_bps REAL,
    download_elapsed_sec REAL,
    cleanup_ok INTEGER NOT NULL DEFAULT 1,
    cleanup_error TEXT DEFAULT '',
    samples_json TEXT NOT NULL DEFAULT '[]',
    is_simulation INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS dashlaunch_backups (
    id TEXT PRIMARY KEY,
    console_id INTEGER NOT NULL DEFAULT 1,
    label TEXT DEFAULT '',
    remote_path TEXT NOT NULL,
    content TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    reason TEXT DEFAULT 'auto_before_save',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS skins_meta (
    id TEXT PRIMARY KEY,
    console_id INTEGER NOT NULL DEFAULT 1,
    name TEXT NOT NULL,
    version TEXT DEFAULT '',
    author TEXT DEFAULT '',
    remote_path TEXT DEFAULT '',
    local_backup_path TEXT DEFAULT '',
    palette_json TEXT DEFAULT '{}',
    is_installed INTEGER NOT NULL DEFAULT 1,
    source_repo_id TEXT DEFAULT '',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS repositories (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT DEFAULT '',
    description TEXT DEFAULT '',
    repo_type TEXT NOT NULL DEFAULT 'custom', -- builtin | custom
    trusted INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_refreshed_at REAL,
    last_error TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS repo_items (
    id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL, -- homebrew | app | plugin | skin | utility
    version TEXT DEFAULT '',
    author TEXT DEFAULT '',
    description TEXT DEFAULT '',
    download_url TEXT DEFAULT '',
    info_url TEXT DEFAULT '',
    filename TEXT DEFAULT '',
    size_bytes INTEGER,
    sha256 TEXT DEFAULT '',
    signature TEXT DEFAULT '',
    install_target TEXT DEFAULT '',
    availability TEXT NOT NULL DEFAULT 'direct', -- direct | external_only | local_bundle
    metadata_json TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL,
    FOREIGN KEY(repo_id) REFERENCES repositories(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'info', -- info | success | warning | error
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    target_view TEXT DEFAULT 'dashboard',
    target_ref TEXT DEFAULT '',
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL, -- activity | transfer | connection | sync | quickinstall | repository | dashlaunch | system
    level TEXT NOT NULL DEFAULT 'INFO', -- DEBUG | INFO | WARNING | ERROR
    message TEXT NOT NULL,
    details_json TEXT DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_logs_category_time ON logs(category, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_transfers_status ON transfers(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_games_title_id ON games(title_id);
CREATE INDEX IF NOT EXISTS idx_notifications_read ON notifications(is_read, created_at DESC);

CREATE TABLE IF NOT EXISTS bookmarks (
    id TEXT PRIMARY KEY,
    pane TEXT NOT NULL DEFAULT 'console', -- console | local
    label TEXT NOT NULL,
    path TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS organizer_history (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL, -- local | console
    rule_name TEXT NOT NULL,
    operations_json TEXT NOT NULL,
    undone INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
"""


class Database:
    """Thread-safe SQLite database wrapper."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path or config.DB_PATH)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=30.0,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=10000")
            self._local.conn = conn
        return conn

    def initialize(self) -> None:
        with self._init_lock:
            if self._initialized:
                return
            conn = self._connect()
            conn.executescript(SCHEMA_SQL)
            now = time.time()
            # Ensure default single console row exists
            row = conn.execute("SELECT id FROM consoles LIMIT 1").fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO consoles (name, host, ftpdll_port, ftpdll_user, ftpdll_pass,
                        ftpdll_passive, aurora_ftp_port, aurora_ftp_user, aurora_ftp_pass,
                        aurora_ftp_passive, nova_enabled, nova_port, nova_user, nova_pass,
                        created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "Xbox 360",
                        "",
                        7564,
                        "xbox",
                        "xbox",
                        0,
                        21,
                        "xboxftp",
                        "xboxftp",
                        1,
                        1,
                        9999,
                        "xboxhttp",
                        "xboxhttp",
                        now,
                        now,
                    ),
                )
            # Seed default settings keys if absent
            for key, value in config.DEFAULT_SETTINGS.items():
                existing = conn.execute(
                    "SELECT key FROM settings WHERE key = ?", (key,)
                ).fetchone()
                if existing is None:
                    conn.execute(
                        "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)",
                        (key, json.dumps(value), now),
                    )
            # Seed useful default bookmarks
            if conn.execute("SELECT COUNT(*) FROM bookmarks").fetchone()[0] == 0:
                defaults = [
                    ("bm-games", "console", "Games", "Hdd1:\\Games"),
                    ("bm-aurora", "console", "Aurora", "Hdd1:\\Aurora"),
                    ("bm-skins", "console", "Aurora Skins", "Hdd1:\\Aurora\\Skins"),
                    ("bm-appdata", "console", "Aurora Data", "Hdd1:\\Aurora\\Data"),
                    ("bm-content", "console", "Content (GOD/XBLA/DLC)", "Hdd1:\\Content\\0000000000000000"),
                    ("bm-usb", "console", "USB0 Games", "Usb0:\\Games"),
                    ("bm-local-qi", "local", "Quickinstall Inbox", str(config.QUICKINSTALL_WATCH_DIR)),
                    ("bm-local-dl", "local", "Downloads", str(config.DOWNLOADS_DIR)),
                ]
                for bid, pane, label, path in defaults:
                    conn.execute(
                        "INSERT INTO bookmarks (id, pane, label, path, created_at) VALUES (?, ?, ?, ?, ?)",
                        (bid, pane, label, path, now),
                    )
            # Seed default game categories
            if conn.execute("SELECT COUNT(*) FROM game_categories").fetchone()[0] == 0:
                cats = [
                    ("cat-action", "Action", "#D0BCFF"),
                    ("cat-rpg", "RPG", "#CCC2DC"),
                    ("cat-racing", "Racing", "#EFB8C8"),
                    ("cat-shooter", "Shooter", "#F2B8B5"),
                    ("cat-indie", "XBLA / Indie", "#B5EAD7"),
                    ("cat-homebrew", "Homebrew", "#FFD8A8"),
                ]
                for cid, name, color in cats:
                    conn.execute(
                        "INSERT INTO game_categories (id, name, color, created_at) VALUES (?, ?, ?, ?)",
                        (cid, name, color, now),
                    )
            conn.commit()
            self._initialized = True

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        conn = self._connect()
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        conn = self._connect()
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self.transaction() as conn:
            cur = conn.execute(sql, params)
            return cur.lastrowid or cur.rowcount

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.query_one("SELECT value_json FROM settings WHERE key = ?", (key,))
        if not row:
            return default if default is not None else config.DEFAULT_SETTINGS.get(key)
        try:
            return json.loads(row["value_json"])
        except json.JSONDecodeError:
            return default

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            """
            INSERT INTO settings (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
            """,
            (key, json.dumps(value), time.time()),
        )

    def get_all_settings(self) -> dict[str, Any]:
        rows = self.query("SELECT key, value_json FROM settings")
        result = dict(config.DEFAULT_SETTINGS)
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value_json"])
            except json.JSONDecodeError:
                pass
        return result

    def get_active_console(self) -> dict[str, Any]:
        row = self.query_one("SELECT * FROM consoles WHERE is_active = 1 ORDER BY id LIMIT 1")
        if row is None:
            self.initialize()
            row = self.query_one("SELECT * FROM consoles ORDER BY id LIMIT 1")
        assert row is not None
        row["last_capabilities"] = json.loads(row.get("last_capabilities_json") or "{}")
        row["system_info"] = json.loads(row.get("system_info_json") or "{}")
        return row

    def close_thread_conn(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None


db = Database()
