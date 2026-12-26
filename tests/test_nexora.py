"""Comprehensive automated test suite for Nexora (protocols, safeguards, services, API)."""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest
from PIL import Image

# Use isolated temp data dir for tests
_TEST_TMP = Path(tempfile.mkdtemp(prefix="nexora_test_"))
os.environ["NEXORA_DATA_DIR"] = str(_TEST_TMP)

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core import config  # noqa: E402
from backend.core.database import db  # noqa: E402
from backend.core.locks import ConsoleConflictError, lock_manager  # noqa: E402
from backend.core.logger import export_diagnostic_report, log_event  # noqa: E402
from backend.core.security import (  # noqa: E402
    approve_device,
    create_pairing_request,
    deny_device,
    get_device_by_token,
    is_lan_ip,
    is_loopback,
    redact_value,
    revoke_device,
)
from backend.protocols.aurora_asset import AuroraAssetFile, parse_texture_header  # noqa: E402
from backend.protocols.aurora_db import read_aurora_content_db  # noqa: E402
from backend.protocols.dashlaunch_ini import (  # noqa: E402
    apply_launch_ini_updates,
    parse_launch_ini,
    validate_launch_ini,
)
from backend.protocols.ftp_client import (  # noqa: E402
    FtpConfig,
    XboxFtpClient,
    is_protected_flash_path,
    parse_list_line,
    to_ftp_path,
    to_xbox_path,
)
from backend.protocols.simulator import Xbox360Simulator  # noqa: E402
from backend.protocols.xex_parser import build_synthetic_xex2, parse_xex_bytes  # noqa: E402
from backend.services.connection_manager import connection_manager  # noqa: E402
from backend.services.dashlaunch_service import dashlaunch_service  # noqa: E402
from backend.services.game_service import game_service  # noqa: E402
from backend.services.organizer_service import organizer_service  # noqa: E402
from backend.services.quickinstall_service import inspect_zip_structure, quickinstall_service  # noqa: E402
from backend.services.repo_service import repo_service  # noqa: E402
from backend.services.skin_service import extract_palette_from_images, generate_m3_palette, skin_service  # noqa: E402
from backend.services.speedtest_service import speedtest_service  # noqa: E402
from backend.services.storage_service import storage_service  # noqa: E402
from backend.services.transfer_engine import transfer_engine  # noqa: E402
from backend.services.troubleshooter_service import troubleshooter_service  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def init_env():
    config.ensure_directories()
    db.initialize()
    repo_service.ensure_builtin_seeded()
    yield


def test_xex2_header_parser_roundtrip():
    raw = build_synthetic_xex2("4D53085B", media_id="5249A1B2", version_tuple=(1, 2, 34, 5), pe_name="default.xex", disc_number=2, disc_count=2)
    info = parse_xex_bytes(raw)
    assert info["valid"] is True
    assert info["title_id"] == "4D53085B"
    assert info["media_id"] == "5249A1B2"
    assert info["version"] == "1.2.34.5"
    assert info["original_pe_name"] == "default.xex"
    assert info["disc_number"] == 2 and info["disc_count"] == 2
    assert parse_xex_bytes(b"NOPE")["valid"] is False


def test_aurora_asset_rxea_roundtrip_pixel_exact():
    af = AuroraAssetFile()
    cover = Image.new("RGBA", (64, 48), (220, 80, 40, 255))
    cover.putpixel((10, 5), (10, 200, 250, 128))
    bg = Image.new("RGBA", (96, 54), (20, 60, 180, 255))
    af.set_image("boxart", cover, format_mode="argb8888")
    af.set_image("background", bg, format_mode="argb8888")
    af.set_image("screenshot_1", Image.new("RGBA", (32, 24), (30, 220, 90, 255)))

    blob = af.to_bytes()
    assert blob[:4] == b"RXEA"
    assert len(blob) > 2048

    parsed = AuroraAssetFile.from_bytes(blob)
    summary = parsed.summary()
    assert summary["has_boxart"] is True
    assert summary["has_background"] is True
    assert summary["screenshot_count"] == 1

    hdr_meta = parse_texture_header(parsed.entries[2].texture_header)
    assert hdr_meta["valid"] is True
    assert hdr_meta["width"] == 64 and hdr_meta["height"] == 48
    assert hdr_meta["data_format"] == 0x06

    out_cover = parsed.get_image("boxart")
    assert out_cover is not None
    assert out_cover.getpixel((0, 0)) == (220, 80, 40, 255)
    assert out_cover.getpixel((10, 5)) == (10, 200, 250, 128)


