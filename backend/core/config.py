"""Nexora backend configuration and path management."""
from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

APP_NAME = "Nexora"
APP_VERSION = "0.9.2"

# Support both source checkout and PyInstaller frozen standalone executables
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    ROOT_DIR = Path(sys._MEIPASS)  # type: ignore[attr-defined]
else:
    ROOT_DIR = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"

if os.environ.get("NEXORA_DATA_DIR"):
    DEFAULT_DATA_DIR = Path(os.environ["NEXORA_DATA_DIR"])
elif os.name == "nt":
    DEFAULT_DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Nexora"
else:
    DEFAULT_DATA_DIR = Path.home() / ".local" / "share" / "nexora"
DATA_DIR = DEFAULT_DATA_DIR
DB_PATH = DATA_DIR / "nexora.db"
CACHE_DIR = DATA_DIR / "cache"
COVERS_DIR = CACHE_DIR / "covers"
ASSETS_DIR = CACHE_DIR / "assets"
SKINS_DIR = DATA_DIR / "skins"
BACKUPS_DIR = DATA_DIR / "backups"
DOWNLOADS_DIR = DATA_DIR / "downloads"
QUICKINSTALL_STAGING_DIR = DATA_DIR / "quickinstall_staging"
QUICKINSTALL_WATCH_DIR = DATA_DIR / "quickinstall_inbox"
SPEEDTEST_DIR = DATA_DIR / "speedtest_tmp"
EXPORTS_DIR = DATA_DIR / "exports"
SIMULATOR_DIR = DATA_DIR / "simulator_fs"


def ensure_directories() -> None:
    """Create all required local runtime directories."""
    for path in (
        DATA_DIR,
        CACHE_DIR,
        COVERS_DIR,
        ASSETS_DIR,
        SKINS_DIR,
        BACKUPS_DIR,
        DOWNLOADS_DIR,
        QUICKINSTALL_STAGING_DIR,
        QUICKINSTALL_WATCH_DIR,
        SPEEDTEST_DIR,
        EXPORTS_DIR,
        SIMULATOR_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)


def get_lan_addresses() -> list[str]:
    """Return local non-loopback IPv4 addresses suitable for LAN pairing."""
    addrs: list[str] = []
    try:
        # Determine primary outbound interface IP without sending traffic
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            primary = s.getsockname()[0]
            if primary and not primary.startswith("127."):
                addrs.append(primary)
    except OSError:
        pass
    try:
        hostname_ips = socket.gethostbyname_ex(socket.gethostname())[2]
        for ip in hostname_ips:
            if ip not in addrs and not ip.startswith("127."):
                addrs.append(ip)
    except OSError:
        pass
    return addrs


def get_host_bind() -> tuple[str, int]:
    """Return (host, port) configured via environment."""
    host = os.environ.get("NEXORA_HOST", "0.0.0.0")
    port = int(os.environ.get("NEXORA_PORT", "8420"))
    return host, port


DEFAULT_THEME = {
    "mode": "dark",
    "variant": "tonal_spot",
    "seed_color": "#6750A4",
    "custom_primary": None,
    "custom_secondary": None,
    "custom_tertiary": None,
    "density": "comfortable",
    "corner_radius": 18,
    "surface_style": "elevated",
    "reduced_motion": False,
    "active_source": "custom",
    "source_skin_name": None,
}

DEFAULT_DASHBOARD_WIDGETS = [
    {"id": "connection", "title": "Console Connection", "visible": True, "order": 0},
    {"id": "storage", "title": "Storage Usage", "visible": True, "order": 1},
    {"id": "library", "title": "Game Library Overview", "visible": True, "order": 2},
    {"id": "activity", "title": "Recent Activity & Transfers", "visible": True, "order": 3},
    {"id": "quickinstall", "title": "Quickinstall Status", "visible": True, "order": 4},
    {"id": "system", "title": "System Information", "visible": True, "order": 5},
    {"id": "plugins", "title": "Installed DashLaunch Plugins", "visible": True, "order": 6},
    {"id": "network", "title": "Network Performance", "visible": True, "order": 7},
    {"id": "recent_games", "title": "Recently Installed Games", "visible": True, "order": 8},
]

DEFAULT_SETTINGS = {
    "general": {
        "auto_start_backend": True,
        "restrict_to_lan": True,
        "require_pairing_for_lan": True,
        "host_port": 8420,
        "default_view": "dashboard",
        "simulation_mode": False,
        "simulation_auto_start": False,
    },
    "transfers": {
        "max_concurrent": 2,
        "default_overwrite": "ask",
        "verify_size": True,
        "auto_resume": True,
        "prefer_aurora_for_mb": 128,
        "auto_offer_aurora_ftp": True,
        "chunk_size_kb": 64,
        "max_retries": 3,
    },
    "quickinstall": {
        "enabled": True,
        "watch_dir": str(QUICKINSTALL_WATCH_DIR),
        "poll_interval_sec": 4,
        "target_storage": "Hdd1:",
        "target_games_dir": "Games",
        "overwrite_existing": False,
        "delete_zip_after_extract": False,
        "delete_extracted_after_transfer": True,
        "min_free_disk_mb": 2048,
        "max_archive_size_mb": 20480,
        "allowed_extensions": [".zip", ".rar", ".7z"],
        "auto_apply_cover": True,
        "preferred_method": "auto",
        "auto_cleanup": True,
    },
    "storage": {
        "scan_locations": ["Hdd1:\\Games", "Hdd1:\\Content\\0000000000000000", "Usb0:\\Games"],
        "low_space_warning_gb": 10.0,
        "low_space_warning_pct": 10.0,
        "aurora_dir": "Hdd1:\\Aurora",
        "dashlaunch_ini_path": "Hdd1:\\launch.ini",
        "speedtest_dir": "Hdd1:\\_nexora_speedtest",
    },
    "sync": {
        "enabled": True,
        "on_startup": True,
        "on_connect": True,
        "interval_sec": 180,
        "sync_covers": True,
        "sync_storage": True,
        "sync_dashlaunch": True,
    },
    "notifications": {
        "enabled": True,
        "desktop_enabled": True,
        "browser_enabled": True,
        "categories": {
            "transfer_success": True,
            "transfer_failed": True,
            "quickinstall": True,
            "new_game": True,
            "low_storage": True,
            "sync_failed": True,
            "repo_update": True,
            "install": True,
            "uninstall": True,
            "dashlaunch": True,
            "pairing": True,
        },
    },
    "logging": {
        "level": "INFO",
        "retention_days": 30,
        "max_entries": 10000,
    },
    "dashboard": {
        "widgets": DEFAULT_DASHBOARD_WIDGETS,
    },
    "theme": DEFAULT_THEME,
}
