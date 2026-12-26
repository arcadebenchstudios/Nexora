"""Lossless DashLaunch 3.21 launch.ini parser, validator, diff builder, and option catalog.

Guarantees preservation of comments, blank lines, ordering, key casing, unknown sections,
and unknown keys so Nexora never silently discards configuration entries it doesn't recognize.
"""
from __future__ import annotations

import difflib
import hashlib
import re
from typing import Any

VALID_DEVICE_PREFIXES = (
    "hdd:",
    "hdd1:",
    "hddx:",
    "usb:",
    "usb0:",
    "usb1:",
    "usb2:",
    "usbmucache0:",
    "mu:",
    "intmu:",
    "mmcu:",
    "flash:",
    "dvd:",
)

DASHLAUNCH_OPTION_CATALOG: dict[str, dict[str, Any]] = {
    # [Paths] (real DashLaunch 3.21 launch.ini section name!)
    "Default": {
        "section": "Paths",
        "type": "path",
        "label": "Default Dashboard",
        "description": "Executable launched automatically at console boot (e.g. Hdd:\\Aurora 0.7b.2 - Release Package\\Aurora.xex).",
        "default": "",
    },
    "BUT_A": {"section": "Paths", "type": "path", "label": "Hold A", "description": "Boot path when holding A.", "default": ""},
    "BUT_B": {"section": "Paths", "type": "path", "label": "Hold B", "description": "Boot path when holding B.", "default": ""},
    "BUT_X": {"section": "Paths", "type": "path", "label": "Hold X", "description": "Boot path when holding X.", "default": ""},
    "BUT_Y": {"section": "Paths", "type": "path", "label": "Hold Y", "description": "Boot path when holding Y.", "default": ""},
    "Start": {"section": "Paths", "type": "path", "label": "Hold Start", "description": "Boot path when holding Start.", "default": ""},
    "Back": {"section": "Paths", "type": "path", "label": "Hold Back", "description": "Boot path when holding Back.", "default": ""},
    "LBump": {"section": "Paths", "type": "path", "label": "Hold LB", "description": "Boot path when holding Left Bumper.", "default": ""},
    "RBump": {"section": "Paths", "type": "path", "label": "Hold RB", "description": "Boot path when holding Right Bumper.", "default": ""},
    "LThumb": {"section": "Paths", "type": "path", "label": "Left Thumbstick", "description": "Boot path when pressing Left Stick.", "default": ""},
    "RThumb": {"section": "Paths", "type": "path", "label": "Right Thumbstick", "description": "Boot path when pressing Right Stick.", "default": ""},
    "Guide": {"section": "Paths", "type": "path", "label": "Guide Button", "description": "Boot path for Guide button trigger.", "default": ""},
    "Power": {"section": "Paths", "type": "path", "label": "Power Button", "description": "Boot path for Power trigger.", "default": ""},
    "Configapp": {"section": "Paths", "type": "path", "label": "Config App", "description": "Path to DashLaunch installer/configurator XEX.", "default": ""},
    "Fakeanim": {"section": "Paths", "type": "path", "label": "Fake Boot Animation", "description": "Optional custom boot animation path.", "default": ""},
    "Dumpfile": {"section": "Paths", "type": "path", "label": "Crash Dump File", "description": "Optional path to write crash dumps.", "default": ""},
    # [Externals] (real DashLaunch 3.21)
    "ftpserv": {"section": "Externals", "type": "bool", "group": "Externals", "label": "DashLaunch FTP Server", "description": "Enables built-in DashLaunch installer FTP.", "default": False},
    "ftpport": {"section": "Externals", "type": "int", "group": "Externals", "label": "DashLaunch FTP Port", "description": "Port for DashLaunch built-in FTP.", "default": 21},
    "calaunch": {"section": "Externals", "type": "bool", "group": "Externals", "label": "Launch Config App", "description": "Start Configapp automatically.", "default": False},
    "fahrenheit": {"section": "Externals", "type": "bool", "group": "Externals", "label": "Display Temps in Fahrenheit", "description": "Use °F instead of °C in DashLaunch GUI.", "default": False},
    # [Settings] — Paths / Boot
    "nxemini": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "NXE Mini Blade", "description": "Allow returning to default dashboard via the guide mini blade.", "default": True},
    "pingpatch": {"section": "Settings", "type": "bool", "group": "Network", "label": "Ping Patch (System Link)", "description": "Removes the 30ms ping limit for System Link / LiNK.", "default": True},
    "contpatch": {"section": "Settings", "type": "bool", "group": "Patches", "label": "Content Patch", "description": "Patches content license checks for DLC and XBLA titles.", "default": True},
    "xblapatch": {"section": "Settings", "type": "bool", "group": "Patches", "label": "XBLA Patch", "description": "Patches Xbox Live Arcade license checks.", "default": False},
    "licpatch": {"section": "Settings", "type": "bool", "group": "Patches", "label": "License Patch", "description": "Patches generic content license checks.", "default": False},
    "autooff": {"section": "Settings", "type": "bool", "group": "Hardware", "label": "Auto Off", "description": "Power off console automatically after errors/triggers.", "default": False},
    "xhttp": {"section": "Settings", "type": "bool", "group": "Network", "label": "XHTTP Patch", "description": "Patches HTTP security checks for homebrew.", "default": False},
    "tempbcast": {"section": "Settings", "type": "bool", "group": "Hardware", "label": "Broadcast Temperatures", "description": "Broadcast console temperatures on LAN.", "default": False},
    "tempport": {"section": "Settings", "type": "int", "group": "Hardware", "label": "Temp Broadcast Port", "description": "UDP port for temperature broadcast (default 7030).", "default": 7030},
    "devprof": {"section": "Settings", "type": "bool", "group": "Advanced", "label": "Dev Profiles", "description": "Allow devkit-signed profiles.", "default": False},
    "autocont": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "Auto Continue", "description": "Automatically dismiss fatal/system prompts.", "default": False},
    "xblaexitdash": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "XBLA Exit to Dashboard", "description": "Exit XBLA titles back to your default dashboard.", "default": True},
    "dvdexitdash": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "DVD Exit to Dashboard", "description": "Exit disc titles back to your default dashboard.", "default": False},
    "nosysexit": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "Block System Exit", "description": "Prevents apps from exiting back to retail NXE.", "default": False},
    "nohud": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "Disable Guide/HUD", "description": "Suppresses Xbox Guide HUD popups and blades.", "default": False},
    "noupdater": {"section": "Settings", "type": "bool", "group": "Patches", "label": "Disable System Updater", "description": "Blocks $$ystemupdate folders from running.", "default": True},
    "fatalfreeze": {"section": "Settings", "type": "bool", "group": "System", "label": "Freeze on Fatal Error", "description": "Freeze instead of rebooting/exiting when a fatal crash occurs.", "default": False},
    "fatalreboot": {"section": "Settings", "type": "bool", "group": "System", "label": "Reboot on Fatal Error", "description": "Automatically reboot when a fatal crash occurs.", "default": True},
    "safereboot": {"section": "Settings", "type": "bool", "group": "System", "label": "Safe Reboot", "description": "Attempt a clean reboot sequence on fatal crashes.", "default": False},
    "regionspoof": {"section": "Settings", "type": "bool", "group": "Patches", "label": "Region Spoof", "description": "Spoof console region using the region hex setting.", "default": False},
    "region": {"section": "Settings", "type": "string", "group": "Patches", "label": "Spoofed Region (Hex)", "description": "Region mask when regionspoof=true (e.g. 0x7FFF).", "default": "0x7FFF"},
    "liveblock": {"section": "Settings", "type": "bool", "group": "Network", "label": "LiveBlock", "description": "Blocks DNS access to Xbox LIVE servers (recommended on RGH/JTAG).", "default": True},
    "livestrong": {"section": "Settings", "type": "bool", "group": "Network", "label": "LiveStrong", "description": "Extends liveblock to additional Xbox/Microsoft endpoints.", "default": False},
    "remotenxe": {"section": "Settings", "type": "bool", "group": "Network", "label": "Remote NXE", "description": "Allows remote NXE dashboard controls.", "default": False},
    "hddalive": {"section": "Settings", "type": "bool", "group": "Hardware", "label": "HDD Keep-Alive", "description": "Periodically touches drives so USB HDDs do not spin down.", "default": False},
    "hddtimer": {"section": "Settings", "type": "int", "group": "Hardware", "label": "HDD Keep-Alive Interval (s)", "description": "Seconds between keep-alive reads when hddalive=true.", "default": 210},
    "signnotice": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "Suppress Sign-In Notice", "description": "Dismisses Xbox LIVE sign-in warning prompts.", "default": False},
    "updserv": {"section": "Settings", "type": "bool", "group": "Network", "label": "Block Update Servers", "description": "Blocks console update server requests.", "default": True},
    "exchandler": {"section": "Settings", "type": "bool", "group": "System", "label": "Exception Handler", "description": "Catches fatal game crashes and handles them per fatalreboot/fatalfreeze.", "default": True},
    "debugout": {"section": "Settings", "type": "bool", "group": "Advanced", "label": "Debug Output", "description": "Emit DashLaunch debug logs over UART/network.", "default": False},
    "dumpfile": {"section": "Settings", "type": "path", "group": "Advanced", "label": "Crash Dump File", "description": "Optional path to write crash dumps.", "default": ""},
    "bootdelay": {"section": "Settings", "type": "string", "group": "System", "label": "Boot Delay (Hex)", "description": "Boot wait delay in DashLaunch hex units (default 0x2A).", "default": "0x2A"},
    "fakelive": {"section": "Settings", "type": "bool", "group": "Network", "label": "FakeLIVE", "description": "Reports offline profiles as LIVE-connected to games that require it.", "default": False},
    "nonetstore": {"section": "Settings", "type": "bool", "group": "Network", "label": "Hide Net Store", "description": "Hides Xbox LIVE Marketplace / store UI.", "default": True},
    "shuttemps": {"section": "Settings", "type": "bool", "group": "Hardware", "label": "Show Temps on Shutdown", "description": "Displays console temps during shutdown/errors.", "default": False},
    "devlink": {"section": "Settings", "type": "bool", "group": "Network", "label": "DevLink", "description": "Enables System Link on devkit-style configurations.", "default": False},
    "sockpatch": {"section": "Settings", "type": "bool", "group": "Network", "label": "Socket Patch", "description": "Patches network sockets for homebrew / LiNK compatibility.", "default": False},
    "passlaunch": {"section": "Settings", "type": "bool", "group": "Advanced", "label": "Pass Launch Data", "description": "Passes launch data through DashLaunch.", "default": False},
    "autofake": {"section": "Settings", "type": "bool", "group": "Network", "label": "Auto FakeLIVE", "description": "Enables FakeLIVE automatically for selected titles.", "default": False},
    "autoshut": {"section": "Settings", "type": "bool", "group": "Hardware", "label": "Auto Shutdown on Overtemp", "description": "Forces shutdown when thermal threshold is exceeded.", "default": False},
    "autoswap": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "Multi-Disc Auto Swap", "description": "Enables automatic disc swapping for multi-disc titles.", "default": True},
    "nohealth": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "Skip Health Warning", "description": "Skips Kinect / health warning screens.", "default": False},
    "nooobe": {"section": "Settings", "type": "bool", "group": "Behavior", "label": "Skip OOBE", "description": "Skips initial console out-of-box setup screens.", "default": True},
    "tempsbcast": {"section": "Settings", "type": "bool", "group": "Hardware", "label": "Broadcast Temperatures", "description": "Allows temperature info broadcasting on LAN.", "default": False},
    "temptime": {"section": "Settings", "type": "int", "group": "Hardware", "label": "Temp Broadcast Interval (s)", "description": "Interval for temperature broadcast.", "default": 10},
    "temptarget": {"section": "Settings", "type": "int", "group": "Hardware", "label": "Temp Target", "description": "DashLaunch fan/temp target reference.", "default": 0},
}