def test_dashlaunch_ini_lossless_preservation():
    original = (
        "; Top header comment\r\n"
        "[QuickLaunchButtons]\r\n"
        "Default = Hdd:\\Aurora\\Aurora.xex\r\n"
        "\r\n"
        "[Plugins]\r\n"
        "plugin1 = Hdd:\\Plugins\\ftpdll.xex\r\n"
        "plugin2 = \r\n"
        "\r\n"
        "[Settings]\r\n"
        "liveblock = true ; keep safe\r\n"
        "pingpatch = false\r\n"
        "unknown_custom_key = preserve_exact_value\r\n"
        "\r\n"
        "[VendorCustomSection]\r\n"
        "foo = bar_123\r\n"
    )
    updated = apply_launch_ini_updates(
        original,
        {
            "Settings": {"pingpatch": "true", "contpatch": "true"},
            "Plugins": {"plugin2": "Hdd:\\Plugins\\xbdm.xex"},
        },
    )
    assert "; Top header comment" in updated
    assert "; keep safe" in updated
    assert "unknown_custom_key = preserve_exact_value" in updated
    assert "[VendorCustomSection]" in updated
    assert "foo = bar_123" in updated
    assert "pingpatch = true" in updated
    assert "contpatch = true" in updated
    assert "plugin2 = Hdd:\\Plugins\\xbdm.xex" in updated
    parsed = parse_launch_ini(updated)
    assert "VendorCustomSection" in parsed["unknown_sections"]
    assert validate_launch_ini(updated)["valid"] is True

    bad = apply_launch_ini_updates(original, {"Plugins": {"plugin3": "C:\\bad\\path.xex"}})
    assert validate_launch_ini(bad)["valid"] is False


def test_ftp_paths_and_flash_guard():
    assert to_ftp_path("Hdd1:\\Games\\Halo Reach") == "/Hdd1/Games/Halo Reach"
    assert to_xbox_path("/Hdd1/Games/Halo Reach") == "Hdd1:\\Games\\Halo Reach"
    assert is_protected_flash_path("Flash:\\xboxupd.bin") is True
    assert is_protected_flash_path("/SysExt/foo") is True
    assert is_protected_flash_path("Hdd1:\\Games\\Halo") is False

    e1 = parse_list_line("drwxr-xr-x 1 xbox xbox 0 Dec 21 12:00 Halo Reach", "/Hdd1/Games")
    assert e1 and e1.is_dir and e1.name == "Halo Reach"
    e2 = parse_list_line("12-21-26  12:00PM       1024 default.xex", "/Hdd1/Games/Halo")
    assert e2 and not e2.is_dir and e2.size == 1024


def test_pairing_lifecycle_and_redaction():
    assert is_loopback("127.0.0.1") is True
    assert is_lan_ip("192.168.0.42") is True
    assert is_lan_ip("8.8.8.8") is False

    dev, tok = create_pairing_request("Pixel 9", "Mozilla/5.0 Android", "192.168.0.55")
    assert dev["status"] == "pending"
    assert len(dev["pairing_code"]) == 6
    assert get_device_by_token(tok) is None

    approved = approve_device(dev["id"])
    assert approved and approved["status"] == "approved"
    assert get_device_by_token(tok)["id"] == dev["id"]

    revoked = revoke_device(dev["id"])
    assert revoked and revoked["status"] == "revoked"
    assert get_device_by_token(tok) is None

    dev2, _ = create_pairing_request("Bad Phone", "Android", "192.168.0.99")
    assert deny_device(dev2["id"])["status"] == "denied"

    red = redact_value({"ftpdll_pass": "secret123", "url": "http://u:pw@host/x", "ok": "yes"})
    assert red["ftpdll_pass"] == "[REDACTED]"
    assert "pw@" not in red["url"]
    assert red["ok"] == "yes"


