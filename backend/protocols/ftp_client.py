"""Xbox 360 FTP client supporting FTPDLL (port 7564) and Aurora FTP (port 21).

Key real-world Xbox 360 quirks handled:
- FTPDLL defaults to Active mode (PORT) on port 7564 and supports `quo exec` / `quo shdn`.
- Aurora FTP defaults to Passive mode (PASV) on port 21 and supports `SITE REBOOT|SHUTDOWN|RESTART`.
- Flash:\\ / SysExt writes are guarded because cOz explicitly warned against writing to Flash via FTPDLL.
- Handles UNIX, Windows/DOS, and FTPDLL drive-root LIST formats.
- Supports streaming transfers with progress callbacks, cooperative pause/cancel, and REST resume.
"""
from __future__ import annotations

import ftplib
import io
import os
import re
import socket
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# Xbox 360 FATX filesystem limits (brackets [] verified working on real Aurora FTP + xFTPDll)
FATX_MAX_NAME_LEN = 42
FATX_INVALID_CHARS = frozenset('\\/:*?"<>|,;=+')

PROTECTED_WRITE_PREFIXES = (
    "flash",
    "fflash",
    "sysext",
    "system",
    "fhddsysex",
    "fintmusys",
    "fintmusysex",
    "onboardmusys",
    "nand",
    "flash:",
)

# Real xFTPDll 0.1 uses 'f'-prefixed root folders while Aurora FTP / DashLaunch use Hdd1/OnBoardMU/etc.
CANONICAL_TO_XFTPDLL = {
    "hdd1": "fHdd",
    "hdd": "fHdd",
    "hddx": "fHddAux",
    "onboardmu": "fIntMu",
    "intmu": "fIntMu",
    "mu": "fIntMu",
    "flash": "fFlash",
    "sysext": "fHddSysEx",
    "usb0": "fUsb0",
    "usb1": "fUsb1",
    "usb2": "fUsb2",
    "usb": "fUsb0",
}
XFTPDLL_TO_CANONICAL = {
    "fhdd": "Hdd1",
    "fhddaux": "HddX",
    "fhddsysex": "SysExt",
    "fintmu": "OnBoardMU",
    "fintmusys": "OnBoardMUSys",
    "fintmusysex": "OnBoardMUSysEx",
    "fflash": "Flash",
    "fusb0": "Usb0",
    "fusb1": "Usb1",
    "fusb2": "Usb2",
}

_UNIX_LIST_RE = re.compile(
    r"^([d\-l])([rwxstST\-]{9})\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(\w{3}\s+\d{1,2}\s+(?:\d{2}:\d{2}|\d{4}))\s+(.+)$"
)
_DOS_LIST_RE = re.compile(
    r"^(\d{2}-\d{2}-\d{2,4}\s+\d{2}:\d{2}(?:AM|PM)?)\s+(<DIR>|\d+)\s+(.+)$",
    re.IGNORECASE,
)


@dataclass
class FtpConfig:
    host: str
    port: int = 7564
    username: str = "xbox"
    password: str = "xbox"
    passive: bool = False
    timeout: float = 12.0
    method: str = "ftpdll"  # ftpdll | aurora_ftp


@dataclass
class RemoteEntry:
    name: str
    path: str
    is_dir: bool
    size: int = 0
    modified: str = ""
    permissions: str = ""
    raw: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "is_dir": self.is_dir,
            "size": self.size,
            "modified": self.modified,
            "permissions": self.permissions,
        }


def is_protected_flash_path(remote_path: str) -> bool:
    """Return True if path targets Xbox 360 internal Flash / SysExt partitions."""
    cleaned = remote_path.replace("\\", "/").lstrip("/").lower()
    if not cleaned:
        return False
    first = cleaned.split("/", 1)[0].rstrip(":")
    return first in PROTECTED_WRITE_PREFIXES


def to_ftp_path(xbox_path: str) -> str:
    """Convert Xbox path (e.g. 'Hdd1:\\Games\\Halo') into FTP slash path ('/Hdd1/Games/Halo')."""
    p = (xbox_path or "/").replace("\\", "/").strip()
    if not p or p == "/":
        return "/"
    # Strip trailing colon from drive prefix: Hdd1:/Games -> /Hdd1/Games
    parts = [seg for seg in p.split("/") if seg]
    if parts:
        parts[0] = parts[0].rstrip(":")
    return "/" + "/".join(parts)


