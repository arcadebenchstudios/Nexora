"""Xbox 360 Aurora XZP (XUIZ v1) archive parser, validator, and extractor.

Format verified byte-for-byte against real Aurora 0.7b.2 Default.xzp (5,180,269 B, 418 entries):
- Header (22 bytes, big-endian): magic='XUIZ', version=u32 (1), file_size=u32,
  data_base=u32 (0), dir_table_size=u32, entry_count=u16
- Directory entries (entry_count items): size=u32, offset=u32, name_char_len=u8,
  name=UTF-16BE (name_char_len * 2 bytes)
- File payloads live at (22 + dir_table_size + offset) with length `size`.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

XUIZ_MAGIC = b"XUIZ"
HEADER_SIZE = 22


@dataclass
class XzpEntry:
    name: str
    offset: int
    size: int

    @property
    def norm_name(self) -> str:
        return self.name.replace("\\", "/").lstrip("/")


def _is_safe_rel_path(rel_name: str) -> bool:
    if not rel_name or rel_name.startswith(("/", "\\")):
        return False
    parts = Path(rel_name.replace("\\", "/")).parts
    return ".." not in parts and len(parts) > 0


class XzpArchive:
    """Read-only validator & extractor for Xbox 360 XUIZ (.xzp) skin archives."""

    def __init__(self, raw: bytes) -> None:
        if len(raw) < HEADER_SIZE:
            raise ValueError(f"XZP file too small: {len(raw)} bytes (minimum {HEADER_SIZE}).")
        magic, version, file_size, data_base, dir_size, entry_count = struct.unpack_from(">4sIIIIH", raw, 0)
        if magic != XUIZ_MAGIC:
            raise ValueError(f"Unsupported XZP magic {magic!r} (expected b'XUIZ').")
        if version != 1:
            raise ValueError(f"Unsupported XUIZ version {version} (expected 1).")
        if entry_count > 50000:
            raise ValueError(f"Implausible XUIZ entry count: {entry_count}.")
        table_end = HEADER_SIZE + dir_size
        if table_end > len(raw):
            raise ValueError("Truncated XUIZ directory table.")

        pos = HEADER_SIZE
        entries: list[XzpEntry] = []
        for idx in range(entry_count):
            if pos + 9 > table_end:
                raise ValueError(f"Corrupt XUIZ directory entry at index {idx}.")
            sz, off, nlen = struct.unpack_from(">IIB", raw, pos)
            pos += 9
            byte_len = nlen * 2
            if pos + byte_len > table_end:
                raise ValueError(f"Truncated filename in XUIZ entry {idx}.")
            name = raw[pos : pos + byte_len].decode("utf-16-be", errors="replace")
            pos += byte_len
            if not _is_safe_rel_path(name):
                raise ValueError(f"Unsafe path blocked inside XUIZ archive: {name!r}")
            abs_off = table_end + data_base + off
            if abs_off + sz > len(raw):
                raise ValueError(f"Truncated payload in XUIZ entry {name!r}.")
            entries.append(XzpEntry(name=name, offset=abs_off, size=sz))

        self._raw = raw
        self.version = version
        self.declared_file_size = file_size
        self.entries = entries

    @classmethod
    def from_file(cls, path: Path | str) -> "XzpArchive":
        return cls(Path(path).read_bytes())

    def read_entry(self, entry: XzpEntry) -> bytes:
        return self._raw[entry.offset : entry.offset + entry.size]

    def summary(self) -> dict[str, Any]:
        ext_counts: dict[str, int] = {}
        for e in self.entries:
            ext = Path(e.norm_name).suffix.lower() or "(none)"
            ext_counts[ext] = ext_counts.get(ext, 0) + 1
        return {
            "format": "XUIZ",
            "version": self.version,
            "entry_count": len(self.entries),
            "total_bytes": len(self._raw),
            "declared_file_size": self.declared_file_size,
            "size_matches": self.declared_file_size == len(self._raw),
            "extensions": ext_counts,
            "entries": [{"name": e.norm_name, "size": e.size} for e in self.entries],
        }

    def sample_images(self, max_images: int = 8) -> list[tuple[str, bytes]]:
        """Return representative preview/background/UI textures for previews & palette extraction."""
        imgs = [
            e for e in self.entries
            if e.size > 0 and Path(e.norm_name).suffix.lower() in (".png", ".jpg", ".jpeg", ".dds", ".webp")
        ]
        # Prefer explicit preview / background / large colorful textures
        def _rank(e: XzpEntry) -> tuple[int, int]:
            ln = e.norm_name.lower()
            prio = 0
            if "preview" in ln:
                prio = 3
            elif "background" in ln or "wallpaper" in ln or "bg" in ln:
                prio = 2
            elif e.size >= 4096:
                prio = 1
            return (prio, e.size)

        imgs.sort(key=_rank, reverse=True)
        return [(e.norm_name, self.read_entry(e)) for e in imgs[:max_images]]

    def extract_all(self, dest_dir: Path | str) -> list[str]:
        """Safely extract all entries into dest_dir without modifying the original .xzp."""
        root = Path(dest_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)
        extracted: list[str] = []
        for e in self.entries:
            if not _is_safe_rel_path(e.norm_name):
                raise ValueError(f"Unsafe XUIZ path: {e.norm_name}")
            out_path = (root / e.norm_name).resolve()
            out_path.relative_to(root)  # raises ValueError if escaping
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(self.read_entry(e))
            extracted.append(e.norm_name)
        return extracted