def test_quickinstall_zip_slip_and_validation():
    bad_zip = _TEST_TMP / "slip.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../evil.xex", b"XEX2")
    assert inspect_zip_structure(bad_zip, 1024)["valid"] is False

    no_game = _TEST_TMP / "empty_docs.zip"
    with zipfile.ZipFile(no_game, "w") as zf:
        zf.writestr("readme.txt", "nothing here")
    assert inspect_zip_structure(no_game, 1024)["valid"] is False

    good_zip = _TEST_TMP / "good_game.zip"
    cov = io.BytesIO()
    Image.new("RGB", (200, 300), (80, 140, 220)).save(cov, format="PNG")
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("TestGame/default.xex", build_synthetic_xex2("CAFE0001"))
        zf.writestr("TestGame/cover.png", cov.getvalue())
    res = inspect_zip_structure(good_zip, 1024)
    assert res["valid"] is True and res["has_xex"] is True and res["cover_member"] == "TestGame/cover.png"


def test_skin_color_extraction_and_m3_palette():
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (20, 180, 140)).save(buf, format="PNG")
    extracted = extract_palette_from_images([buf.getvalue()], mode="dark", variant="vibrant")
    assert extracted["extracted_colors"]
    pal_l = generate_m3_palette("#14B48C", "light", "tonal_spot")
    pal_d = generate_m3_palette("#14B48C", "dark", "expressive")
    assert pal_l["tokens"]["primary"].startswith("#")
    assert pal_d["tokens"]["surface"] != pal_l["tokens"]["surface"]


@pytest.mark.asyncio
async def test_lock_manager_prevents_conflicts():
    async with lock_manager.acquire("Hdd1:\\launch.ini", "Device A"):
        with pytest.raises(ConsoleConflictError):
            async with lock_manager.acquire("hdd1:/launch.ini", "Device B"):
                pass


