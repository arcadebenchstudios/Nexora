"""Opt-in simulated Xbox 360 environment (FTPDLL + Aurora FTP + Nova HTTP).

Clearly labeled as SIMULATION MODE across the entire backend and UI so simulated
data is NEVER mistaken for real console hardware verification.
Provides:
- Real TCP FTP server supporting Active & Passive mode, LIST, CWD, PWD, SIZE, REST,
  RETR, STOR, MKD, DELE, RMD, RNFR/RNTO, FEAT, SYST, quo exec, quo shdn, SITE REBOOT/SHUTDOWN/RESTART.
- Real HTTP server implementing Aurora NOVA REST endpoints (JWT /authenticate, /system,
  /temperature, /memory, /title, /title/launch, /smc, /profile, /dashlaunch, /plugin,
  /systemlink/bandwidth, /thread/state).
- Pre-populated virtual drives (Hdd1, Usb0, Flash) with valid XEX2 headers, valid RXEA
  .asset files, DashLaunch launch.ini, Aurora skin ZIPs with rich palettes, and content.db.
"""
from __future__ import annotations

import io
import json
import os
import secrets
import shutil
import socket
import sqlite3
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from PIL import Image, ImageDraw

from backend.core import config
from backend.protocols.aurora_asset import AuroraAssetFile
from backend.protocols.xex_parser import build_synthetic_xex2

SAMPLE_GAMES = [
    {
        "folder": "Halo Reach",
        "title_id": "4D53085B",
        "media_id": "5249A1B2",
        "colors": ((24, 52, 92), (108, 178, 240)),
        "size_mb": 42,
        "drive": "Hdd1",
        "genre": "Shooter",
    },
    {
        "folder": "Forza Horizon",
        "title_id": "4D5309C9",
        "media_id": "388F1020",
        "colors": ((186, 62, 34), (255, 194, 72)),
        "size_mb": 36,
        "drive": "Hdd1",
        "genre": "Racing",
    },
    {
        "folder": "Red Dead Redemption",
        "title_id": "5454082B",
        "media_id": "2841C890",
        "colors": ((148, 24, 24), (242, 166, 73)),
        "size_mb": 54,
        "drive": "Hdd1",
        "genre": "Action",
    },
    {
        "folder": "Mass Effect 2",
        "title_id": "454108CE",
        "media_id": "19C4A011",
        "colors": ((20, 34, 68), (240, 128, 48)),
        "size_mb": 48,
        "drive": "Hdd1",
        "genre": "RPG",
    },
    {
        "folder": "Dark Souls",
        "title_id": "4E4D083A",
        "media_id": "77A12004",
        "colors": ((46, 38, 32), (208, 152, 76)),
        "size_mb": 32,
        "drive": "Usb0",
        "genre": "RPG",
    },
    {
        "folder": "Celeste 360 Homebrew",
        "title_id": "FFFE07D1",
        "media_id": "00001234",
        "colors": ((58, 34, 96), (235, 114, 178)),
        "size_mb": 12,
        "drive": "Usb0",
        "genre": "Homebrew",
    },
]


