"""Centralized notification hub (in-app, WebSocket, desktop Libnotify, PWA)."""
from __future__ import annotations

import secrets
import shutil
import subprocess
import time
from typing import Any

from backend.core.database import db
from backend.core.events import event_bus


def _send_linux_desktop_fallback(title: str, message: str, level: str) -> None:
    """Emit a native desktop notification via notify-send only when no desktop WS client handles it."""
    if shutil.which("notify-send") is None:
        return
    urgency = "critical" if level == "error" else ("normal" if level in ("warning", "success") else "low")
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Nexora", "-u", urgency, title, message],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def notify(
    category: str,
    title: str,
    message: str,
    *,
    level: str = "info",
    target_view: str = "dashboard",
    target_ref: str = "",
) -> dict[str, Any] | None:
    """Persist and broadcast a notification honoring user category settings."""
    cfg = db.get_setting("notifications", {})
    if not cfg.get("enabled", True):
        return None
    cats = cfg.get("categories", {})
    if category in cats and not cats[category]:
        return None

    nid = f"ntf-{secrets.token_hex(6)}"
    now = time.time()
    db.execute(
        """
        INSERT INTO notifications (id, category, level, title, message, target_view, target_ref, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (nid, category, level, title[:120], message[:500], target_view, target_ref, now),
    )
    record = {
        "id": nid,
        "category": category,
        "level": level,
        "title": title[:120],
        "message": message[:500],
        "target_view": target_view,
        "target_ref": target_ref,
        "is_read": 0,
        "created_at": now,
    }
    event_bus.emit_threadsafe("notification", record)

    if cfg.get("desktop_enabled", True):
        has_host_desktop = any(c.get("is_host_desktop") for c in event_bus.get_clients())
        if not has_host_desktop:
            _send_linux_desktop_fallback(title, message, level)
    return record


def list_notifications(limit: int = 80, unread_only: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM notifications"
    if unread_only:
        sql += " WHERE is_read = 0"
    sql += " ORDER BY created_at DESC LIMIT ?"
    return db.query(sql, (max(1, min(limit, 500)),))


def mark_read(notification_id: str | None = None) -> None:
    if notification_id:
        db.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notification_id,))
    else:
        db.execute("UPDATE notifications SET is_read = 1")
    event_bus.emit_threadsafe("notifications_cleared", {"id": notification_id})


def unread_count() -> int:
    row = db.query_one("SELECT COUNT(*) AS cnt FROM notifications WHERE is_read = 0")
    return int(row["cnt"]) if row else 0