@pytest.mark.asyncio
async def test_full_simulator_end_to_end():
    sim_dir = _TEST_TMP / "sim_fs"
    connection_manager.enable_simulation(True)
    # Re-point simulator root cleanly
    from backend.protocols.simulator import simulator
    assert simulator.running is True
    try:
        status = await connection_manager.probe_all()
        assert status["connected"] is True
        assert status["ftpdll"]["available"] is True
        assert status["aurora_ftp"]["available"] is True
        assert status["nova"]["available"] is True
        assert status["simulation_mode"] is True

        # Flash write guard refuses writes to Flash:
        with connection_manager.open_ftp("ftpdll") as cli:
            with pytest.raises(PermissionError):
                cli.write_bytes("Flash:\\danger.bin", b"nope")
            # Active mode check works on simulator
            drives = [e.name for e in cli.list_dir("/") if e.is_dir]
            assert "Hdd1" in drives and "Usb0" in drives

        # Read real Aurora content.db
        with connection_manager.open_ftp("ftpdll") as cli:
            raw_cdb = cli.read_bytes("Hdd1:\\Aurora\\Data\\Databases\\content.db")
            cdb_file = _TEST_TMP / "cdb.sqlite"
            cdb_file.write_bytes(raw_cdb)
            parsed_cdb = read_aurora_content_db(cdb_file)
            assert parsed_cdb["available"] is True and len(parsed_cdb["items"]) >= 6

        # Game Library sync + duplicate/favorite/protect + Aurora NOVA launch
        sync_res = await game_service.sync_library()
        assert sync_res["total"] >= 6
        games = game_service.list_games()
        assert games[0]["cover_url"] is not None
        g0 = games[0]
        game_service.update_game(g0["id"], {"is_favorite": True, "is_protected": True, "notes": "Great title"})
        launch_res = await game_service.launch_game(g0["id"])
        assert launch_res["launched_via"] == "aurora_nova"

        # Storage analysis + treemap + duplicate detector + uninstall recommendations
        st = await storage_service.analyze_device()
        assert len(st["devices"]) >= 2
        tree = storage_service.get_device_tree("Hdd1:")
        assert tree["tree"]["size"] > 0
        assert len(tree["duplicates"]) >= 1  # intentional readme duplicate
        recs = storage_service.uninstall_recommendations()
        # Protected favorite must NEVER appear in uninstall recommendations
        assert all(r["game_id"] != g0["id"] for r in recs)

        # Speed test upload+download+cleanup
        spd = await speedtest_service.run_test(size_mb=1, device="Hdd1:", method="ftpdll", include_download=True)
        assert spd["cleanup_ok"] is True
        assert spd["upload_avg_bps"] > 0 and spd["download_avg_bps"] > 0
        assert spd["is_simulation"] is True

        # DashLaunch lossless save + backup + restore
        dl_cfg = await dashlaunch_service.load_config()
        assert "CustomUserSection" in dl_cfg["unknown_sections"]
        save_res = await dashlaunch_service.save_updates(updates={"Settings": {"pingpatch": "false"}})
        assert save_res["ok"] is True
        dl_after = await dashlaunch_service.load_config()
        assert "CustomUserSection" in dl_after["unknown_sections"]
        assert "keep_me_verbatim" in dl_after["raw"]
        await dashlaunch_service.restore_backup(save_res["backup"]["id"])

        # Aurora Skin color extraction
        skins = await skin_service.list_installed()
        assert len(skins) >= 3
        pal = await skin_service.extract_skin_colors("NeonEmerald")
        assert len(pal["extracted_colors"]) >= 1

        # Quickinstall full pipeline (extract -> verify -> transfer -> cover .asset -> cleanup)
        db.set_setting("quickinstall", {
            **db.get_setting("quickinstall", {}),
            "min_free_disk_mb": 10,
            "overwrite_existing": True,
            "delete_zip_after_extract": False,
            "delete_extracted_after_transfer": True,
            "auto_apply_cover": True,
        })
        qi_zip = _TEST_TMP / "QI_Sample.zip"
        cov = io.BytesIO()
        Image.new("RGB", (200, 300), (240, 90, 140)).save(cov, format="PNG")
        with zipfile.ZipFile(qi_zip, "w") as zf:
            zf.writestr("QISampleGame/default.xex", build_synthetic_xex2("BEEF0123"))
            zf.writestr("QISampleGame/cover.png", cov.getvalue())
        job = await quickinstall_service.enqueue_archive(qi_zip, origin="manual_upload")
        # Wait for async completion
        for _ in range(50):
            cur = quickinstall_service.get_job(job["id"])
            if cur and cur["status"] in ("completed", "failed"):
                break
            await asyncio.sleep(0.1)
        final_job = quickinstall_service.get_job(job["id"])
        assert final_job and final_job["status"] == "completed", final_job
        assert final_job["cover_applied"] == 1
        assert final_job["extracted_deleted"] == 1
        assert qi_zip.exists()  # original ZIP preserved because delete_zip_after_extract=False

        # Folder organizer preview, execute, undo
        org_dir = _TEST_TMP / "org_test"
        org_dir.mkdir(exist_ok=True)
        (org_dir / "demo.zip").write_bytes(b"zip")
        (org_dir / "pic.png").write_bytes(b"png")
        prev = await organizer_service.preview(scope="local", target_dir=str(org_dir), rule="by_extension")
        assert prev["count"] == 2
        ex = await organizer_service.execute(scope="local", target_dir=str(org_dir), rule="by_extension", operations=prev["operations"])
        assert len(ex["executed"]) == 2
        assert (org_dir / "Archives" / "demo.zip").exists()
        undo_res = await organizer_service.undo(ex["id"])
        assert undo_res["reverted"] == 2
        assert (org_dir / "demo.zip").exists()

        # Diagnostic report redaction + troubleshooter
        log_event("system", "Test log entry")
        rep = export_diagnostic_report()
        assert rep["console"]["ftpdll_pass"] == "[REDACTED]" if "ftpdll_pass" in rep["console"] else True
        tb = await troubleshooter_service.diagnose()
        assert isinstance(tb["findings"], list)
    finally:
        connection_manager.enable_simulation(False)