_SECTION_RE = re.compile(r"^[ \t]*\[([^\]]+)\][ \t]*(?:;[^\r\n]*)?\r?\n?$")
_KV_RE = re.compile(r"^([ \t]*)([^=;\r\n]+?)([ \t]*=[ \t]*)(.*?)(\r?\n?)$")


def parse_launch_ini(text: str) -> dict[str, Any]:
    """Parse launch.ini while keeping full line AST for lossless round-trip updates."""
    lines = text.splitlines(keepends=True)
    sections: dict[str, dict[str, str]] = {}
    section_order: list[str] = []
    line_records: list[dict[str, Any]] = []
    current_section = ""

    for raw_line in lines:
        sec_m = _SECTION_RE.match(raw_line)
        if sec_m:
            current_section = sec_m.group(1).strip()
            if current_section not in sections:
                sections[current_section] = {}
                section_order.append(current_section)
            line_records.append({"kind": "section", "section": current_section, "raw": raw_line})
            continue
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(";") or stripped.startswith("#"):
            line_records.append({"kind": "trivia", "section": current_section, "raw": raw_line})
            continue
        kv_m = _KV_RE.match(raw_line)
        if kv_m and current_section:
            indent, key, sep, val_and_comment, eol = kv_m.groups()
            key_clean = key.strip()
            # Separate trailing inline comment if preceded by whitespace and ';'
            comment = ""
            val = val_and_comment
            semi_idx = val_and_comment.find(" ;")
            if semi_idx != -1:
                val = val_and_comment[:semi_idx]
                comment = val_and_comment[semi_idx:]
            val_clean = val.strip()
            sections.setdefault(current_section, {})[key_clean] = val_clean
            line_records.append(
                {
                    "kind": "kv",
                    "section": current_section,
                    "key": key_clean,
                    "indent": indent,
                    "sep": sep,
                    "comment": comment,
                    "eol": eol or "\r\n",
                    "raw": raw_line,
                }
            )
        else:
            line_records.append({"kind": "trivia", "section": current_section, "raw": raw_line})

    # Detect case-insensitive mappings for plugins, settings, paths/quicklaunch, externals
    def _find_sec(name: str) -> tuple[str, dict[str, str]]:
        for s in section_order:
            if s.lower() == name.lower():
                return s, sections[s]
        return name, {}

    _, plugins_sec = _find_sec("Plugins")
    _, settings_sec = _find_sec("Settings")
    paths_sec_name, ql_sec = _find_sec("Paths")
    if not ql_sec:
        paths_sec_name, ql_sec = _find_sec("QuickLaunchButtons")
    _, ext_sec = _find_sec("Externals")

    plugins: list[dict[str, Any]] = []
    for slot in range(1, 6):
        val = ""
        for k, v in plugins_sec.items():
            if k.lower() == f"plugin{slot}":
                val = v
                break
        plugins.append({"slot": slot, "key": f"plugin{slot}", "path": val})

    # Collect unknown sections and unknown keys inside known sections
    known_sec_lower = {"settings", "plugins", "quicklaunchbuttons", "paths", "externals"}
    known_key_lower = {k.lower() for k in DASHLAUNCH_OPTION_CATALOG} | {f"autofake{i}" for i in range(10)}
    unknown_sections = [s for s in section_order if s.lower() not in known_sec_lower]
    unknown_keys: dict[str, list[str]] = {}
    for sec_name, kv_map in sections.items():
        if sec_name.lower() == "plugins":
            unk = [k for k in kv_map if k.lower() not in {f"plugin{i}" for i in range(1, 6)}]
        elif sec_name.lower() in ("settings", "quicklaunchbuttons", "paths", "externals"):
            unk = [k for k in kv_map if k.lower() not in known_key_lower]
        else:
            unk = list(kv_map.keys())
        if unk:
            unknown_keys[sec_name] = unk

    return {
        "sections": sections,
        "section_order": section_order,
        "plugins": plugins,
        "settings": settings_sec,
        "quick_launch": ql_sec,
        "paths_section_name": paths_sec_name,
        "externals": ext_sec,
        "unknown_sections": unknown_sections,
        "unknown_keys": unknown_keys,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "raw": text,
    }


