"""Real Xbox 360 XEX2 binary header parser."""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

XEX2_MAGIC = b"XEX2"

# Standard Xbox 360 XEX2 optional header IDs
OPT_RESOURCE_INFO = 0x000002FF
OPT_FILE_FORMAT_INFO = 0x000003FF
OPT_BASE_REFERENCE = 0x00000405
OPT_DELTA_PATCH_DESCRIPTOR = 0x000005FF
OPT_KEY = 0x00010100
OPT_BOUNDING_PATH = 0x000080FF
OPT_DEVICE_ID = 0x00008105
OPT_ORIGINAL_BASE_ADDRESS = 0x00010001
OPT_ENTRY_POINT = 0x00010100
OPT_IMAGE_BASE_ADDRESS = 0x00010201
OPT_IMPORT_LIBRARIES = 0x000103FF
OPT_CHECKSUM_TIMESTAMP = 0x00018002
OPT_ENABLED_FOR_CALLCAP = 0x00018102
OPT_ENABLED_FOR_FASTCAP = 0x00018200
OPT_ORIGINAL_PE_NAME = 0x000183FF
OPT_STATIC_LIBRARIES = 0x000200FF
OPT_TLS_INFO = 0x00020104
OPT_DEFAULT_STACK_SIZE = 0x00020200
OPT_DEFAULT_FS_CACHE_SIZE = 0x00020301
OPT_DEFAULT_HEAP_SIZE = 0x00020401
OPT_PAGE_HEAP_SIZE_FLAGS = 0x00028002
OPT_SYSTEM_FLAGS = 0x00030000
OPT_EXECUTION_INFO = 0x00040006
OPT_TITLE_WORKSPACE_SIZE = 0x00040201
OPT_GAME_RATINGS = 0x00040310
OPT_LAN_KEY = 0x00040404
OPT_XBOX360_LOGO = 0x000405FF
OPT_MULTIDISC_MEDIA_IDS = 0x000406FF
OPT_ALTERNATE_TITLE_IDS = 0x000407FF
OPT_ADDITIONAL_TITLE_MEMORY = 0x00040801
OPT_EXPORTS_BY_NAME = 0x00E10402


def _format_version(raw: int) -> str:
    major = (raw >> 28) & 0xF
    minor = (raw >> 24) & 0xF
    build = (raw >> 8) & 0xFFFF
    qfe = raw & 0xFF
    return f"{major}.{minor}.{build}.{qfe}"


def parse_xex_bytes(data: bytes) -> dict[str, Any]:
    """Parse key metadata fields from an XEX2 header buffer."""
    result: dict[str, Any] = {
        "valid": False,
        "magic": "",
        "title_id": "",
        "media_id": "",
        "version": "",
        "base_version": "",
        "savegame_id": "",
        "disc_number": 1,
        "disc_count": 1,
        "module_flags": 0,
        "system_flags": 0,
        "original_pe_name": "",
        "optional_header_count": 0,
        "error": "",
    }
    if len(data) < 24:
        result["error"] = "File too small for XEX2 header"
        return result

    magic = data[0:4]
    result["magic"] = magic.decode("ascii", errors="replace")
    if magic != XEX2_MAGIC:
        result["error"] = f"Invalid XEX magic: {result['magic']!r} (expected 'XEX2')"
        return result

    module_flags, pe_offset, _reserved, sec_info_offset, opt_count = struct.unpack_from(">IIIII", data, 4)
    result["valid"] = True
    result["module_flags"] = module_flags
    result["pe_data_offset"] = pe_offset
    result["security_info_offset"] = sec_info_offset
    result["optional_header_count"] = opt_count

    if opt_count > 512:
        result["error"] = f"Implausible optional header count: {opt_count}"
        return result

    cursor = 24
    for _ in range(opt_count):
        if cursor + 8 > len(data):
            break
        key, value = struct.unpack_from(">II", data, cursor)
        cursor += 8
        low = key & 0xFF
        if key == OPT_EXECUTION_INFO and value + 24 <= len(data):
            media_id, ver, base_ver, title_id, platform_id, exec_table, disc_num, disc_count, savegame_id = (
                struct.unpack_from(">IIIIBBBBI", data, value)
            )
            result["media_id"] = f"{media_id:08X}"
            result["version"] = _format_version(ver)
            result["base_version"] = _format_version(base_ver)
            result["title_id"] = f"{title_id:08X}"
            result["platform"] = platform_id
            result["executable_type"] = exec_table
            result["disc_number"] = disc_num or 1
            result["disc_count"] = disc_count or 1
            result["savegame_id"] = f"{savegame_id:08X}"
        elif key == OPT_SYSTEM_FLAGS:
            result["system_flags"] = value
        elif key == OPT_ORIGINAL_PE_NAME and value + 4 <= len(data) and low == 0xFF:
            str_len = struct.unpack_from(">I", data, value)[0]
            if value + 4 + str_len <= len(data):
                raw_name = data[value + 4 : value + 4 + str_len]
                result["original_pe_name"] = raw_name.split(b"\x00", 1)[0].decode(
                    "ascii", errors="replace"
                )
    return result


def parse_xex_file(path: Path | str, max_bytes: int = 262144) -> dict[str, Any]:
    """Read header slice of an XEX2 file and parse metadata."""
    p = Path(path)
    with p.open("rb") as f:
        header = f.read(max_bytes)
    info = parse_xex_bytes(header)
    info["file_size"] = p.stat().st_size
    info["filename"] = p.name
    return info


def build_synthetic_xex2(
    title_id: str,
    *,
    media_id: str = "11223344",
    version_tuple: tuple[int, int, int, int] = (1, 0, 0, 0),
    pe_name: str = "default.xex",
    disc_number: int = 1,
    disc_count: int = 1,
) -> bytes:
    """Build a structurally valid minimal XEX2 header (used for simulator & unit tests)."""
    tid = int(title_id, 16)
    mid = int(media_id, 16)
    maj, mn, bld, qfe = version_tuple
    ver_int = ((maj & 0xF) << 28) | ((mn & 0xF) << 24) | ((bld & 0xFFFF) << 8) | (qfe & 0xFF)
    pe_bytes = pe_name.encode("ascii") + b"\x00"
    pe_len_field = struct.pack(">I", len(pe_bytes)) + pe_bytes
    exec_info_offset = 24 + 2 * 8
    pe_name_offset = exec_info_offset + 24
    pe_data_offset = pe_name_offset + len(pe_len_field)
    header = struct.pack(">4sIIIII", XEX2_MAGIC, 0x00000001, pe_data_offset, 0, pe_data_offset, 2)
    opt_exec = struct.pack(">II", OPT_EXECUTION_INFO, exec_info_offset)
    opt_pe = struct.pack(">II", OPT_ORIGINAL_PE_NAME, pe_name_offset)
    exec_info = struct.pack(
        ">IIIIBBBBI",
        mid,
        ver_int,
        ver_int,
        tid,
        0,
        0,
        disc_number,
        disc_count,
        tid,
    )
    return header + opt_exec + opt_pe + exec_info + pe_len_field + (b"\x00" * 64)