def test_transfer_engine_enqueue_pause_cancel():
    src = _TEST_TMP / "trf_src.bin"
    src.write_bytes(b"hello world" * 100)
    item = transfer_engine.enqueue(direction="upload", source_path=str(src), dest_path="Hdd1:\\test\\trf_src.bin")
    assert item["status"] == "queued"
    paused = transfer_engine.pause(item["id"])
    assert paused and paused["status"] == "paused"
    cancelled = transfer_engine.cancel(item["id"])
    assert cancelled and cancelled["status"] == "cancelled"
    with pytest.raises(PermissionError):
        transfer_engine.enqueue(direction="upload", source_path=str(src), dest_path="Flash:\\bad.bin")


def test_real_hardware_regression_guards():
    # 1. xFTPDll f-prefixed drive mapping & extended Flash/System write guards
    from backend.protocols.ftp_client import CANONICAL_TO_XFTPDLL, XFTPDLL_TO_CANONICAL, XboxFtpClient
    assert is_protected_flash_path("fFlash:\\nand.bin") is True
    assert is_protected_flash_path("fHddSysEx:\\x") is True
    assert is_protected_flash_path("fIntMuSysEx:\\x") is True
    assert is_protected_flash_path("System:\\x") is True
    assert CANONICAL_TO_XFTPDLL["hdd1"] == "fHdd"
    assert XFTPDLL_TO_CANONICAL["fhdd"] == "Hdd1"
    cli = XboxFtpClient(FtpConfig(host="127.0.0.1"))
    cli.is_xftpdll = True
    assert cli._map_path_for_server("Hdd1:\\launch.ini") == "/fHdd/launch.ini"

    # 2. Real Xbox 360 D3D texture header bitfields (captured from GL58480880.asset / BK43430814.asset)
    import struct
    real_hdr = struct.pack(
        ">13I",
        0x00000003, 0x00000001, 0, 0, 0, 0xFFFF0000, 0xFFFF0000,
        0x08000002, 0x00000054, 0x004AE383, 0x00000D10, 0, 0x00000A00,
    )
    meta = parse_texture_header(real_hdr)
    assert meta["data_format"] == 0x14  # Linear DXT4/5
    assert meta["endian"] == 1          # 8-in-16
    assert meta["width"] == 900 and meta["height"] == 600
    assert meta["pitch_units"] == 32
    assert meta["swizzle"] == (0, 1, 2, 3)

    # 3. DashLaunch 3.21 real [Paths] and [Externals] sections
    real_ini = (
        "[Paths]\r\n"
        "Default = Hdd:\\Aurora 0.7b.2 - Release Package\\Aurora.xex\r\n"
        "[Plugins]\r\n"
        "plugin1 = Hdd:\\Plugins\\Proto.xex\r\n"
        "plugin2 = Hdd:\\Plugins\\ftpdll.xex\r\n"
        "[Externals]\r\n"
        "ftpserv = false\r\n"
        "ftpport = 21\r\n"
        "[Settings]\r\n"
        "xblapatch = false\r\n"
        "licpatch = false\r\n"
        "autofake0 = 0x00000000\r\n"
    )
    parsed = parse_launch_ini(real_ini)
    assert parsed["paths_section_name"] == "Paths"
    assert parsed["unknown_sections"] == []
    assert parsed["unknown_keys"] == {}

    # 4. Aurora NOVA /title & Windows FILETIME conversion & hardware-key redaction
    from backend.services.connection_manager import _normalize_nova_title, nova_device_path_to_xbox
    from backend.protocols.aurora_db import filetime_to_unix
    norm = _normalize_nova_title({
        "path": "\\Device\\Harddisk0\\Partition1\\Aurora 0.7b.2 - Release Package\\Aurora.xex",
        "titleid": "0xFFFE07D1",
    })
    assert norm["is_dashboard"] is True and norm["name"] == "Aurora Dashboard"
    assert nova_device_path_to_xbox(norm["path"]) == "Hdd1:\\Aurora 0.7b.2 - Release Package\\Aurora.xex"
    ts = filetime_to_unix(134420237228110000)
    assert ts is not None and 1_700_000_000 < ts < 2_000_000_000
    red = redact_value({"cpukey": "AAA", "dvdkey": "BBB", "serial": "123", "consoleid": "456", "xuid": "789", "ok": "keep"})
    assert all(red[k] == "[REDACTED]" for k in ("cpukey", "dvdkey", "serial", "consoleid", "xuid"))
    assert red["ok"] == "keep"


