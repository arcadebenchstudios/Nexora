"""Coordinates console connection, FTPDLL + Aurora FTP + Nova, and opt-in simulator."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from backend.core.database import db
from backend.core.events import event_bus
from backend.core.logger import log_event
from backend.protocols.ftp_client import FtpConfig, XboxFtpClient, test_port_open
from backend.protocols.nova_client import NovaClient, NovaError
from backend.protocols.simulator import simulator


def _normalize_nova_title(raw_title: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw_title or not isinstance(raw_title, dict):
        return None
    if "is_dashboard" in raw_title and "name" in raw_title:
        return raw_title
    path = str(raw_title.get("path") or "")
    tid = str(raw_title.get("titleid") or raw_title.get("title_id") or "").upper()
    is_dash = tid in ("0XFFFE07D1", "FFFE07D1") or path.lower().endswith("\\aurora.xex") or path.lower().endswith("\\dash.xex")
    name = str(raw_title.get("name") or "")
    if not name:
        if is_dash and "aurora" in path.lower():
            name = "Aurora Dashboard"
        elif path:
            parts = path.replace("/", "\\").split("\\")
            name = parts[-1] if parts else tid
        else:
            name = tid or "Unknown Title"
    return {**raw_title, "name": name, "title_id": tid.replace("0X", ""), "is_dashboard": is_dash}


def nova_device_path_to_xbox(path: str) -> str:
    """Convert Xbox kernel path '\\Device\\Harddisk0\\Partition1\\Foo' -> 'Hdd1:\\Foo'."""
    p = (path or "").replace("/", "\\")
    low = p.lower()
    mapping = (
        ("\\device\\harddisk0\\partition1", "Hdd1:"),
        ("\\device\\harddisk0\\partition0", "HddX:"),
        ("\\device\\builtInmu", "OnBoardMU:"),
        ("\\device\\builtinmu", "OnBoardMU:"),
        ("\\device\\mass0", "Usb0:"),
        ("\\device\\mass1", "Usb1:"),
        ("\\device\\mass2", "Usb2:"),
    )
    for prefix, drive in mapping:
        if low.startswith(prefix):
            return drive + p[len(prefix):]
    return p


class ConnectionManager:
    """Single-console connection coordinator (schema supports future multi-console)."""

    def __init__(self) -> None:
        self.status: dict[str, Any] = {
            "configured": False,
            "connected": False,
            "simulation_mode": False,
            "active_method": "ftpdll",
            "ftpdll": {"available": False, "latency_ms": None, "error": "", "capabilities": {}},
            "aurora_ftp": {"available": False, "latency_ms": None, "error": "", "capabilities": {}},
            "nova": {"available": False, "error": "", "running_title": None},
            "system_info": {},
            "drives": [],
            "last_checked_at": None,
            "last_connected_at": None,
        }
        self._last_sim_ports: dict[str, int] | None = None

    @property
    def is_simulation(self) -> bool:
        gen = db.get_setting("general", {})
        return bool(gen.get("simulation_mode", False)) and simulator.running

    def get_console_row(self) -> dict[str, Any]:
        return db.get_active_console()

    def get_public_config(self) -> dict[str, Any]:
        row = self.get_console_row()
        return {
            "id": row["id"],
            "name": row["name"],
            "host": row["host"],
            "ftpdll_port": row["ftpdll_port"],
            "ftpdll_user": row["ftpdll_user"],
            "ftpdll_pass_set": bool(row["ftpdll_pass"]),
            "ftpdll_passive": bool(row["ftpdll_passive"]),
            "aurora_ftp_port": row["aurora_ftp_port"],
            "aurora_ftp_user": row["aurora_ftp_user"],
            "aurora_ftp_pass_set": bool(row["aurora_ftp_pass"]),
            "aurora_ftp_passive": bool(row["aurora_ftp_passive"]),
            "nova_enabled": bool(row["nova_enabled"]),
            "nova_port": row["nova_port"],
            "nova_user": row["nova_user"],
            "nova_pass_set": bool(row["nova_pass"]),
            "timeout_sec": row["timeout_sec"],
            "last_connected_at": row["last_connected_at"],
            "last_synced_at": row["last_synced_at"],
            "simulation_mode": self.is_simulation,
        }

    def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        row = self.get_console_row()
        fields = [
            "name",
            "host",
            "ftpdll_port",
            "ftpdll_user",
            "ftpdll_pass",
            "ftpdll_passive",
            "aurora_ftp_port",
            "aurora_ftp_user",
            "aurora_ftp_pass",
            "aurora_ftp_passive",
            "nova_enabled",
            "nova_port",
            "nova_user",
            "nova_pass",
            "timeout_sec",
        ]
        updates: dict[str, Any] = {}
        for f in fields:
            if f in payload and payload[f] is not None:
                if f.endswith("_pass") and payload[f] == "__KEEP__":
                    continue
                val = payload[f]
                if f.endswith("_passive") or f == "nova_enabled":
                    val = 1 if val else 0
                updates[f] = val
        if updates:
            updates["updated_at"] = time.time()
            set_sql = ", ".join(f"{k} = ?" for k in updates)
            db.execute(
                f"UPDATE consoles SET {set_sql} WHERE id = ?",
                (*updates.values(), row["id"]),
            )
            log_event(
                "connection",
                f"Updated console connection settings for {updates.get('host', row['host']) or 'unconfigured host'}",
                details={"fields": [k for k in updates if not k.endswith("_pass")]},
            )
        return self.get_public_config()

    def enable_simulation(self, enabled: bool) -> dict[str, Any]:
        gen = db.get_setting("general", {})
        if enabled:
            ports = simulator.start()
            self._last_sim_ports = ports
            gen["simulation_mode"] = True
            db.set_setting("general", gen)
            log_event("connection", "Enabled opt-in SIMULATION MODE (local virtual Xbox 360)", "WARNING", ports)
        else:
            simulator.stop()
            self._last_sim_ports = None
            gen["simulation_mode"] = False
            db.set_setting("general", gen)
            self.status["simulation_mode"] = False
            log_event("connection", "Disabled SIMULATION MODE", "INFO")
        event_bus.emit_threadsafe("simulation_changed", {"enabled": self.is_simulation})
        return {"simulation_mode": self.is_simulation, "ports": self._last_sim_ports}

    def get_ftp_config(self, method: str = "auto") -> FtpConfig:
        row = self.get_console_row()
        if self.is_simulation and self._last_sim_ports:
            use_aurora = method == "aurora_ftp"
            return FtpConfig(
                host="127.0.0.1",
                port=self._last_sim_ports["aurora_ftp_port"] if use_aurora else self._last_sim_ports["ftpdll_port"],
                username="xboxftp" if use_aurora else "xbox",
                password="xboxftp" if use_aurora else "xbox",
                passive=use_aurora,
                timeout=8.0,
                method="aurora_ftp" if use_aurora else "ftpdll",
            )
        if method == "auto":
            method = "ftpdll"
        if method == "aurora_ftp":
            if self.status["aurora_ftp"]["available"] or method == "aurora_ftp":
                return FtpConfig(
                    host=row["host"],
                    port=int(row["aurora_ftp_port"]),
                    username=row["aurora_ftp_user"],
                    password=row["aurora_ftp_pass"],
                    passive=bool(row["aurora_ftp_passive"]),
                    timeout=float(row["timeout_sec"]),
                    method="aurora_ftp",
                )
        return FtpConfig(
            host=row["host"],
            port=int(row["ftpdll_port"]),
            username=row["ftpdll_user"],
            password=row["ftpdll_pass"],
            passive=bool(row["ftpdll_passive"]),
            timeout=float(row["timeout_sec"]),
            method="ftpdll",
        )

    def open_ftp(self, method: str = "ftpdll") -> XboxFtpClient:
        """Open a connected FTP client, falling back from Aurora FTP to FTPDLL if needed."""
        if method == "aurora_ftp":
            cfg_a = self.get_ftp_config("aurora_ftp")
            if cfg_a.host:
                try:
                    cli = XboxFtpClient(cfg_a)
                    cli.connect()
                    return cli
                except Exception as err:
                    log_event(
                        "connection",
                        f"Aurora FTP unavailable ({err}); falling back to FTPDLL",
                        "WARNING",
                    )
        cfg = self.get_ftp_config("ftpdll")
        if not cfg.host:
            raise ConnectionError(
                "No Xbox 360 IP address configured. Configure it in Settings / FTPDLL Manager, or enable Simulation Mode."
            )
        cli = XboxFtpClient(cfg)
        cli.connect()
        return cli

    def get_nova_client(self) -> NovaClient | None:
        row = self.get_console_row()
        if self.is_simulation and self._last_sim_ports:
            return NovaClient("127.0.0.1", self._last_sim_ports["nova_port"], "xboxhttp", "xboxhttp", timeout=4.0)
        if not row.get("nova_enabled") or not row.get("host"):
            return None
        return NovaClient(
            row["host"],
            int(row["nova_port"]),
            row["nova_user"],
            row["nova_pass"],
            timeout=min(5.0, float(row["timeout_sec"])),
        )

    def select_transfer_method(
        self,
        requested: str = "auto",
        size_bytes: int = 0,
    ) -> dict[str, Any]:
        """Choose FTPDLL (default) or Aurora FTP and flag when game-close approval is required."""
        if requested == "ftpdll":
            return {"method": "ftpdll", "requires_game_close_approval": False, "reason": "User selected FTPDLL"}
        tcfg = db.get_setting("transfers", {})
        threshold = int(tcfg.get("prefer_aurora_for_mb", 128)) * 1024 * 1024
        aurora_up = bool(self.status["aurora_ftp"]["available"])
        running = self.status["nova"].get("running_title")
        in_game = bool(running and not running.get("is_dashboard", True))

        if requested == "aurora_ftp":
            if aurora_up:
                return {"method": "aurora_ftp", "requires_game_close_approval": False, "reason": "Aurora FTP active"}
            if in_game:
                return {
                    "method": "ftpdll",
                    "requires_game_close_approval": True,
                    "running_title": running,
                    "reason": f"'{running.get('name', 'a game')}' is running; explicit approval required to close it for Aurora FTP.",
                }
            return {"method": "ftpdll", "requires_game_close_approval": False, "reason": "Aurora FTP unavailable; using FTPDLL fallback"}

        # auto mode
        if size_bytes >= threshold and tcfg.get("auto_offer_aurora_ftp", True):
            if aurora_up:
                return {"method": "aurora_ftp", "requires_game_close_approval": False, "reason": "Large transfer using available Aurora FTP"}
            if in_game:
                return {
                    "method": "ftpdll",
                    "requires_game_close_approval": True,
                    "running_title": running,
                    "reason": "Large transfer could benefit from Aurora FTP; approval needed to exit active game.",
                }
        return {"method": "ftpdll", "requires_game_close_approval": False, "reason": "FTPDLL default"}

    async def probe_all(self) -> dict[str, Any]:
        """Probe FTPDLL, Aurora FTP, and Aurora NOVA and persist live telemetry."""
        row = self.get_console_row()
        sim = self.is_simulation
        host = "127.0.0.1" if sim else row["host"].strip()
        now = time.time()

        self.status["configured"] = bool(host)
        self.status["simulation_mode"] = sim
        self.status["last_checked_at"] = now

        if not host:
            self.status["connected"] = False
            self.status["ftpdll"] = {"available": False, "latency_ms": None, "error": "No host configured", "capabilities": {}}
            self.status["aurora_ftp"] = {"available": False, "latency_ms": None, "error": "No host configured", "capabilities": {}}
            self.status["nova"] = {"available": False, "error": "No host configured", "running_title": None}
            event_bus.emit_threadsafe("connection_status", self.status)
            return self.status

        def _probe_ftp(method: str) -> dict[str, Any]:
            cfg = self.get_ftp_config(method)
            if not test_port_open(cfg.host, cfg.port, timeout=1.5):
                return {"available": False, "latency_ms": None, "error": f"Port {cfg.port} closed or unreachable", "capabilities": {}}
            try:
                with XboxFtpClient(cfg) as cli:
                    caps = cli.probe_capabilities()
                return {
                    "available": True,
                    "latency_ms": caps.get("latency_ms"),
                    "error": "",
                    "capabilities": caps,
                }
            except Exception as err:
                return {"available": False, "latency_ms": None, "error": str(err), "capabilities": {}}

        ftpdll_res, aurora_res = await asyncio.gather(
            asyncio.to_thread(_probe_ftp, "ftpdll"),
            asyncio.to_thread(_probe_ftp, "aurora_ftp"),
        )
        self.status["ftpdll"] = ftpdll_res
        self.status["aurora_ftp"] = aurora_res

        # Probe Aurora NOVA REST API
        nova_cli = self.get_nova_client()
        if nova_cli is not None:
            try:
                snap = await nova_cli.collect_snapshot()
                norm_title = _normalize_nova_title(snap.get("title"))
                self.status["nova"] = {
                    "available": True,
                    "error": "",
                    "running_title": norm_title,
                }
                self.status["system_info"] = snap
                # Auto-detect real Aurora installation folder from NOVA /plugin or /title
                detected_aurora = ""
                pl_info = snap.get("plugin") or {}
                pl_root = ((pl_info.get("path") or {}).get("root") or "") if isinstance(pl_info, dict) else ""
                if pl_root and pl_root.lower().endswith("\\plugins"):
                    detected_aurora = nova_device_path_to_xbox(pl_root[:-8])
                elif norm_title and norm_title.get("is_dashboard") and "aurora.xex" in str(norm_title.get("path", "")).lower():
                    xp = nova_device_path_to_xbox(str(norm_title["path"]))
                    detected_aurora = xp.rsplit("\\", 1)[0]
                if detected_aurora:
                    self.status["detected_aurora_dir"] = detected_aurora
            except NovaError as err:
                self.status["nova"] = {"available": False, "error": str(err), "running_title": None}
        else:
            self.status["nova"] = {"available": False, "error": "Disabled or unconfigured", "running_title": None}

        connected = bool(ftpdll_res["available"] or aurora_res["available"])
        was_connected = self.status["connected"]
        self.status["connected"] = connected
        self.status["active_method"] = "ftpdll" if ftpdll_res["available"] else ("aurora_ftp" if aurora_res["available"] else "none")
        if ftpdll_res["available"]:
            self.status["drives"] = ftpdll_res["capabilities"].get("drives", [])
        elif aurora_res["available"]:
            self.status["drives"] = aurora_res["capabilities"].get("drives", [])

        if connected:
            self.status["last_connected_at"] = now
            from backend.core.security import redact_value
            db.execute(
                """
                UPDATE consoles SET last_connected_at = ?, last_capabilities_json = ?,
                    system_info_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    now,
                    json.dumps({"ftpdll": ftpdll_res["capabilities"], "aurora_ftp": aurora_res["capabilities"]}),
                    json.dumps(redact_value(self.status["system_info"])),
                    now,
                    row["id"],
                ),
            )
            if not was_connected:
                log_event(
                    "connection",
                    f"Connected to Xbox 360 ({host}) via {self.status['active_method'].upper()}"
                    + (" [SIMULATION]" if sim else ""),
                    details={"ftpdll": ftpdll_res["available"], "aurora_ftp": aurora_res["available"], "nova": self.status["nova"]["available"]},
                )
        elif was_connected:
            log_event("connection", f"Lost connection to Xbox 360 ({host})", "WARNING")

        event_bus.emit_threadsafe("connection_status", self.status)
        return self.status

    async def return_to_aurora_for_ftp(self, approved: bool) -> dict[str, Any]:
        """Explicit user-approved return to Aurora dashboard so Aurora FTP becomes available."""
        if not approved:
            raise PermissionError("Explicit user approval is required before closing a running game.")
        row = self.get_console_row()
        storage_cfg = db.get_setting("storage", {})
        aurora_dir = self.status.get("detected_aurora_dir") or storage_cfg.get("aurora_dir", "Hdd1:\\Aurora")
        aurora_xex = aurora_dir.rstrip("\\/") + "\\Aurora.xex"
        nova = self.get_nova_client()
        if nova is not None:
            try:
                await nova.launch_title("Aurora.xex", aurora_dir, 0)
                log_event("connection", f"User approved closing active game and launching {aurora_xex} via Aurora NOVA")
                await asyncio.sleep(1.0)
                await self.probe_all()
                return {"ok": True, "method": "nova", "status": self.status}
            except Exception as err:
                log_event("connection", f"NOVA return-to-Aurora failed ({err}), trying FTPDLL quo exec", "WARNING")
        def _exec() -> str:
            with self.open_ftp("ftpdll") as cli:
                return cli.quo_exec(aurora_xex)
        resp = await asyncio.to_thread(_exec)
        log_event("connection", f"User approved closing active game via FTPDLL quo exec: {resp}")
        await asyncio.sleep(1.0)
        await self.probe_all()
        return {"ok": True, "method": "ftpdll_quo_exec", "response": resp, "status": self.status}

    async def power_action(self, action: str, method: str = "auto") -> dict[str, Any]:
        """Execute safe user-confirmed console power commands."""
        act = action.lower()
        if act not in ("reboot", "shutdown", "restart_aurora"):
            raise ValueError(f"Unsupported power action: {action}")
        def _run() -> dict[str, Any]:
            if act == "shutdown" and (method in ("auto", "ftpdll")) and self.status["ftpdll"]["available"]:
                with self.open_ftp("ftpdll") as cli:
                    resp = cli.quo_shutdown()
                    return {"ok": True, "method": "ftpdll", "response": resp}
            site_map = {"reboot": "REBOOT", "shutdown": "SHUTDOWN", "restart_aurora": "RESTART"}
            with self.open_ftp("aurora_ftp") as cli:
                resp = cli.site_command(site_map[act])
                return {"ok": True, "method": cli.cfg.method, "response": resp}
        res = await asyncio.to_thread(_run)
        log_event("connection", f"Console power command '{act}' sent via {res['method']}: {res['response']}", "WARNING")
        return res


connection_manager = ConnectionManager()
