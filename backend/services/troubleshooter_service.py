"""Built-in troubleshooting assistant distinguishing confirmed errors from probable causes."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from backend.core import config
from backend.core.database import db
from backend.services.connection_manager import connection_manager
from backend.services.dashlaunch_service import dashlaunch_service
from backend.services.storage_service import storage_service


class TroubleshooterService:
    """Runs non-destructive diagnostic checks and provides clear remediation steps."""

    async def diagnose(self) -> dict[str, Any]:
        findings: list[dict[str, Any]] = []
        console = connection_manager.get_console_row()
        conn = connection_manager.status

        # 1. Connection & FTPDLL checks
        if not connection_manager.is_simulation and not console.get("host"):
            findings.append({
                "id": "no-host",
                "severity": "warning",
                "certainty": "confirmed",
                "category": "connection",
                "title": "No Xbox 360 IP address configured",
                "detail": "Console host IP is empty, so Nexora cannot connect to FTPDLL or Aurora.",
                "actions": [
                    "Enter your Xbox 360's LAN IP address in FTPDLL Manager (default port 7564).",
                    "Or enable opt-in Simulation Mode from Settings to explore Nexora locally.",
                ],
                "target_view": "ftpdll",
            })
        elif not conn.get("connected"):
            findings.append({
                "id": "ftp-unreachable",
                "severity": "error",
                "certainty": "confirmed",
                "category": "connection",
                "title": "Console FTP server unreachable",
                "detail": f"FTPDLL error: {conn['ftpdll'].get('error') or 'unreachable'}. Aurora FTP error: {conn['aurora_ftp'].get('error') or 'unreachable'}.",
                "actions": [
                    "Verify the Xbox 360 is powered on and connected to the same LAN subnet.",
                    "Confirm ftpdll.xex is loaded in DashLaunch launch.ini [Plugins] and listening on port 7564.",
                    "Probable cause: firewall blocking Active-mode FTP data connections or IP address changed via DHCP.",
                ],
                "target_view": "ftpdll",
            })
        elif not conn["nova"].get("available"):
            findings.append({
                "id": "nova-unavailable",
                "severity": "warning",
                "certainty": "probable",
                "category": "connection",
                "title": "Aurora NOVA WebUI (port 9999) not reachable",
                "detail": conn["nova"].get("error") or "Direct Aurora game launching and live temperature telemetry require NOVA.",
                "actions": [
                    "Ensure Aurora is currently running and NOVA WebUI plugin is enabled on port 9999.",
                    "Verify NOVA credentials (default: xboxhttp / xboxhttp).",
                ],
                "target_view": "ftpdll",
            })

        # 2. Failed transfers
        failed_trf = db.query("SELECT id, filename, error_message, method FROM transfers WHERE status = 'failed' ORDER BY updated_at DESC LIMIT 10")
        if failed_trf:
            findings.append({
                "id": "failed-transfers",
                "severity": "error",
                "certainty": "confirmed",
                "category": "transfers",
                "title": f"{len(failed_trf)} failed transfer(s) in history",
                "detail": f"Latest: {failed_trf[0]['filename']} ({failed_trf[0]['method'].upper()}) — {failed_trf[0]['error_message']}",
                "actions": [
                    "Open Transfer Queue to retry failed transfers with automatic resume.",
                    "If using FTPDLL for very large files, switch to Aurora FTP for faster & more stable transfers.",
                ],
                "target_view": "transfers",
            })

        # 3. Quickinstall failures & local disk space
        qi_cfg = db.get_setting("quickinstall", {})
        watch_dir = Path(qi_cfg.get("watch_dir") or config.QUICKINSTALL_WATCH_DIR)
        if not watch_dir.exists():
            findings.append({
                "id": "qi-missing-dir",
                "severity": "warning",
                "certainty": "confirmed",
                "category": "quickinstall",
                "title": "Quickinstall watch folder does not exist",
                "detail": str(watch_dir),
                "actions": ["Create the folder or select a valid watch directory in Quickinstall settings."],
                "target_view": "quickinstall",
            })
        else:
            free_mb = shutil.disk_usage(watch_dir).free // (1024 * 1024)
            min_mb = int(qi_cfg.get("min_free_disk_mb", 2048))
            if free_mb < min_mb:
                findings.append({
                    "id": "qi-low-host-disk",
                    "severity": "warning",
                    "certainty": "confirmed",
                    "category": "quickinstall",
                    "title": f"Local disk space below Quickinstall safety margin ({free_mb} MB < {min_mb} MB)",
                    "detail": "Quickinstall pauses extraction when free host disk space is below the configured minimum.",
                    "actions": ["Free disk space on the Linux PC or adjust the minimum free disk safeguard."],
                    "target_view": "quickinstall",
                })
        failed_qi = db.query("SELECT id, filename, error_message FROM quickinstall_jobs WHERE status = 'failed' ORDER BY updated_at DESC LIMIT 5")
        if failed_qi:
            findings.append({
                "id": "qi-failed",
                "severity": "error",
                "certainty": "confirmed",
                "category": "quickinstall",
                "title": f"{len(failed_qi)} failed Quickinstall job(s)",
                "detail": f"Latest: {failed_qi[0]['filename']} — {failed_qi[0]['error_message']}",
                "actions": ["Extracted files were preserved safely. Open Quickinstall to inspect logs and retry."],
                "target_view": "quickinstall",
            })

        # 4. Broken or duplicate games
        broken = db.query("SELECT name, health_status, health_detail FROM games WHERE health_status IN ('missing_exec', 'missing_files', 'empty_dir')")
        if broken:
            findings.append({
                "id": "broken-games",
                "severity": "warning",
                "certainty": "confirmed",
                "category": "games",
                "title": f"{len(broken)} game installation(s) appear incomplete or missing executables",
                "detail": ", ".join(g["name"] for g in broken[:5]),
                "actions": ["Inspect the flagged titles in Game Manager and verify default.xex exists on the console."],
                "target_view": "games",
            })

        # 5. Low console storage
        storage_sum = storage_service.get_cached_summary()
        for dev in storage_sum["devices"]:
            if dev.get("is_low"):
                findings.append({
                    "id": f"low-storage-{dev['device_name']}",
                    "severity": "warning",
                    "certainty": "confirmed",
                    "category": "storage",
                    "title": f"Low free storage on {dev['device_name']}",
                    "detail": f"{dev['free_bytes'] / (1024**3):.1f} GB free remaining.",
                    "actions": ["Open Storage Manager to inspect large files and uninstall recommendations."],
                    "target_view": "storage",
                })

        # 6. DashLaunch missing plugins
        if conn.get("connected"):
            try:
                dl = await dashlaunch_service.load_config()
                missing = [p for p in dl["plugins"] if p.get("missing")]
                if missing:
                    findings.append({
                        "id": "dl-missing-plugins",
                        "severity": "error",
                        "certainty": "confirmed",
                        "category": "dashlaunch",
                        "title": f"{len(missing)} DashLaunch plugin path(s) point to missing files",
                        "detail": ", ".join(f"{p['key']}={p['path']}" for p in missing),
                        "actions": ["Upload the missing .xex plugin or clear the broken slot in DashLaunch Manager."],
                        "target_view": "dashlaunch",
                    })
            except Exception as err:
                findings.append({
                    "id": "dl-read-err",
                    "severity": "info",
                    "certainty": "probable",
                    "category": "dashlaunch",
                    "title": "Could not inspect launch.ini",
                    "detail": str(err),
                    "actions": ["Confirm DashLaunch launch.ini path in Settings (default Hdd1:\\launch.ini)."],
                    "target_view": "dashlaunch",
                })

        # 7. Repository errors
        repo_errs = db.query("SELECT name, last_error FROM repositories WHERE enabled = 1 AND last_error != ''")
        for re_row in repo_errs:
            findings.append({
                "id": f"repo-err-{re_row['name']}",
                "severity": "warning",
                "certainty": "confirmed",
                "category": "repository",
                "title": f"Repository refresh error: {re_row['name']}",
                "detail": re_row["last_error"],
                "actions": ["Check network connectivity and confirm the repository URL returns valid JSON."],
                "target_view": "repositories",
            })

        return {
            "healthy": all(f["severity"] != "error" for f in findings),
            "error_count": sum(1 for f in findings if f["severity"] == "error"),
            "warning_count": sum(1 for f in findings if f["severity"] == "warning"),
            "findings": findings,
        }


troubleshooter_service = TroubleshooterService()