def test_xzp_xuiz_parser_validator_and_extractor():
    import struct
    from backend.protocols.xzp_archive import XzpArchive
    # Build minimal valid XUIZ v1 archive with one PNG image
    png_buf = io.BytesIO()
    Image.new("RGB", (32, 32), (53, 228, 169)).save(png_buf, format="PNG")
    payload = png_buf.getvalue()
    fname = "preview.png".encode("utf-16-be")
    dir_entry = struct.pack(">IIB", len(payload), 0, len("preview.png")) + fname
    total_size = 22 + len(dir_entry) + len(payload)
    hdr = struct.pack(">4sIIIIH", b"XUIZ", 1, total_size, 0, len(dir_entry), 1)
    blob = hdr + dir_entry + payload

    xzp = XzpArchive(blob)
    summ = xzp.summary()
    assert summ["format"] == "XUIZ" and summ["entry_count"] == 1 and summ["size_matches"] is True
    assert len(xzp.sample_images()) == 1
    out_dir = _TEST_TMP / "xzp_out"
    files = xzp.extract_all(out_dir)
    assert files == ["preview.png"] and (out_dir / "preview.png").read_bytes() == payload

    # Verify zip-slip style traversal blocked inside XUIZ
    bad_name = "../evil.xur".encode("utf-16-be")
    bad_entry = struct.pack(">IIB", 4, 0, len("../evil.xur")) + bad_name
    bad_hdr = struct.pack(">4sIIIIH", b"XUIZ", 1, 22 + len(bad_entry) + 4, 0, len(bad_entry), 1)
    with pytest.raises(ValueError, match="Unsafe path"):
        XzpArchive(bad_hdr + bad_entry + b"NOPE")

    # Verify signed 32-bit FTP SIZE wraparound (2-4 GiB files on Aurora FTP) is normalized to uint32
    from unittest.mock import MagicMock
    from backend.protocols.ftp_client import FtpConfig, XboxFtpClient
    cli = XboxFtpClient(FtpConfig(host="127.0.0.1", port=21))
    cli._ftp = MagicMock()
    cli._ftp.size.return_value = -378855456
    assert cli.get_size("Hdd1:\\Games\\movie.cpk") == 3916111840

    # Verify invalid magic rejected
    with pytest.raises(ValueError, match="magic"):
        XzpArchive(b"XXXX" + b"\x00" * 32)