def to_xbox_path(ftp_path: str) -> str:
    """Convert FTP slash path ('/Hdd1/Games/Halo') into Xbox style ('Hdd1:\\Games\\Halo')."""
    p = (ftp_path or "/").replace("\\", "/").strip()
    parts = [seg for seg in p.split("/") if seg]
    if not parts:
        return "/"
    drive = parts[0].rstrip(":")
    if len(parts) == 1:
        return f"{drive}:\\"
    return f"{drive}:\\" + "\\".join(parts[1:])


def join_remote(base: str, name: str) -> str:
    b = to_ftp_path(base).rstrip("/")
    n = name.strip("/\\")
    return to_xbox_path(f"{b}/{n}")


def diagnose_fatx_issues(rel_path: str, max_len: int = FATX_MAX_NAME_LEN) -> list[str]:
    """Return human-readable Xbox 360 FATX compatibility issues for a relative path."""
    issues: list[str] = []
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    for seg in parts:
        if len(seg) > max_len:
            issues.append(f"'{seg}' is {len(seg)} chars (FATX max {max_len})")
        if any(ord(ch) < 32 or ord(ch) > 126 for ch in seg):
            issues.append(f"'{seg}' contains non-ASCII or control characters")
        bad = sorted({ch for ch in seg if ch in FATX_INVALID_CHARS})
        if bad:
            issues.append(f"'{seg}' contains disallowed FATX character(s): {''.join(bad)}")
        if seg.endswith((" ", ".")):
            issues.append(f"'{seg}' ends with a space or dot")
    return issues


def sanitize_fatx_segment(name: str, max_len: int = FATX_MAX_NAME_LEN, *, suffix: str = "") -> str:
    """Sanitize a single file/folder name to be valid on Xbox 360 FATX (<=42 ASCII chars)."""
    ascii_name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    cleaned_chars = []
    for ch in ascii_name:
        if ord(ch) < 32 or ord(ch) > 126:
            continue
        cleaned_chars.append("_" if ch in FATX_INVALID_CHARS else ch)
    cleaned = "".join(cleaned_chars).strip().rstrip(" .")
    if not cleaned:
        cleaned = "item"

    # Split extension when it looks like a real file extension (preserve .xex, .url, .assets, etc.)
    dot_idx = cleaned.rfind(".")
    if 0 < dot_idx < len(cleaned) - 1 and (len(cleaned) - dot_idx - 1) <= 12:
        stem = cleaned[:dot_idx].rstrip(" .")
        ext = cleaned[dot_idx:]
    else:
        stem = cleaned
        ext = ""

    if not stem:
        stem = "item"
        ext = ext if len(ext) < max_len else ""

    reserve = len(ext) + len(suffix)
    max_stem = max(1, max_len - reserve)
    if len(stem) > max_stem:
        stem = stem[:max_stem].rstrip(" .") or "i"
    result = f"{stem}{suffix}{ext}"
    if len(result) > max_len:
        result = result[:max_len].rstrip(" .") or "item"
    return result


def plan_fatx_relative_paths(rel_paths: list[str], max_len: int = FATX_MAX_NAME_LEN) -> list[tuple[str, str, bool]]:
    """Deterministically map relative POSIX paths to collision-free, FATX-safe relative paths.

    Returns list of (orig_rel, safe_rel, was_changed).
    """
    dir_seg_map: dict[tuple[str, ...], str] = {}
    used_names: dict[tuple[str, ...], set[str]] = {}
    planned: list[tuple[str, str, bool]] = []

    for orig_rel in sorted(rel_paths):
        parts = [p for p in orig_rel.replace("\\", "/").split("/") if p]
        if not parts:
            continue
        safe_parts: list[str] = []
        orig_prefix: tuple[str, ...] = ()
        safe_prefix: tuple[str, ...] = ()
        for i, seg in enumerate(parts):
            is_last = i == len(parts) - 1
            next_orig = orig_prefix + (seg,)
            if not is_last and next_orig in dir_seg_map:
                mapped = dir_seg_map[next_orig]
            else:
                siblings = used_names.setdefault(safe_prefix, set())
                candidate = sanitize_fatx_segment(seg, max_len=max_len)
                if candidate.lower() in siblings:
                    counter = 1
                    while True:
                        candidate = sanitize_fatx_segment(seg, max_len=max_len, suffix=f"_{counter}")
                        if candidate.lower() not in siblings:
                            break
                        counter += 1
                siblings.add(candidate.lower())
                mapped = candidate
                if not is_last:
                    dir_seg_map[next_orig] = mapped
            safe_parts.append(mapped)
            orig_prefix = next_orig
            safe_prefix = safe_prefix + (mapped,)
        safe_rel = "/".join(safe_parts)
        planned.append((orig_rel, safe_rel, safe_rel != "/".join(parts)))
    return planned