def apply_launch_ini_updates(
    original_text: str,
    updates: dict[str, dict[str, str]],
) -> str:
    """Losslessly apply section->key->value updates onto original launch.ini text.

    Preserves all untouched lines, comments, unknown sections, unknown keys, ordering, and CRLF style.
    """
    eol = "\r\n" if "\r\n" in original_text else "\n"
    lines = original_text.splitlines(keepends=True)

    # Normalize updates map: section_lower -> {key_lower: (canonical_section, canonical_key, new_value)}
    pending: dict[str, dict[str, tuple[str, str, str]]] = {}
    for sec, kv_map in updates.items():
        if not isinstance(kv_map, dict):
            continue
        for k, v in kv_map.items():
            pending.setdefault(sec.lower(), {})[k.lower()] = (sec, k, str(v).strip())

    out_lines: list[str] = []
    current_sec_lower = ""
    section_insert_positions: dict[str, int] = {}

    for line in lines:
        sec_m = _SECTION_RE.match(line)
        if sec_m:
            if current_sec_lower:
                section_insert_positions[current_sec_lower] = len(out_lines)
            current_sec_lower = sec_m.group(1).strip().lower()
            out_lines.append(line)
            continue
        kv_m = _KV_RE.match(line)
        if kv_m and current_sec_lower in pending:
            indent, key, sep, val_and_comment, line_eol = kv_m.groups()
            kl = key.strip().lower()
            if kl in pending[current_sec_lower]:
                _, _, new_val = pending[current_sec_lower].pop(kl)
                comment = ""
                semi_idx = val_and_comment.find(" ;")
                if semi_idx != -1:
                    comment = val_and_comment[semi_idx:]
                out_lines.append(f"{indent}{key}{sep}{new_val}{comment}{line_eol or eol}")
                continue
        out_lines.append(line)

    if current_sec_lower:
        section_insert_positions[current_sec_lower] = len(out_lines)

    # Insert any new keys for existing sections (in reverse index order so positions stay valid)
    insertions: list[tuple[int, list[str]]] = []
    remaining_new_sections: list[tuple[str, list[tuple[str, str]]]] = []
    for sec_l, kv_pending in pending.items():
        if not kv_pending:
            continue
        if sec_l in section_insert_positions:
            pos = section_insert_positions[sec_l]
            lines_to_add = [f"{ck} = {nv}{eol}" for (_, ck, nv) in kv_pending.values()]
            insertions.append((pos, lines_to_add))
        else:
            canon_sec = next(iter(kv_pending.values()))[0]
            remaining_new_sections.append(
                (canon_sec, [(ck, nv) for (_, ck, nv) in kv_pending.values()])
            )

    for pos, lines_to_add in sorted(insertions, key=lambda x: x[0], reverse=True):
        # Insert right before trailing blank lines of the section when possible
        insert_at = pos
        while insert_at > 0 and out_lines[insert_at - 1].strip() == "":
            insert_at -= 1
        if insert_at > 0 and not out_lines[insert_at - 1].endswith(("\n", "\r")):
            out_lines[insert_at - 1] += eol
        out_lines[insert_at:insert_at] = lines_to_add

    # Append brand-new sections
    if remaining_new_sections:
        if out_lines and not out_lines[-1].endswith(("\n", "\r")):
            out_lines[-1] += eol
        for canon_sec, kv_list in remaining_new_sections:
            out_lines.append(f"{eol}[{canon_sec}]{eol}")
            for ck, nv in kv_list:
                out_lines.append(f"{ck} = {nv}{eol}")

    return "".join(out_lines)