def test_fatx_sanitization_and_quickinstall_wrapper_resolution():
    from backend.protocols.ftp_client import (
        diagnose_fatx_issues,
        plan_fatx_relative_paths,
        sanitize_fatx_segment,
    )
    from backend.services.quickinstall_service import _find_cover_file, _resolve_game_root

    # 45-char promo filename & 45-char accented filename (real Hollow Knight failure cases)
    f1 = "TokyoGames XBOX 360 Seu Melhor LAR - Site.url"
    f2 = "TokyoGames - TokyoGames é o Lugar TRAP V1.mp3"
    s1 = sanitize_fatx_segment(f1)
    s2 = sanitize_fatx_segment(f2)
    assert len(s1) <= 42 and s1.endswith(".url") and s1.isascii()
    assert len(s2) <= 42 and s2.endswith(".mp3") and s2.isascii() and "e o Lugar" in s2
    # Brackets [] remain allowed (empirically verified on real Xbox 360), illegal chars become '_'
    assert sanitize_fatx_segment("Hollow Knight v1.5 [PT-BR] (tokyogamesrgh)") == "Hollow Knight v1.5 [PT-BR] (tokyogamesrgh)"
    assert sanitize_fatx_segment("a:b*c?d=e+f,g;h.txt") == "a_b_c_d_e_f_g_h.txt"
    issues = diagnose_fatx_issues(f"dir/{f2}")
    assert any("45 chars" in msg for msg in issues) and any("non-ASCII" in msg for msg in issues)

    # Deterministic directory mapping + case-insensitive collision dedup within 42 chars
    long_dir = "A" * 50
    plan = plan_fatx_relative_paths([
        f"{long_dir}/SameName.bin",
        f"{long_dir}/samename.bin",
        f"{long_dir}/{'X' * 45}.dat",
        f"{long_dir}/{'X' * 45}_extra.dat",
    ])
    mapped_dirs = {safe.split("/")[0] for _orig, safe, _chg in plan}
    assert len(mapped_dirs) == 1 and len(next(iter(mapped_dirs))) <= 42
    mapped_files = [safe.split("/")[1] for _orig, safe, _chg in plan]
    assert len({m.lower() for m in mapped_files}) == 4
    assert all(len(m) <= 42 and m.endswith((".bin", ".dat")) for m in mapped_files)

    # Ripper wrapper folder unwraps cleanly while still locating Cover/cover.png
    wrap_stage = _TEST_TMP / "qi_wrapper_test"
    real_game = wrap_stage / "Hollow Knight [PT-BR]" / "Hollow Knight PT-BR (v1.5)"
    cov_dir = wrap_stage / "Hollow Knight [PT-BR]" / "Cover"
    real_game.mkdir(parents=True, exist_ok=True)
    cov_dir.mkdir(parents=True, exist_ok=True)
    (real_game / "default.xex").write_bytes(build_synthetic_xex2("524B4E31"))
    (cov_dir / "cover.png").write_bytes(b"PNG")
    (wrap_stage / "Hollow Knight [PT-BR]" / f1).write_text("url")
    resolved, game_name = _resolve_game_root(wrap_stage, "fallback")
    assert resolved == real_game and game_name == "Hollow Knight PT-BR (v1.5)"
    found_cover = _find_cover_file(wrap_stage, resolved)
    assert found_cover == cov_dir / "cover.png"

    # Multi-disc wrapper must NOT unwrap
    md_stage = _TEST_TMP / "qi_multidisc"
    for dname in ("Disc 1", "Disc 2"):
        d = md_stage / "MyGame" / dname
        d.mkdir(parents=True, exist_ok=True)
        (d / "default.xex").write_bytes(build_synthetic_xex2("CAFE0002"))
    md_resolved, _ = _resolve_game_root(md_stage, "MyGame")
    assert md_resolved == md_stage / "MyGame"

    # Sibling non-cover data folder must NOT unwrap
    data_stage = _TEST_TMP / "qi_sibling_data"
    (data_stage / "App" / "bin").mkdir(parents=True, exist_ok=True)
    (data_stage / "App" / "data").mkdir(parents=True, exist_ok=True)
    (data_stage / "App" / "bin" / "app.xex").write_bytes(build_synthetic_xex2("CAFE0003"))
    (data_stage / "App" / "data" / "pak.bin").write_bytes(b"123")
    data_resolved, _ = _resolve_game_root(data_stage, "App")
    assert data_resolved == data_stage / "App"

    # GOD tree must NOT unwrap
    god_stage = _TEST_TMP / "qi_god"
    god_inner = god_stage / "GameGOD" / "CAFE0004" / "00007000"
    god_inner.mkdir(parents=True, exist_ok=True)
    (god_inner / "container").write_bytes(b"GOD")
    god_resolved, _ = _resolve_game_root(god_stage, "GameGOD")
    assert god_resolved == god_stage / "GameGOD"