def parse_list_line(line: str, parent_ftp_path: str) -> RemoteEntry | None:
    line = line.strip("\r\n")
    if not line or line.lower().startswith("total "):
        return None
    m = _UNIX_LIST_RE.match(line)
    if m:
        kind, perms, size_str, mod, name = m.groups()
        if name in (".", ".."):
            return None
        is_dir = kind == "d"
        child_ftp = f"{parent_ftp_path.rstrip('/')}/{name}"
        return RemoteEntry(
            name=name,
            path=to_xbox_path(child_ftp),
            is_dir=is_dir,
            size=0 if is_dir else int(size_str),
            modified=mod,
            permissions=kind + perms,
            raw=line,
        )
    d = _DOS_LIST_RE.match(line)
    if d:
        mod, size_or_dir, name = d.groups()
        if name in (".", ".."):
            return None
        is_dir = size_or_dir.upper() == "<DIR>"
        child_ftp = f"{parent_ftp_path.rstrip('/')}/{name}"
        return RemoteEntry(
            name=name,
            path=to_xbox_path(child_ftp),
            is_dir=is_dir,
            size=0 if is_dir else int(size_or_dir),
            modified=mod,
            raw=line,
        )
    # Fallback simple name (some minimal Xbox FTP responses)
    name = line.strip().rstrip("/\\")
    if name in (".", "..") or not name:
        return None
    child_ftp = f"{parent_ftp_path.rstrip('/')}/{name}"
    return RemoteEntry(
        name=name,
        path=to_xbox_path(child_ftp),
        is_dir=line.endswith("/") or line.endswith("\\") or parent_ftp_path == "/",
        raw=line,
    )