def is_valid_xbox_path(path: str) -> bool:
    p = path.strip()
    if not p:
        return True
    pl = p.lower()
    if not any(pl.startswith(prefix) for prefix in VALID_DEVICE_PREFIXES):
        return False
    if ".." in p or "\n" in p or "\r" in p:
        return False
    return True


def validate_launch_ini(text: str) -> dict[str, Any]:
    """Validate launch.ini syntax, paths, booleans, and plugin slots."""
    parsed = parse_launch_ini(text)
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    if not parsed["section_order"]:
        errors.append({"field": "file", "message": "No INI sections found in launch.ini."})

    # Validate plugins
    seen_plugins: dict[str, int] = {}
    for p in parsed["plugins"]:
        path = p["path"].strip()
        if not path:
            continue
        if not is_valid_xbox_path(path):
            errors.append(
                {
                    "field": p["key"],
                    "message": f"Invalid Xbox 360 device path for {p['key']}: {path}",
                }
            )
        if not path.lower().endswith(".xex"):
            warnings.append(
                {
                    "field": p["key"],
                    "message": f"{p['key']} does not end with .xex ({path}). DashLaunch plugins are typically .xex files.",
                }
            )
        low = path.lower()
        if low in seen_plugins:
            warnings.append(
                {
                    "field": p["key"],
                    "message": f"{p['key']} duplicates plugin{seen_plugins[low]} ({path}).",
                }
            )
        seen_plugins[low] = p["slot"]

    # Validate known settings
    for sec_name, kv_map in parsed["sections"].items():
        if sec_name.lower() == "settings":
            for k, v in kv_map.items():
                meta = next(
                    (m for mk, m in DASHLAUNCH_OPTION_CATALOG.items() if mk.lower() == k.lower()),
                    None,
                )
                if not meta or not v:
                    continue
                if meta["type"] == "bool" and v.lower() not in ("true", "false", "1", "0"):
                    errors.append(
                        {"field": k, "message": f"Expected boolean (true/false) for {k}, got '{v}'."}
                    )
                elif meta["type"] == "int":
                    try:
                        int(v, 0)
                    except ValueError:
                        errors.append(
                            {"field": k, "message": f"Expected integer for {k}, got '{v}'."}
                        )
                elif meta["type"] == "path" and not is_valid_xbox_path(v):
                    errors.append(
                        {"field": k, "message": f"Invalid Xbox 360 path for {k}: '{v}'."}
                    )
        elif sec_name.lower() == "quicklaunchbuttons":
            for k, v in kv_map.items():
                if v and not is_valid_xbox_path(v):
                    errors.append(
                        {"field": k, "message": f"Invalid Xbox 360 path for {k}: '{v}'."}
                    )

    if parsed["unknown_sections"]:
        warnings.append(
            {
                "field": "unknown_sections",
                "message": (
                    f"Preserving {len(parsed['unknown_sections'])} unrecognized section(s): "
                    + ", ".join(parsed["unknown_sections"])
                ),
            }
        )
    if parsed["unknown_keys"]:
        count = sum(len(v) for v in parsed["unknown_keys"].values())
        warnings.append(
            {
                "field": "unknown_keys",
                "message": f"Preserving {count} unrecognized option(s) untouched.",
            }
        )

    # Safety warning for liveblock
    lb = next((v for k, v in parsed["settings"].items() if k.lower() == "liveblock"), "")
    if lb.lower() in ("false", "0"):
        warnings.append(
            {
                "field": "liveblock",
                "message": "liveblock is disabled. On RGH/JTAG consoles this exposes access to Xbox LIVE servers.",
            }
        )

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "parsed": {
            "section_order": parsed["section_order"],
            "plugins": parsed["plugins"],
            "unknown_sections": parsed["unknown_sections"],
            "unknown_keys": parsed["unknown_keys"],
        },
    }


def diff_launch_ini(old_text: str, new_text: str) -> str:
    return "".join(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile="launch.ini (current)",
            tofile="launch.ini (proposed)",
        )
    )