def test_aurora_asset_path_prefers_content_id_suffix():
    from types import SimpleNamespace
    from backend.services.quickinstall_service import _resolve_aurora_asset_path

    class _FakeCli:
        def __init__(self, names):
            self._names = names
        def exists(self, path):
            return "Aurora 0.7b.2" in path
        def list_dir(self, path):
            if path == "Hdd1:\\":
                return [SimpleNamespace(name="Aurora 0.7b.2", path="Hdd1:\\Aurora 0.7b.2", is_dir=True)]
            return [SimpleNamespace(name=n, path=f"{path}\\{n}", is_dir=True) for n in self._names]

    # Bare orphaned folder exists alphabetically before real ContentId-suffixed folder
    cli_both = _FakeCli(["524B4E31", "524B4E31_00000063", "4D5308BC_00000006"])
    _adir, gc = _resolve_aurora_asset_path(cli_both, "524B4E31", "boxart")
    _adir, bk = _resolve_aurora_asset_path(cli_both, "524B4E31", "background")
    _adir, gl = _resolve_aurora_asset_path(cli_both, "524B4E31", "icon")
    assert gc == "Hdd1:\\Aurora 0.7b.2\\Data\\GameData\\524B4E31_00000063\\GC524B4E31.asset"
    assert bk == "Hdd1:\\Aurora 0.7b.2\\Data\\GameData\\524B4E31_00000063\\BK524B4E31.asset"
    assert gl == "Hdd1:\\Aurora 0.7b.2\\Data\\GameData\\524B4E31_00000063\\GL524B4E31.asset"

    # Real Aurora layout with unscanned title returns None instead of creating orphaned bare folder
    cli_unscanned = _FakeCli(["4D5308BC_00000006"])
    _adir, unscanned = _resolve_aurora_asset_path(cli_unscanned, "524B4E31", "boxart")
    assert unscanned is None

    # Legacy/simulator layout without '_' suffixes falls back to bare {TitleID}
    cli_legacy = _FakeCli(["4D5308BC"])
    _adir, legacy = _resolve_aurora_asset_path(cli_legacy, "524B4E31", "boxart")
    assert legacy == "Hdd1:\\Aurora 0.7b.2\\Data\\GameData\\524B4E31\\GC524B4E31.asset"


def test_quickinstall_7z_archive_support():
    import shutil, subprocess
    from backend.services.quickinstall_service import (
        _extract_archive_to_staging,
        inspect_archive_structure,
    )
    if not shutil.which("7z"):
        pytest.skip("7z not installed")
    src = _TEST_TMP / "qi_7z_src" / "SampleGame"
    src.mkdir(parents=True, exist_ok=True)
    (src / "default.xex").write_bytes(build_synthetic_xex2("CAFE0077"))
    Image.new("RGB", (128, 128), (90, 180, 240)).save(src / "cover.png", format="PNG")
    arch = _TEST_TMP / "sample_game.7z"
    subprocess.run(["7z", "a", "-y", str(arch), str(src)], check=True, capture_output=True)
    info = inspect_archive_structure(arch, 1024)
    assert info["valid"] is True and info["has_xex"] is True and info["cover_member"].endswith("cover.png")
    out = _TEST_TMP / "qi_7z_out"
    _extract_archive_to_staging(arch, out)
    assert (out / "SampleGame" / "default.xex").is_file() and (out / "SampleGame" / "cover.png").is_file()

    # Password-protected .7z archive: detect, reject wrong password, succeed with correct password
    enc_arch = _TEST_TMP / "sample_game_enc.7z"
    subprocess.run(["7z", "a", "-y", "-psecret123", "-mhe=on", str(enc_arch), str(src)], check=True, capture_output=True)
    res_none = inspect_archive_structure(enc_arch, 1024)
    assert res_none["valid"] is False and res_none.get("needs_password") is True
    res_bad = inspect_archive_structure(enc_arch, 1024, password="wrong")
    assert res_bad["valid"] is False and res_bad.get("needs_password") is True
    res_ok = inspect_archive_structure(enc_arch, 1024, password="secret123")
    assert res_ok["valid"] is True and res_ok["has_xex"] is True
    enc_out = _TEST_TMP / "qi_7z_enc_out"
    _extract_archive_to_staging(enc_arch, enc_out, password="secret123")
    assert (enc_out / "SampleGame" / "default.xex").is_file()