class XboxFtpClient:
    """Managed single-connection FTP client for Xbox 360 FTPDLL / Aurora FTP."""

    def __init__(self, cfg: FtpConfig) -> None:
        self.cfg = cfg
        self._ftp: ftplib.FTP | None = None
        self.server_banner: str = ""
        self.is_xftpdll: bool = False
        self.supports_rest: bool = True
        self.supports_size: bool = True

    def _map_path_for_server(self, remote_path: str) -> str:
        """Translate canonical Hdd1:\\... paths into xFTPDll /fHdd/... paths when connected to xFTPDll."""
        ftp_path = to_ftp_path(remote_path)
        if not self.is_xftpdll or ftp_path == "/":
            return ftp_path
        parts = [p for p in ftp_path.split("/") if p]
        if not parts:
            return "/"
        low = parts[0].lower()
        if low in CANONICAL_TO_XFTPDLL:
            parts[0] = CANONICAL_TO_XFTPDLL[low]
        return "/" + "/".join(parts)

    def _map_entry_from_server(self, entry: RemoteEntry) -> RemoteEntry:
        """Normalize xFTPDll fHdd paths back to canonical Hdd1:\\... paths for Nexora."""
        if not self.is_xftpdll:
            return entry
        ftp_path = to_ftp_path(entry.path)
        parts = [p for p in ftp_path.split("/") if p]
        if not parts:
            return entry
        low = parts[0].lower()
        if low in XFTPDLL_TO_CANONICAL:
            canon = XFTPDLL_TO_CANONICAL[low]
            if len(parts) == 1:
                entry.name = canon
                entry.path = f"{canon}:\\"
            else:
                parts[0] = canon
                entry.path = to_xbox_path("/" + "/".join(parts))
        return entry

    def __enter__(self) -> "XboxFtpClient":
        self.connect()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def connect(self) -> str:
        ftp = ftplib.FTP(timeout=self.cfg.timeout)
        banner = ftp.connect(self.cfg.host, self.cfg.port, timeout=self.cfg.timeout)
        ftp.login(self.cfg.username, self.cfg.password)
        ftp.set_pasv(self.cfg.passive)
        try:
            ftp.voidcmd("TYPE I")
        except ftplib.all_errors:
            pass
        self._ftp = ftp
        self.server_banner = banner or ""
        bl = self.server_banner.lower()
        self.is_xftpdll = "xftpdll" in bl or "slimftpd" in bl
        # Aurora's built-in "FtpDll Ready" returns 502 on REST
        if "ftpdll ready" in bl and not self.is_xftpdll:
            self.supports_rest = False
        return banner

    def close(self) -> None:
        if self._ftp is not None:
            try:
                self._ftp.quit()
            except Exception:
                try:
                    self._ftp.close()
                except Exception:
                    pass
            self._ftp = None

    @property
    def ftp(self) -> ftplib.FTP:
        if self._ftp is None:
            self.connect()
        assert self._ftp is not None
        return self._ftp

    def probe_capabilities(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        banner = self.connect()
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        caps: dict[str, Any] = {
            "method": self.cfg.method,
            "host": self.cfg.host,
            "port": self.cfg.port,
            "passive": self.cfg.passive,
            "banner": banner,
            "latency_ms": latency_ms,
            "syst": "",
            "pwd": "",
            "features": [],
            "supports_mlsd": False,
            "supports_rest": False,
            "supports_size": False,
            "supports_mdtm": False,
            "supports_quo": False,
            "supports_site_power": False,
            "drives": [],
        }
        try:
            caps["syst"] = self.ftp.sendcmd("SYST")
        except ftplib.all_errors:
            pass
        try:
            caps["pwd"] = self.ftp.pwd()
        except ftplib.all_errors:
            pass
        try:
            feat = self.ftp.sendcmd("FEAT")
            lines = [ln.strip() for ln in feat.splitlines()[1:-1] if ln.strip()]
            caps["features"] = lines
            upper = " ".join(lines).upper()
            caps["supports_mlsd"] = "MLSD" in upper or "MLST" in upper
            caps["supports_rest"] = "REST" in upper
            caps["supports_size"] = "SIZE" in upper
            caps["supports_mdtm"] = "MDTM" in upper
            caps["supports_xcrc"] = "XCRC" in upper
            caps["supports_quo"] = "EXEC" in upper or "QUO" in upper or self.is_xftpdll
            caps["supports_site_power"] = self.cfg.method == "aurora_ftp" or "SITE" in upper
            self.supports_rest = caps["supports_rest"]
            self.supports_size = caps["supports_size"]
        except ftplib.all_errors:
            caps["supports_quo"] = self.is_xftpdll
            caps["supports_site_power"] = self.cfg.method == "aurora_ftp"

        # Verify SIZE empirically even when FEAT omits it (Aurora FTP supports SIZE without advertising it!)
        if not caps["supports_size"]:
            try:
                self.ftp.voidcmd("TYPE I")
                res = self.ftp.size("/Hdd1/launch.ini")
                if res is not None:
                    caps["supports_size"] = True
                    self.supports_size = True
            except ftplib.all_errors:
                pass
        caps["is_xftpdll"] = self.is_xftpdll

        try:
            entries = self.list_dir("/")
            caps["drives"] = [e.name for e in entries if e.is_dir]
            caps["raw_root_drives"] = [
                XFTPDLL_TO_CANONICAL.get(e.name.lower(), e.name) if self.is_xftpdll else e.name
                for e in entries if e.is_dir
            ]
        except ftplib.all_errors:
            pass
        return caps

    def list_dir(self, remote_path: str) -> list[RemoteEntry]:
        ftp_path = self._map_path_for_server(remote_path)
        lines: list[str] = []
        orig_pwd = "/"
        try:
            orig_pwd = self.ftp.pwd()
        except ftplib.all_errors:
            pass
        try:
            if ftp_path == "/":
                self.ftp.cwd("/")
                self.ftp.retrlines("LIST", lines.append)
            else:
                try:
                    self.ftp.cwd(ftp_path)
                except ftplib.error_perm as err:
                    # Do NOT fall back to bare LIST arg on real Aurora FTP ("FtpDll Ready"):
                    # it ignores nonexistent args and returns the root drive list as fake children!
                    raise FileNotFoundError(f"Remote directory not found or inaccessible: {remote_path} ({err})") from err
                self.ftp.retrlines("LIST", lines.append)
        finally:
            try:
                self.ftp.cwd(orig_pwd)
            except ftplib.all_errors:
                pass

        entries: list[RemoteEntry] = []
        for ln in lines:
            item = parse_list_line(ln, ftp_path)
            if item is not None:
                entries.append(self._map_entry_from_server(item))
        entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
        return entries

    def get_size(self, remote_path: str) -> int | None:
        ftp_path = self._map_path_for_server(remote_path)
        try:
            self.ftp.voidcmd("TYPE I")
            sz = self.ftp.size(ftp_path)
            # Aurora FTP formats SIZE as signed 32-bit int32, so 2-4 GiB FATX files wrap negative.
            if sz is not None and sz < 0:
                sz += 1 << 32
            return sz
        except ftplib.all_errors:
            return None

    def mkdir(self, remote_path: str, *, allow_flash: bool = False) -> None:
        if is_protected_flash_path(remote_path) and not allow_flash:
            raise PermissionError("Refusing to create folder on protected Flash/SysExt/System partition.")
        ftp_path = self._map_path_for_server(remote_path)
        self.ftp.mkd(ftp_path)

    def makedirs(self, remote_path: str, *, allow_flash: bool = False) -> None:
        if is_protected_flash_path(remote_path) and not allow_flash:
            raise PermissionError("Refusing to create folders on protected Flash/SysExt/System partition.")
        parts = [p for p in self._map_path_for_server(remote_path).split("/") if p]
        current = ""
        for p in parts:
            current = f"{current}/{p}"
            try:
                self.ftp.mkd(current)
            except ftplib.error_perm:
                pass

    def rename(self, old_path: str, new_path: str, *, allow_flash: bool = False) -> None:
        if (is_protected_flash_path(old_path) or is_protected_flash_path(new_path)) and not allow_flash:
            raise PermissionError("Refusing to rename on protected Flash/SysExt/System partition.")
        self.ftp.rename(self._map_path_for_server(old_path), self._map_path_for_server(new_path))

    def delete_file(self, remote_path: str, *, allow_flash: bool = False) -> None:
        if is_protected_flash_path(remote_path) and not allow_flash:
            raise PermissionError("Refusing to delete from protected Flash/SysExt/System partition.")
        self.ftp.delete(self._map_path_for_server(remote_path))

    def delete_tree(self, remote_path: str, *, allow_flash: bool = False) -> int:
        if is_protected_flash_path(remote_path) and not allow_flash:
            raise PermissionError("Refusing to delete from protected Flash/SysExt/System partition.")
        ftp_path = self._map_path_for_server(remote_path)
        deleted = 0
        try:
            entries = self.list_dir(remote_path)
        except ftplib.error_perm:
            self.ftp.delete(ftp_path)
            return 1
        for entry in entries:
            if entry.is_dir:
                deleted += self.delete_tree(entry.path, allow_flash=allow_flash)
            else:
                self.ftp.delete(self._map_path_for_server(entry.path))
                deleted += 1
        self.ftp.rmd(ftp_path)
        return deleted + 1

    def read_bytes(self, remote_path: str, max_bytes: int | None = None) -> bytes:
        ftp_path = self._map_path_for_server(remote_path)
        buf = io.BytesIO()
        self.ftp.voidcmd("TYPE I")
        with self.ftp.transfercmd(f"RETR {ftp_path}") as conn:
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf.write(chunk)
                if max_bytes is not None and buf.tell() >= max_bytes:
                    break
        try:
            self.ftp.voidresp()
        except ftplib.all_errors:
            pass
        data = buf.getvalue()
        return data[:max_bytes] if max_bytes is not None else data

    def write_bytes(self, remote_path: str, data: bytes, *, allow_flash: bool = False) -> None:
        if is_protected_flash_path(remote_path) and not allow_flash:
            raise PermissionError("Refusing to write to protected Flash/SysExt/System partition.")
        ftp_path = self._map_path_for_server(remote_path)
        parent = "/".join(ftp_path.split("/")[:-1])
        if parent and parent != "/":
            self.makedirs(parent, allow_flash=allow_flash)
        self.ftp.voidcmd("TYPE I")
        self.ftp.storbinary(f"STOR {ftp_path}", io.BytesIO(data), blocksize=65536)

    def upload_file(
        self,
        local_path: Path | str,
        remote_path: str,
        *,
        resume_offset: int = 0,
        chunk_size: int = 65536,
        progress_cb: Callable[[int, float], None] | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        allow_flash: bool = False,
    ) -> int:
        if is_protected_flash_path(remote_path) and not allow_flash:
            raise PermissionError("Refusing to upload to protected Flash/SysExt/System partition.")
        lp = Path(local_path)
        ftp_path = self._map_path_for_server(remote_path)
        parent = "/".join(ftp_path.split("/")[:-1])
        if parent and parent != "/":
            self.makedirs(parent, allow_flash=allow_flash)
        self.ftp.voidcmd("TYPE I")
        effective_offset = resume_offset if (resume_offset > 0 and self.supports_rest) else 0
        rest = effective_offset if effective_offset > 0 else None
        sent = effective_offset
        t_start = time.perf_counter()
        last_report = 0.0
        with lp.open("rb") as f:
            if effective_offset > 0:
                f.seek(effective_offset)
            with self.ftp.transfercmd(f"STOR {ftp_path}", rest=rest) as conn:
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("Transfer cancelled")
                    if pause_event and pause_event.is_set():
                        raise InterruptedError("Transfer paused")
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    conn.sendall(chunk)
                    sent += len(chunk)
                    now = time.perf_counter()
                    if progress_cb and (now - last_report >= 0.12):
                        elapsed = max(0.001, now - t_start)
                        progress_cb(sent, (sent - effective_offset) / elapsed)
                        last_report = now
        self.ftp.voidresp()
        if progress_cb:
            elapsed = max(0.001, time.perf_counter() - t_start)
            progress_cb(sent, (sent - effective_offset) / elapsed)
        return sent

    def download_file(
        self,
        remote_path: str,
        local_path: Path | str,
        *,
        resume_offset: int = 0,
        chunk_size: int = 65536,
        progress_cb: Callable[[int, float], None] | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
    ) -> int:
        lp = Path(local_path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        ftp_path = self._map_path_for_server(remote_path)
        self.ftp.voidcmd("TYPE I")
        effective_offset = resume_offset if (resume_offset > 0 and self.supports_rest) else 0
        rest = effective_offset if effective_offset > 0 else None
        mode = "ab" if effective_offset > 0 else "wb"
        received = effective_offset
        t_start = time.perf_counter()
        last_report = 0.0
        with lp.open(mode) as f:
            with self.ftp.transfercmd(f"RETR {ftp_path}", rest=rest) as conn:
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("Transfer cancelled")
                    if pause_event and pause_event.is_set():
                        raise InterruptedError("Transfer paused")
                    chunk = conn.recv(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    received += len(chunk)
                    now = time.perf_counter()
                    if progress_cb and (now - last_report >= 0.12):
                        elapsed = max(0.001, now - t_start)
                        progress_cb(received, (received - effective_offset) / elapsed)
                        last_report = now
        self.ftp.voidresp()
        if progress_cb:
            elapsed = max(0.001, time.perf_counter() - t_start)
            progress_cb(received, (received - effective_offset) / elapsed)
        return received

    def send_raw(self, command: str) -> str:
        return self.ftp.sendcmd(command)

    def quo_exec(self, xbox_xex_path: str) -> str:
        """Execute an .xex via FTPDLL's `quo exec` command."""
        path = xbox_xex_path.replace("/", "\\").strip()
        return self.ftp.sendcmd(f"quo exec {path}")

    def quo_shutdown(self) -> str:
        """Power off the Xbox 360 via FTPDLL's `quo shdn` command."""
        return self.ftp.sendcmd("quo shdn")

    def site_command(self, command: str) -> str:
        """Run Aurora FTP SITE command (REBOOT | SHUTDOWN | RESTART)."""
        return self.ftp.sendcmd(f"SITE {command}")

    def exists(self, remote_path: str) -> bool:
        ftp_path = to_ftp_path(remote_path)
        if ftp_path == "/":
            return True
        parent = "/".join(ftp_path.split("/")[:-1]) or "/"
        name = ftp_path.split("/")[-1].lower()
        try:
            items = self.list_dir(parent)
            return any(e.name.lower() == name for e in items)
        except ftplib.all_errors:
            return False


def test_port_open(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