def _make_art(size: tuple[int, int], c1: tuple[int, int, int], c2: tuple[int, int, int], title: str) -> Image.Image:
    w, h = size
    img = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(c1[0] * (1 - t) + c2[0] * t)
        g = int(c1[1] * (1 - t) + c2[1] * t)
        b = int(c1[2] * (1 - t) + c2[2] * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b, 255))
    draw.rounded_rectangle(
        [max(4, w // 14), max(4, h // 14), w - max(4, w // 14), h - max(4, h // 14)],
        radius=max(6, min(w, h) // 16),
        outline=(255, 255, 255, 150),
        width=max(2, min(w, h) // 64),
    )
    if w >= 120:
        draw.text((w // 10, h // 2 - 8), title[:24], fill=(255, 255, 255, 240))
    return img


def seed_simulator_fs(root: Path) -> None:
    """Populate realistic Xbox 360 virtual drives if not already seeded."""
    marker = root / ".nexora_sim_v1"
    if marker.exists():
        return
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    for d in (
        root / "Hdd1" / "Games",
        root / "Hdd1" / "Content" / "0000000000000000",
        root / "Hdd1" / "Aurora" / "Data" / "Databases",
        root / "Hdd1" / "Aurora" / "Data" / "GameData",
        root / "Hdd1" / "Aurora" / "Skins",
        root / "Hdd1" / "Plugins",
        root / "Usb0" / "Games",
        root / "Flash",
    ):
        d.mkdir(parents=True, exist_ok=True)

    # DashLaunch launch.ini with comments & unknown section to verify lossless preservation!
    launch_ini = (
        "; Nexora Simulator DashLaunch 3.21 launch.ini\r\n"
        "[QuickLaunchButtons]\r\n"
        "Default = Hdd:\\Aurora\\Aurora.xex\r\n"
        "BUT_X = Hdd:\\Apps\\XeXMenu\\default.xex\r\n"
        "BUT_Y = \r\n"
        "\r\n"
        "[Plugins]\r\n"
        "plugin1 = Hdd:\\Plugins\\ftpdll.xex\r\n"
        "plugin2 = Hdd:\\Plugins\\xbdm.xex\r\n"
        "plugin3 = \r\n"
        "plugin4 = \r\n"
        "plugin5 = \r\n"
        "\r\n"
        "[Settings]\r\n"
        "nxemini = true\r\n"
        "pingpatch = true\r\n"
        "contpatch = true\r\n"
        "xblaexitdash = true\r\n"
        "liveblock = true ; Keep Xbox LIVE blocked\r\n"
        "livestrong = false\r\n"
        "fatalfreeze = false\r\n"
        "fatalreboot = true\r\n"
        "nohud = false\r\n"
        "noupdater = true\r\n"
        "exchandler = true\r\n"
        "custom_vendor_flag = keep_me_verbatim\r\n"
        "\r\n"
        "[CustomUserSection]\r\n"
        "note = Must never be deleted by Nexora\r\n"
    )
    (root / "Hdd1" / "launch.ini").write_text(launch_ini, encoding="utf-8")

    # Plugins
    (root / "Hdd1" / "Plugins" / "ftpdll.xex").write_bytes(build_synthetic_xex2("FFFE0001", pe_name="ftpdll.xex"))
    (root / "Hdd1" / "Plugins" / "xbdm.xex").write_bytes(build_synthetic_xex2("FFFE0002", pe_name="xbdm.xex"))
    (root / "Hdd1" / "Aurora" / "Aurora.xex").write_bytes(build_synthetic_xex2("FFFE07D0", pe_name="Aurora.xex"))
    (root / "Flash" / "xboxupd.bin").write_bytes(b"PROTECTED_FLASH_SIM" * 64)

    # Aurora content.db
    db_path = root / "Hdd1" / "Aurora" / "Data" / "Databases" / "content.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE ContentItems (Id INTEGER PRIMARY KEY, TitleId TEXT, MediaId TEXT, "
        "TitleName TEXT, Directory TEXT, Executable TEXT, Description TEXT, DateAdded INTEGER, LastPlayed INTEGER)"
    )

    now = int(time.time())
    for idx, g in enumerate(SAMPLE_GAMES):
        game_dir = root / g["drive"] / "Games" / g["folder"]
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / "default.xex").write_bytes(
            build_synthetic_xex2(g["title_id"], media_id=g["media_id"], pe_name="default.xex")
        )
        # Compact realistic asset payload for storage treemap & duplicate checks
        (game_dir / "data_pack.bin").write_bytes(b"\x42" * (g["size_mb"] * 64 * 1024))
        (game_dir / "readme.txt").write_text(f"Simulated entry for {g['folder']} ({g['title_id']})\n")

        # Real RXEA .asset file inside Aurora/Data/GameData/{TitleID}/
        gd = root / "Hdd1" / "Aurora" / "Data" / "GameData" / g["title_id"]
        gd.mkdir(parents=True, exist_ok=True)
        asset = AuroraAssetFile()
        asset.set_image("icon", _make_art((64, 64), g["colors"][0], g["colors"][1], g["folder"][:3]))
        asset.set_image("banner", _make_art((320, 72), g["colors"][0], g["colors"][1], g["folder"]))
        asset.set_image("boxart", _make_art((210, 300), g["colors"][0], g["colors"][1], g["folder"]))
        asset.set_image("background", _make_art((480, 270), g["colors"][0], g["colors"][1], g["folder"]))
        (gd / f"GC{g['title_id']}.asset").write_bytes(asset.to_bytes())

        conn.execute(
            "INSERT INTO ContentItems VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                idx + 1,
                g["title_id"],
                g["media_id"],
                g["folder"],
                f"\\Games\\{g['folder']}",
                "default.xex",
                f"Simulated {g['genre']} title in Nexora Simulation Mode.",
                now - (idx + 1) * 86400 * 5,
                now - (idx + 1) * 86400 * 12,
            ),
        )

    # One intentional duplicate file inside Usb0/Games for duplicate detector testing
    dup_bytes = (root / "Hdd1" / "Games" / "Halo Reach" / "readme.txt").read_bytes()
    (root / "Hdd1" / "Games" / "Halo Reach" / "copy_readme.txt").write_bytes(dup_bytes)

    conn.commit()
    conn.close()

    # Sample Aurora Skins (ZIP/folders with rich textures for color extraction!)
    for skin_name, c1, c2 in (
        ("NeonEmerald", (14, 116, 98), (76, 238, 178)),
        ("CrimsonPulse", (146, 24, 52), (255, 118, 96)),
        ("AuroraCobalt", (22, 58, 152), (102, 198, 255)),
    ):
        sdir = root / "Hdd1" / "Aurora" / "Skins" / skin_name
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "skin.xml").write_text(
            f'<skin name="{skin_name}" version="1.2.0" author="Nexora Simulator" />\n',
            encoding="utf-8",
        )
        bg = _make_art((320, 180), c1, c2, skin_name)
        bg.save(sdir / "background.png", format="PNG")
        (sdir / "preview.png").write_bytes(
            (lambda b: (bg.save(b, format="PNG"), b.getvalue())[1])(io.BytesIO())
        )

    marker.write_text(str(time.time()), encoding="utf-8")


class _MiniFtpSession(threading.Thread):
    def __init__(self, conn: socket.socket, root: Path, label: str, state: dict[str, Any]) -> None:
        super().__init__(daemon=True)
        self.conn = conn
        self.root = root.resolve()
        self.label = label
        self.state = state
        self.cwd = "/"
        self.pasv_sock: socket.socket | None = None
        self.active_addr: tuple[str, int] | None = None
        self.rename_from: Path | None = None
        self.rest_offset = 0

    def _send(self, msg: str) -> None:
        try:
            self.conn.sendall((msg + "\r\n").encode("utf-8"))
        except OSError:
            pass

    def _resolve(self, raw_path: str) -> Path:
        raw = raw_path.replace("\\", "/").strip()
        if raw.startswith("/"):
            rel = raw.lstrip("/")
        else:
            rel = f"{self.cwd.lstrip('/')}/{raw}" if self.cwd != "/" else raw
        parts = [p for p in rel.split("/") if p and p != "."]
        norm: list[str] = []
        for p in parts:
            if p == "..":
                if norm:
                    norm.pop()
            else:
                norm.append(p.rstrip(":"))
        target = (self.root / "/".join(norm)).resolve()
        if not str(target).startswith(str(self.root)):
            return self.root
        return target

    def _open_data_conn(self) -> socket.socket:
        if self.pasv_sock is not None:
            self.pasv_sock.settimeout(10.0)
            ds, _ = self.pasv_sock.accept()
            self.pasv_sock.close()
            self.pasv_sock = None
            return ds
        if self.active_addr is not None:
            ds = socket.create_connection(self.active_addr, timeout=10.0)
            self.active_addr = None
            return ds
        raise RuntimeError("No data connection established (PASV/PORT required)")

    def _format_list(self, target: Path) -> bytes:
        lines: list[str] = []
        if target.is_dir():
            for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                if child.name.startswith(".nexora_sim"):
                    continue
                st = child.stat()
                dt = time.strftime("%b %d %H:%M", time.localtime(st.st_mtime))
                if child.is_dir():
                    lines.append(f"drwxr-xr-x 1 xbox xbox 0 {dt} {child.name}")
                else:
                    lines.append(f"-rw-r--r-- 1 xbox xbox {st.st_size} {dt} {child.name}")
        return ("\r\n".join(lines) + "\r\n").encode("utf-8") if lines else b""

    def run(self) -> None:
        self._send(f"220 Nexora Simulated {self.label} Ready (SIMULATION MODE)")
        f = self.conn.makefile("r", encoding="utf-8", errors="replace", newline="\r\n")
        try:
            for raw in f:
                line = raw.strip("\r\n")
                if not line:
                    continue
                parts = line.split(" ", 1)
                cmd = parts[0].upper()
                arg = parts[1] if len(parts) > 1 else ""
                if cmd == "USER":
                    self._send("331 Password required")
                elif cmd == "PASS":
                    self._send("230 User logged in (simulation)")
                elif cmd == "SYST":
                    self._send("215 UNIX Type: L8")
                elif cmd == "FEAT":
                    self._send("211-Features:\r\n SIZE\r\n REST STREAM\r\n PASV\r\n UTF8\r\n211 End")
                elif cmd == "TYPE":
                    self._send(f"200 Type set to {arg or 'I'}")
                elif cmd == "NOOP":
                    self._send("200 OK")
                elif cmd == "PWD":
                    self._send(f'257 "{self.cwd}" is current directory')
                elif cmd == "CWD":
                    target = self._resolve(arg or "/")
                    if target.exists() and target.is_dir():
                        rel = target.relative_to(self.root).as_posix()
                        self.cwd = "/" if rel == "." else f"/{rel}"
                        self._send(f'250 CWD successful "{self.cwd}"')
                    else:
                        self._send("550 Directory not found")
                elif cmd == "PASV":
                    if self.pasv_sock:
                        self.pasv_sock.close()
                    ps = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    ps.bind(("127.0.0.1", 0))
                    ps.listen(1)
                    port = ps.getsockname()[1]
                    self.pasv_sock = ps
                    p1, p2 = port // 256, port % 256
                    self._send(f"227 Entering Passive Mode (127,0,0,1,{p1},{p2}).")
                elif cmd == "PORT":
                    nums = [int(x) for x in arg.split(",")]
                    ip = ".".join(str(x) for x in nums[:4])
                    port = nums[4] * 256 + nums[5]
                    self.active_addr = (ip, port)
                    self._send("200 PORT command successful")
                elif cmd == "REST":
                    try:
                        self.rest_offset = max(0, int(arg))
                        self._send(f"350 Restarting at {self.rest_offset}")
                    except ValueError:
                        self._send("501 Invalid REST offset")
                elif cmd == "SIZE":
                    target = self._resolve(arg)
                    if target.is_file():
                        self._send(f"213 {target.stat().st_size}")
                    else:
                        self._send("550 File not found")
                elif cmd in ("LIST", "NLST"):
                    target = self._resolve(arg) if arg and not arg.startswith("-") else self._resolve(self.cwd)
                    if not target.exists():
                        self._send("550 Not found")
                        continue
                    self._send("150 Opening data connection for directory listing")
                    try:
                        ds = self._open_data_conn()
                        with ds:
                            ds.sendall(self._format_list(target))
                        self._send("226 Transfer complete")
                    except Exception as e:
                        self._send(f"425 Data connection failed: {e}")
                elif cmd == "RETR":
                    target = self._resolve(arg)
                    if not target.is_file():
                        self._send("550 File not found")
                        self.rest_offset = 0
                        continue
                    self._send("150 Opening binary data connection")
                    off = self.rest_offset
                    self.rest_offset = 0
                    try:
                        ds = self._open_data_conn()
                        with ds, target.open("rb") as rf:
                            if off:
                                rf.seek(off)
                            while True:
                                chunk = rf.read(65536)
                                if not chunk:
                                    break
                                ds.sendall(chunk)
                        self._send("226 Transfer complete")
                    except Exception as e:
                        self._send(f"426 Transfer aborted: {e}")
                elif cmd == "STOR":
                    target = self._resolve(arg)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    off = self.rest_offset
                    self.rest_offset = 0
                    self._send("150 Ok to send data")
                    try:
                        ds = self._open_data_conn()
                        mode = "r+b" if (off and target.exists()) else "wb"
                        with ds, target.open(mode) as wf:
                            if off and mode == "r+b":
                                wf.seek(off)
                            while True:
                                chunk = ds.recv(65536)
                                if not chunk:
                                    break
                                wf.write(chunk)
                        self._send("226 Transfer complete")
                    except Exception as e:
                        self._send(f"426 Transfer aborted: {e}")
                elif cmd == "MKD":
                    target = self._resolve(arg)
                    target.mkdir(parents=True, exist_ok=True)
                    self._send(f'257 "{arg}" directory created')
                elif cmd == "DELE":
                    target = self._resolve(arg)
                    if target.is_file():
                        target.unlink()
                        self._send("250 File deleted")
                    else:
                        self._send("550 File not found")
                elif cmd == "RMD":
                    target = self._resolve(arg)
                    if target.is_dir():
                        shutil.rmtree(target)
                        self._send("250 Directory removed")
                    else:
                        self._send("550 Directory not found")
                elif cmd == "RNFR":
                    target = self._resolve(arg)
                    if target.exists():
                        self.rename_from = target
                        self._send("350 Ready for RNTO")
                    else:
                        self._send("550 Source not found")
                elif cmd == "RNTO":
                    target = self._resolve(arg)
                    if self.rename_from and self.rename_from.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        self.rename_from.rename(target)
                        self.rename_from = None
                        self._send("250 Rename successful")
                    else:
                        self._send("503 Bad RNFR/RNTO sequence")
                elif cmd == "QUO":
                    sub = arg.split(" ", 1)
                    if sub[0].lower() == "exec" and len(sub) > 1:
                        self.state["running_title"] = {
                            "path": sub[1],
                            "name": Path(sub[1].replace("\\", "/")).parent.name,
                            "is_dashboard": "aurora" in sub[1].lower(),
                        }
                        self._send(f"200 [SIM] Executing {sub[1]}")
                    elif sub[0].lower() == "shdn":
                        self._send("200 [SIM] Console shutdown command accepted")
                    else:
                        self._send(f"500 Unknown quo command: {arg}")
                elif cmd == "SITE":
                    self._send(f"200 [SIM] SITE {arg} accepted")
                elif cmd == "QUIT":
                    self._send("221 Goodbye")
                    break
                else:
                    self._send(f"502 Command {cmd} not implemented in simulator")
        except OSError:
            pass
        finally:
            if self.pasv_sock:
                self.pasv_sock.close()
            try:
                self.conn.close()
            except OSError:
                pass


class Xbox360Simulator:
    """Self-contained simulated Xbox 360 running FTPDLL, Aurora FTP, and NOVA REST API."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root or config.SIMULATOR_DIR)
        self.ftpdll_port = 17564
        self.aurora_ftp_port = 10021
        self.nova_port = 19999
        self._running = False
        self._servers: list[socket.socket] = []
        self._http: ThreadingHTTPServer | None = None
        self._threads: list[threading.Thread] = []
        self.state: dict[str, Any] = {
            "running_title": {"name": "Aurora Dashboard", "title_id": "FFFE07D0", "is_dashboard": True},
            "tokens": set(),
            "thread_suspended": False,
        }

    @property
    def running(self) -> bool:
        return self._running

    def _serve_ftp(self, sock: socket.socket, label: str) -> None:
        while self._running:
            try:
                sock.settimeout(0.5)
                conn, _ = sock.accept()
                _MiniFtpSession(conn, self.root, label, self.state).start()
            except socket.timeout:
                continue
            except OSError:
                break

    def start(self) -> dict[str, int]:
        if self._running:
            return {
                "ftpdll_port": self.ftpdll_port,
                "aurora_ftp_port": self.aurora_ftp_port,
                "nova_port": self.nova_port,
            }
        seed_simulator_fs(self.root)
        self._running = True

        # Bind dynamic localhost ports to avoid colliding with system services
        for attr, label in (("ftpdll_port", "FTPDLL"), ("aurora_ftp_port", "AuroraFTP")):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", 0))
            s.listen(16)
            setattr(self, attr, s.getsockname()[1])
            self._servers.append(s)
            t = threading.Thread(target=self._serve_ftp, args=(s, label), daemon=True)
            t.start()
            self._threads.append(t)

        sim = self

        class NovaHandler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

            def _json(self, code: int, body: Any) -> None:
                data = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _auth_ok(self) -> bool:
                auth = self.headers.get("Authorization", "")
                if auth.startswith("Bearer "):
                    tok = auth[7:].strip()
                    return tok in sim.state["tokens"]
                return False

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8", errors="replace")
                form = {k: v[0] for k, v in parse_qs(raw).items()}
                if self.path == "/authenticate":
                    tok = secrets.token_hex(16)
                    sim.state["tokens"].add(tok)
                    self._json(200, {"token": tok})
                    return
                if not self._auth_ok():
                    self._json(401, {"error": "unauthorized"})
                    return
                if self.path == "/title/launch":
                    sim.state["running_title"] = {
                        "name": Path(form.get("path", "").replace("\\", "/")).name or form.get("exec", "Title"),
                        "path": form.get("path", ""),
                        "exec": form.get("exec", "default.xex"),
                        "title_type": int(form.get("type", "0") or 0),
                        "is_dashboard": False,
                    }
                    self._json(200, {"launched": True, "title": sim.state["running_title"]})
                    return
                if self.path == "/thread/state":
                    sim.state["thread_suspended"] = form.get("suspend") == "1"
                    self._json(200, {"suspended": sim.state["thread_suspended"]})
                    return
                self._json(404, {"error": "not found"})

            def do_GET(self) -> None:
                if not self._auth_ok():
                    self._json(401, {"error": "unauthorized"})
                    return
                if self.path == "/system":
                    self._json(200, {
                        "console": "Xbox 360 Slim (Trinity) [SIMULATION]",
                        "kernel": "2.0.17559.0",
                        "motherboard": "Trinity",
                        "serial": "SIM-000000-360",
                        "simulation": True,
                        "drives": [
                            {"name": "Hdd1:", "total": 250 * 1024**3, "free": 148 * 1024**3},
                            {"name": "Usb0:", "total": 64 * 1024**3, "free": 41 * 1024**3},
                        ],
                    })
                elif self.path == "/temperature":
                    self._json(200, {"cpu": 52.5, "gpu": 54.0, "memory": 48.2, "case": 36.1})
                elif self.path == "/memory":
                    total = 512 * 1024 * 1024
                    used = 178 * 1024 * 1024
                    self._json(200, {"total": total, "used": used, "free": total - used})
                elif self.path == "/title":
                    self._json(200, sim.state["running_title"])
                elif self.path == "/smc":
                    self._json(200, {"tray": "closed", "av_pack": "HDMI", "orientation": "horizontal"})
                elif self.path == "/plugin":
                    self._json(200, {"name": "NOVA Simulator", "version": "0.7b-sim"})
                elif self.path == "/dashlaunch":
                    self._json(200, {"version": "3.21", "kernel": "2.0.17559.0"})
                elif self.path == "/profile":
                    self._json(200, [{"gamertag": "NexoraSim", "gamerscore": 12450, "signed_in": True}])
                elif self.path == "/systemlink/bandwidth":
                    self._json(200, {"tx_bps": 12400, "rx_bps": 34800})
                elif self.path == "/screencapture/meta/list":
                    self._json(200, [])
                else:
                    self._json(404, {"error": "not found"})

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), NovaHandler)
        self.nova_port = self._http.server_address[1]
        ht = threading.Thread(target=self._http.serve_forever, daemon=True)
        ht.start()
        self._threads.append(ht)
        return {
            "ftpdll_port": self.ftpdll_port,
            "aurora_ftp_port": self.aurora_ftp_port,
            "nova_port": self.nova_port,
        }

    def stop(self) -> None:
        self._running = False
        for s in self._servers:
            try:
                s.close()
            except OSError:
                pass
        self._servers.clear()
        if self._http:
            try:
                self._http.shutdown()
                self._http.server_close()
            except Exception:
                pass
            self._http = None


simulator = Xbox360Simulator()
