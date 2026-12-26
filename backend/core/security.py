"""LAN restriction, device pairing, session tokens, and sensitive data redaction."""
from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
import time
from typing import Any

from backend.core.database import db
from backend.core.events import event_bus

SESSION_COOKIE_NAME = "nexora_session"
HOST_LOOPBACK_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
)
PRIVATE_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),  # Tailscale / CGNAT LAN
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)

_SENSITIVE_KEY_RE = re.compile(
    r"(pass|password|passwd|secret|token|authorization|cookie|key|cpukey|dvdkey|consoleid|serial|xuid)",
    re.IGNORECASE,
)


def parse_ip(raw_ip: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not raw_ip:
        return None
    cleaned = raw_ip.split("%")[0].strip()
    if cleaned.startswith("::ffff:"):
        cleaned = cleaned[7:]
    try:
        return ipaddress.ip_address(cleaned)
    except ValueError:
        return None


def is_loopback(raw_ip: str | None) -> bool:
    addr = parse_ip(raw_ip)
    if addr is None:
        return False
    return any(addr in net for net in HOST_LOOPBACK_NETWORKS)


def is_lan_ip(raw_ip: str | None) -> bool:
    addr = parse_ip(raw_ip)
    if addr is None:
        return False
    return any(addr in net for net in PRIVATE_NETWORKS)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def redact_value(data: Any) -> Any:
    """Recursively redact passwords, tokens, and secrets for logs/diagnostic export."""
    if isinstance(data, dict):
        out = {}
        for k, v in data.items():
            if _SENSITIVE_KEY_RE.search(str(k)) and v:
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_value(v)
        return out
    if isinstance(data, list):
        return [redact_value(item) for item in data]
    if isinstance(data, str):
        # Redact inline URL credentials user:pass@host
        return re.sub(r"(://[^:/\s]+:)([^@/\s]+)(@)", r"\1[REDACTED]\3", data)
    return data


def detect_device_type(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if "nexoradesktop" in ua or "webkitgtk" in ua:
        return "linux_desktop"
    if "android" in ua:
        return "android"
    if "iphone" in ua or "ipad" in ua:
        return "ios"
    if "windows" in ua:
        return "windows"
    if "linux" in ua:
        return "linux_browser"
    return "browser"


def get_device_by_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    token_hash = hash_token(token)
    row = db.query_one(
        "SELECT * FROM devices WHERE token_hash = ? AND status = 'approved'",
        (token_hash,),
    )
    if row:
        db.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (time.time(), row["id"]))
        row.pop("token_hash", None)
    return row


def ensure_host_desktop_device(token_override: str | None = None) -> tuple[dict[str, Any], str]:
    """Ensure the local Linux desktop has a persistent trusted device token."""
    existing = db.query_one(
        "SELECT * FROM devices WHERE is_host_desktop = 1 AND status = 'approved' LIMIT 1"
    )
    if token_override:
        token = token_override
        th = hash_token(token)
        now = time.time()
        if existing:
            db.execute(
                "UPDATE devices SET token_hash = ?, last_seen_at = ? WHERE id = ?",
                (th, now, existing["id"]),
            )
            existing.pop("token_hash", None)
            return existing, token
        dev_id = f"dev-host-{secrets.token_hex(4)}"
        db.execute(
            """
            INSERT INTO devices (id, name, device_type, user_agent, ip_address, status,
                token_hash, is_host_desktop, created_at, approved_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, 'approved', ?, 1, ?, ?, ?)
            """,
            (dev_id, "Linux Host Desktop", "linux_desktop", "NexoraDesktop", "127.0.0.1", th, now, now, now),
        )
        row = db.query_one("SELECT * FROM devices WHERE id = ?", (dev_id,))
        assert row is not None
        row.pop("token_hash", None)
        return row, token

    token = secrets.token_urlsafe(32)
    return ensure_host_desktop_device(token_override=token)


def create_pairing_request(name: str, user_agent: str, ip_address: str) -> tuple[dict[str, Any], str]:
    """Create a pending device pairing request and return (device, raw_token)."""
    now = time.time()
    dev_id = f"dev-{secrets.token_hex(6)}"
    code = f"{secrets.randbelow(900000) + 100000}"
    raw_token = secrets.token_urlsafe(32)
    th = hash_token(raw_token)
    dtype = detect_device_type(user_agent)
    clean_name = (name or f"{dtype.replace('_', ' ').title()}").strip()[:80]
    db.execute(
        """
        INSERT INTO devices (id, name, device_type, user_agent, ip_address, pairing_code,
            status, token_hash, is_host_desktop, created_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, 0, ?, ?)
        """,
        (dev_id, clean_name, dtype, (user_agent or "")[:300], ip_address, code, th, now, now),
    )
    row = db.query_one("SELECT * FROM devices WHERE id = ?", (dev_id,))
    assert row is not None
    row.pop("token_hash", None)
    event_bus.emit_threadsafe("pairing_requested", {"device": row}, host_only=True)
    return row, raw_token


def approve_device(device_id: str) -> dict[str, Any] | None:
    row = db.query_one("SELECT * FROM devices WHERE id = ?", (device_id,))
    if not row or row["status"] == "revoked":
        return None
    now = time.time()
    db.execute(
        "UPDATE devices SET status = 'approved', approved_at = ?, pairing_code = NULL WHERE id = ?",
        (now, device_id),
    )
    updated = db.query_one("SELECT * FROM devices WHERE id = ?", (device_id,))
    assert updated is not None
    updated.pop("token_hash", None)
    event_bus.emit_threadsafe("pairing_updated", {"device": updated})
    return updated


def deny_device(device_id: str) -> dict[str, Any] | None:
    row = db.query_one("SELECT * FROM devices WHERE id = ?", (device_id,))
    if not row:
        return None
    db.execute(
        "UPDATE devices SET status = 'denied', token_hash = NULL, pairing_code = NULL WHERE id = ?",
        (device_id,),
    )
    updated = db.query_one("SELECT * FROM devices WHERE id = ?", (device_id,))
    assert updated is not None
    updated.pop("token_hash", None)
    event_bus.emit_threadsafe("pairing_updated", {"device": updated})
    return updated


def revoke_device(device_id: str) -> dict[str, Any] | None:
    row = db.query_one("SELECT * FROM devices WHERE id = ?", (device_id,))
    if not row:
        return None
    now = time.time()
    db.execute(
        "UPDATE devices SET status = 'revoked', token_hash = NULL, revoked_at = ? WHERE id = ?",
        (now, device_id),
    )
    updated = db.query_one("SELECT * FROM devices WHERE id = ?", (device_id,))
    assert updated is not None
    updated.pop("token_hash", None)
    event_bus.emit_threadsafe("pairing_updated", {"device": updated})
    return updated


def list_devices() -> list[dict[str, Any]]:
    rows = db.query(
        """
        SELECT id, name, device_type, user_agent, ip_address, pairing_code, status,
               is_host_desktop, created_at, approved_at, last_seen_at, revoked_at
        FROM devices
        ORDER BY is_host_desktop DESC, created_at DESC
        """
    )
    return rows


def get_device_status_by_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    row = db.query_one(
        """
        SELECT id, name, device_type, ip_address, pairing_code, status, is_host_desktop,
               created_at, approved_at, last_seen_at
        FROM devices WHERE token_hash = ?
        """,
        (hash_token(token),),
    )
    return row
