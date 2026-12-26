"""Centralized structured logging and redacted diagnostic report generation."""
from __future__ import annotations

import json
import platform
import time
from pathlib import Path
from typing import Any

from backend.core import config
from backend.core.database import db
from backend.core.events import event_bus
from backend.core.security import redact_value

VALID_CATEGORIES = {
    "activity",
    "transfer",
    "connection",
    "sync",
    "quickinstall",
    "repository",
    "dashlaunch",
    "system",
}


def log_event(
    category: str,
    message: str,
    level: str = "INFO",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cat = category if category in VALID_CATEGORIES else "activity"
    lvl = level.upper()
    if lvl not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        lvl = "INFO"
    safe_message = redact_value(str(message))
    safe_details = redact_value(details or {})
    now = time.time()
    entry_id = db.execute(
        "INSERT INTO logs (category, level, message, details_json, created_at) VALUES (?, ?, ?, ?, ?)",
        (cat, lvl, safe_message, json.dumps(safe_details), now),
    )
    entry = {
        "id": entry_id,
        "category": cat,
        "level": lvl,
        "message": safe_message,
        "details": safe_details,
        "created_at": now,
    }
    event_bus.emit_threadsafe("log_entry", entry)
    return entry


def query_logs(
    *,
    category: str | None = None,
    level: str | None = None,
    search: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if category and category != "all":
        clauses.append("category = ?")
        params.append(category)
    if level and level != "all":
        clauses.append("level = ?")
        params.append(level.upper())
    if search:
        clauses.append("(message LIKE ? OR details_json LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.extend([max(1, min(limit, 1000)), max(0, offset)])
    rows = db.query(
        f"SELECT * FROM logs {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        tuple(params),
    )
    for r in rows:
        try:
            r["details"] = json.loads(r.pop("details_json") or "{}")
        except json.JSONDecodeError:
            r["details"] = {}
    return rows


def prune_logs() -> int:
    cfg = db.get_setting("logging", {})
    retention_days = int(cfg.get("retention_days", 30))
    max_entries = int(cfg.get("max_entries", 10000))
    cutoff = time.time() - retention_days * 86400
    deleted = 0
    with db.transaction() as conn:
        cur = conn.execute("DELETE FROM logs WHERE created_at < ?", (cutoff,))
        deleted += cur.rowcount
        count = conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0]
        if count > max_entries:
            excess = count - max_entries
            cur2 = conn.execute(
                "DELETE FROM logs WHERE id IN (SELECT id FROM logs ORDER BY created_at ASC LIMIT ?)",
                (excess,),
            )
            deleted += cur2.rowcount
    return deleted


def export_diagnostic_report() -> dict[str, Any]:
    """Generate a redacted JSON diagnostic report for troubleshooting."""
    console = db.get_active_console()
    settings = db.get_all_settings()
    recent_logs = query_logs(limit=500)
    failed_transfers = db.query(
        "SELECT * FROM transfers WHERE status IN ('failed', 'cancelled') ORDER BY updated_at DESC LIMIT 50"
    )
    failed_qi = db.query(
        "SELECT * FROM quickinstall_jobs WHERE status = 'failed' ORDER BY updated_at DESC LIMIT 50"
    )
    report = {
        "app": config.APP_NAME,
        "version": config.APP_VERSION,
        "generated_at": time.time(),
        "host": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "lan_addresses": config.get_lan_addresses(),
        },
        "console": redact_value(console),
        "settings": redact_value(settings),
        "failed_transfers": redact_value(failed_transfers),
        "failed_quickinstall": redact_value(failed_qi),
        "recent_logs": recent_logs,
    }
    return report


def save_diagnostic_export() -> Path:
    report = export_diagnostic_report()
    config.EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    path = config.EXPORTS_DIR / f"nexora_diagnostics_{ts}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return path
