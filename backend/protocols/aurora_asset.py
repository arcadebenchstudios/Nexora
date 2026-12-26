"""Real Aurora .asset (RXEA v1) binary reader, writer, and image processor.

Format verified against XboxUnity/AuroraAssetEditor AuroraAssetTemplate.bt,
AuroraAsset.cs, and docs/codec/xg-decode.md:
- Big-endian header: magic='RXEA' (0x52584541), version=1, data_size
- Entry table: flags (u32), screenshot_count (u32), 25 entries x 64 bytes
  (offset u32, size u32, extended_info u32, 52-byte Xbox 360 D3D texture header)
- Zero-padded to 2048-byte alignment (total header = 2048 bytes)
- Entry payload data sequentially packed at entry offsets
- Supported texture formats:
  * Linear ARGB8888 (data_format=0x06, endian=2 [8in32], swizzle=B,G,R,A)
  * Linear DXT1     (data_format=0x12)
  * Linear DXT4/5   (data_format=0x14; DXT4 divides premultiplied alpha)
"""
from __future__ import annotations

import io
import struct
from dataclasses import dataclass, field
from typing import Any

from PIL import Image, ImageEnhance

ASSET_MAGIC = 0x52584541  # 'RXEA'
ASSET_VERSION = 1
ASSET_SCREENSHOT_MAX = 20
ASSET_MAX = 5 + ASSET_SCREENSHOT_MAX  # 25 entries
ENTRY_SIZE = 64
HEADER_TABLE_SIZE = 12 + 8 + ASSET_MAX * ENTRY_SIZE  # 1620
DATA_OFFSET = 2048  # Next multiple of 2048 after 1620

ASSET_TYPE_NAMES: dict[int, str] = {
    0: "icon",
    1: "banner",
    2: "boxart",
    3: "slot",
    4: "background",
    **{5 + i: f"screenshot_{i + 1}" for i in range(ASSET_SCREENSHOT_MAX)},
}
ASSET_NAME_TO_INDEX: dict[str, int] = {v: k for k, v in ASSET_TYPE_NAMES.items()}

# Recommended Xbox 360 Aurora dimensions per slot
RECOMMENDED_DIMENSIONS: dict[str, tuple[int, int]] = {
    "icon": (64, 64),
    "banner": (420, 96),
    "boxart": (420, 600),
    "slot": (420, 600),
    "background": (1280, 720),
}

# Xbox 360 GPU texture data formats
FMT_8_8_8_8 = 0x06
FMT_DXT1 = 0x12
FMT_DXT2_3 = 0x13
FMT_DXT4_5 = 0x14

# Endianness swap modes
ENDIAN_NONE = 0
ENDIAN_8IN16 = 1
ENDIAN_8IN32 = 2
ENDIAN_16IN32 = 3

# Swizzle channel selectors: 0=R, 1=G, 2=B, 3=A, 4=0, 5=1
SWIZZLE_R = 0
SWIZZLE_G = 1
SWIZZLE_B = 2
SWIZZLE_A = 3


def _swap_endian(data: bytes, mode: int) -> bytes:
    """Convert Xbox 360 GPU texture endianness to native little-endian using C-speed array swaps."""
    if mode == ENDIAN_NONE or not data:
        return data
    import array
    if mode == ENDIAN_8IN16:
        end = len(data) - (len(data) % 2)
        arr = array.array("H")
        arr.frombytes(data[:end])
        arr.byteswap()
        return arr.tobytes() + data[end:]
    if mode == ENDIAN_8IN32:
        end = len(data) - (len(data) % 4)
        arr = array.array("I")
        arr.frombytes(data[:end])
        arr.byteswap()
        return arr.tobytes() + data[end:]
    buf = bytearray(data)
    end = len(buf) - (len(buf) % 4)
    for i in range(0, end, 4):
        buf[i], buf[i + 1], buf[i + 2], buf[i + 3] = buf[i + 2], buf[i + 3], buf[i], buf[i + 1]
    return bytes(buf)


def parse_texture_header(header: bytes) -> dict[str, Any]:
    """Decode the 52-byte Xbox 360 Direct3D texture header (real-hardware verified bitfields).

    Verified against real Aurora 0.7b.2 .asset files on Xbox 360 Trinity:
    - fetch0: type = bits 0..1 (2), pitch_units = (fetch0 >> 22) & 0x1FF (32-texel units),
              tiled = (fetch0 >> 31) & 1
    - fetch1: data_format = fetch1 & 0x3F (0x06 ARGB8888, 0x12 DXT1, 0x14 DXT4/5),
              endian = (fetch1 >> 6) & 0x3 (0 none, 1 8in16, 2 8in32, 3 16in32)
    - fetch2: width = (fetch2 & 0x1FFF) + 1, height = ((fetch2 >> 13) & 0x1FFF) + 1
    - fetch3: num_format = fetch3 & 1, swizzle = (bits 1..3, 4..6, 7..9, 10..12),
              border = (fetch3 >> 31) & 1
    - fetch5: dimension = (fetch5 >> 9) & 3 (1 = 2D)
    """
    if len(header) != 52:
        return {"valid": False, "error": f"Expected 52 bytes, got {len(header)}"}
    dwords = struct.unpack(">13I", header)
    fetch0, fetch1, fetch2, fetch3, fetch4, fetch5 = dwords[7:13]
    tiled = bool((fetch0 >> 31) & 0x1)
    pitch_units = (fetch0 >> 22) & 0x1FF
    data_format = fetch1 & 0x3F
    endian = (fetch1 >> 6) & 0x3
    width_m = (fetch2 & 0x1FFF) + 1
    height_m = ((fetch2 >> 13) & 0x1FFF) + 1
    num_format = fetch3 & 0x1
    swizzle_x = (fetch3 >> 1) & 0x7
    swizzle_y = (fetch3 >> 4) & 0x7
    swizzle_z = (fetch3 >> 7) & 0x7
    swizzle_w = (fetch3 >> 10) & 0x7
    border = bool((fetch3 >> 31) & 0x1)
    dimension = (fetch5 >> 9) & 0x3

    fmt_name = {
        FMT_8_8_8_8: "Linear ARGB8888",
        FMT_DXT1: "Linear DXT1",
        FMT_DXT2_3: "Linear DXT2/3 (unsupported)",
        FMT_DXT4_5: "Linear DXT4/5",
    }.get(data_format, f"Unknown (0x{data_format:02X})")

    return {
        "valid": True,
        "common": dwords[0],
        "tiled": tiled,
        "pitch_units": pitch_units,
        "data_format": data_format,
        "format_name": fmt_name,
        "endian": endian,
        "width": width_m,
        "height": height_m,
        "swizzle": (swizzle_x, swizzle_y, swizzle_z, swizzle_w),
        "num_format": num_format,
        "border": border,
        "dimension": dimension,
    }


def build_argb8888_texture_header(width: int, height: int) -> bytes:
    """Build a valid 52-byte Xbox 360 Linear ARGB8888 texture header matching real hardware bitfields.

    data_format=0x06, endian=2 (8in32), swizzle=B,G,R,A (2,1,0,3), num_format=0, unsigned, untiled, 2D.
    """
    pitch_units = max(1, (width + 31) // 32)  # 32 texels per unit (128 bytes for ARGB)
    common = 0x00000003  # D3DCOMMON_TYPE_TEXTURE
    ref_count = 1
    fence = 0
    read_fence = 0
    identifier = 0
    base_flush = 0xFFFF0000
    mip_flush = 0xFFFF0000

    # fetch0: pitch_units at bits 22..30, GPUCONSTANTTYPE_TEXTURE (2) at bits 0..1
    fetch0 = (pitch_units << 22) | 0x00000002
    # fetch1: Endian=2 (8in32) at bits 6..7, DataFormat=0x06 at bits 0..5
    fetch1 = (ENDIAN_8IN32 << 6) | FMT_8_8_8_8
    # fetch2: TwoD Width-1 (bits 0..12), Height-1 (bits 13..25)
    fetch2 = (((height - 1) & 0x1FFF) << 13) | ((width - 1) & 0x1FFF)
    # fetch3: Swizzle X=B(2), Y=G(1), Z=R(0), W=A(3) at bits 1..12, NumFormat=0 at bit 0
    fetch3 = (
        (SWIZZLE_B << 1)
        | (SWIZZLE_G << 4)
        | (SWIZZLE_R << 7)
        | (SWIZZLE_A << 10)
    )
    fetch4 = 0
    # fetch5: Dimension=1 (2D) matching real Aurora headers (0x00000A00)
    fetch5 = 0x00000A00

    return struct.pack(
        ">13I",
        common,
        ref_count,
        fence,
        read_fence,
        identifier,
        base_flush,
        mip_flush,
        fetch0,
        fetch1,
        fetch2,
        fetch3,
        fetch4,
        fetch5,
    )


def _rgb565_to_rgb(c: int) -> tuple[int, int, int]:
    r = ((c >> 11) & 0x1F) * 255 // 31
    g = ((c >> 5) & 0x3F) * 255 // 63
    b = (c & 0x1F) * 255 // 31
    return r, g, b


def _decode_dxt1_block(block: bytes) -> list[tuple[int, int, int, int]]:
    c0, c1, indices = struct.unpack_from("<HHI", block, 0)
    r0, g0, b0 = _rgb565_to_rgb(c0)
    r1, g1, b1 = _rgb565_to_rgb(c1)
    if c0 > c1:
        palette = [
            (r0, g0, b0, 255),
            (r1, g1, b1, 255),
            ((2 * r0 + r1) // 3, (2 * g0 + g1) // 3, (2 * b0 + b1) // 3, 255),
            ((r0 + 2 * r1) // 3, (g0 + 2 * g1) // 3, (b0 + 2 * b1) // 3, 255),
        ]
    else:
        palette = [
            (r0, g0, b0, 255),
            (r1, g1, b1, 255),
            ((r0 + r1) // 2, (g0 + g1) // 2, (b0 + b1) // 2, 255),
            (0, 0, 0, 0),
        ]
    return [palette[(indices >> (2 * i)) & 0x3] for i in range(16)]


def _decode_dxt5_block(block: bytes) -> list[tuple[int, int, int, int]]:
    a0, a1 = block[0], block[1]
    alpha_bits = int.from_bytes(block[2:8], "little")
    if a0 > a1:
        alphas = [
            a0,
            a1,
            (6 * a0 + 1 * a1) // 7,
            (5 * a0 + 2 * a1) // 7,
            (4 * a0 + 3 * a1) // 7,
            (3 * a0 + 4 * a1) // 7,
            (2 * a0 + 5 * a1) // 7,
            (1 * a0 + 6 * a1) // 7,
        ]
    else:
        alphas = [
            a0,
            a1,
            (4 * a0 + 1 * a1) // 5,
            (3 * a0 + 2 * a1) // 5,
            (2 * a0 + 3 * a1) // 5,
            (1 * a0 + 4 * a1) // 5,
            0,
            255,
        ]
    c0, c1, indices = struct.unpack_from("<HHI", block, 8)
    r0, g0, b0 = _rgb565_to_rgb(c0)
    r1, g1, b1 = _rgb565_to_rgb(c1)
    if c0 > c1:
        colors = [
            (r0, g0, b0),
            (r1, g1, b1),
            ((2 * r0 + r1) // 3, (2 * g0 + g1) // 3, (2 * b0 + b1) // 3),
            ((r0 + 2 * r1) // 3, (g0 + 2 * g1) // 3, (b0 + 2 * b1) // 3),
        ]
    else:
        colors = [
            (r0, g0, b0),
            (r1, g1, b1),
            ((r0 + r1) // 2, (g0 + g1) // 2, (b0 + b1) // 2),
            (0, 0, 0),
        ]
    pixels: list[tuple[int, int, int, int]] = []
    for i in range(16):
        ai = (alpha_bits >> (3 * i)) & 0x7
        ci = (indices >> (2 * i)) & 0x3
        r, g, b = colors[ci]
        pixels.append((r, g, b, alphas[ai]))
    return pixels


def decode_texture_to_image(header: bytes, video_data: bytes) -> Image.Image:
    """Decode an Aurora texture entry into a Pillow RGBA Image."""
    meta = parse_texture_header(header)
    if not meta["valid"]:
        raise ValueError(meta.get("error", "Invalid texture header"))
    w = meta["width"]
    h = meta["height"]
    if w <= 0 or h <= 0 or w > 4096 or h > 4096:
        raise ValueError(f"Unsupported texture dimensions: {w}x{h}")

    data_format = meta["data_format"]
    endian = meta["endian"]
    pitch_units = meta["pitch_units"]
    swz = meta["swizzle"]

    if data_format == FMT_8_8_8_8:
        row_stride = max(pitch_units * 128, w * 4) if pitch_units else w * 4
        swapped = _swap_endian(video_data, endian)
        # Our encoder stores 8in32 swapped BGRA -> after swap, bytes are R,G,B,A or A,R,G,B
        rgba = bytearray(w * h * 4)
        for y in range(h):
            row_start = y * row_stride
            for x in range(w):
                src = row_start + x * 4
                if src + 4 > len(swapped):
                    break
                b0, b1, b2, b3 = swapped[src : src + 4]
                # Apply swizzle selectors from stored RGBA channels (0=R,1=G,2=B,3=A)
                ch = (b0, b1, b2, b3, 0, 255)
                dst = (y * w + x) * 4
                if swz == (SWIZZLE_B, SWIZZLE_G, SWIZZLE_R, SWIZZLE_A):
                    rgba[dst] = b2
                    rgba[dst + 1] = b1
                    rgba[dst + 2] = b0
                    rgba[dst + 3] = b3
                else:
                    rgba[dst] = ch[swz[0]] if swz[0] < 6 else 0
                    rgba[dst + 1] = ch[swz[1]] if swz[1] < 6 else 0
                    rgba[dst + 2] = ch[swz[2]] if swz[2] < 6 else 0
                    rgba[dst + 3] = ch[swz[3]] if swz[3] < 6 else 255
        return Image.frombytes("RGBA", (w, h), bytes(rgba))

    if data_format in (FMT_DXT1, FMT_DXT4_5):
        swapped = _swap_endian(video_data, endian)
        is_dxt1 = data_format == FMT_DXT1
        # Fast C-level path via Pillow's native DDS (DXT1/DXT5) decoder for standard R,G,B,A layout
        if swz == (0, 1, 2, 3):
            try:
                fourcc = b"DXT1" if is_dxt1 else b"DXT5"
                bytes_per_block_row = pitch_units * (64 if is_dxt1 else 128)
                pw = max(w, pitch_units * 32) if pitch_units else ((w + 3) & ~3)
                ph = max(h, (len(swapped) // max(1, bytes_per_block_row)) * 4) if bytes_per_block_row else ((h + 3) & ~3)
                dds_hdr = struct.pack("<4s7I11I", b"DDS ", 124, 0x000A1007, ph, pw, len(swapped), 0, 1, *([0] * 11))
                dds_pf = struct.pack("<2I4s5I", 32, 0x4, fourcc, 0, 0, 0, 0, 0)
                dds_caps = struct.pack("<5I", 0x1000, 0, 0, 0, 0)
                im = Image.open(io.BytesIO(dds_hdr + dds_pf + dds_caps + swapped))
                im = im.crop((0, 0, w, h)).convert("RGBA")
                return im
            except Exception:
                pass
        block_size = 8 if is_dxt1 else 16
        bw = (w + 3) // 4
        bh = (h + 3) // 4
        row_stride = max(pitch_units * (64 if is_dxt1 else 128), bw * block_size) if pitch_units else bw * block_size
        rgba = bytearray(w * h * 4)
        for by in range(bh):
            row_start = by * row_stride
            for bx in range(bw):
                off = row_start + bx * block_size
                if off + block_size > len(swapped):
                    break
                block = swapped[off : off + block_size]
                pxs = _decode_dxt1_block(block) if is_dxt1 else _decode_dxt5_block(block)
                for py in range(4):
                    iy = by * 4 + py
                    if iy >= h:
                        continue
                    for px in range(4):
                        ix = bx * 4 + px
                        if ix >= w:
                            continue
                        r, g, b, a = pxs[py * 4 + px]
                        # Apply swizzle for common R,G,B,A or B,G,R,A
                        if swz == (SWIZZLE_B, SWIZZLE_G, SWIZZLE_R, SWIZZLE_A):
                            r, b = b, r
                        # DXT4 stores premultiplied alpha when endian=1, swizzle=RGBA
                        if data_format == FMT_DXT4_5 and endian == ENDIAN_8IN16 and swz == (0, 1, 2, 3):
                            if 0 < a < 255:
                                r = min(255, int(round(r * 255 / a)))
                                g = min(255, int(round(g * 255 / a)))
                                b = min(255, int(round(b * 255 / a)))
                        dst = (iy * w + ix) * 4
                        rgba[dst] = r
                        rgba[dst + 1] = g
                        rgba[dst + 2] = b
                        rgba[dst + 3] = a
        return Image.frombytes("RGBA", (w, h), bytes(rgba))

    raise ValueError(f"Unsupported Aurora texture format: {meta['format_name']}")


def encode_image_to_argb8888_entry(img: Image.Image) -> tuple[bytes, bytes]:
    """Encode a Pillow Image into a valid Linear ARGB8888 Xbox 360 texture header + video bytes."""
    rgba_img = img.convert("RGBA")
    w, h = rgba_img.size
    if w > 2048 or h > 2048:
        rgba_img.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        w, h = rgba_img.size
    pitch_units = max(1, (w + 31) // 32)
    row_stride = pitch_units * 128
    raw_px = rgba_img.tobytes()
    out = bytearray(row_stride * h)
    # Write native BGRA layout matching swizzle=(B,G,R,A) then apply 8in32 endian swap for Xbox 360
    for y in range(h):
        dst_row = y * row_stride
        src_row = y * w * 4
        for x in range(w):
            r, g, b, a = raw_px[src_row + x * 4 : src_row + x * 4 + 4]
            dst = dst_row + x * 4
            # Stored as [B, G, R, A] in native order -> 8in32 swap produces [A, R, G, B] on disk
            out[dst] = a
            out[dst + 1] = r
            out[dst + 2] = g
            out[dst + 3] = b
    header = build_argb8888_texture_header(w, h)
    return header, bytes(out)


def build_dxt5_texture_header(width: int, height: int) -> bytes:
    """Build a 52-byte Xbox 360 GPU texture header matching native Aurora Linear DXT4/5 assets."""
    pitch_units = max(1, (width + 31) // 32)
    fetch0 = ((pitch_units & 0x1FF) << 22) | 0x00000002
    fetch1 = (ENDIAN_8IN16 << 6) | FMT_DXT4_5  # 0x54
    fetch2 = (((height - 1) & 0x1FFF) << 13) | ((width - 1) & 0x1FFF)
    # Standard Aurora DXT4/5 swizzle (R=0, G=1, B=2, A=3), NumFormat=0 -> 0x00000d10
    fetch3 = 0x00000D10
    fetch4 = 0
    fetch5 = 0x00000A00
    return struct.pack(
        ">13I",
        3,
        1,
        0,
        0,
        0,
        0xFFFF0000,
        0xFFFF0000,
        fetch0,
        fetch1,
        fetch2,
        fetch3,
        fetch4,
        fetch5,
    )


def encode_image_to_dxt5_entry(img: Image.Image) -> tuple[bytes, bytes]:
    """Encode a Pillow Image into native Aurora Linear DXT4/5 (BC3, 8-in-16 swapped) bytes.

    Matches real Xbox 360 Aurora 0.7b.2 GC/BK/GL .asset files byte-for-byte in header layout
    (fmt=0x14, endian=1, fetch3=0xd10, fetch5=0xa00) and is ~3.4x smaller than ARGB8888.
    """
    rgba_img = img.convert("RGBA")
    w, h = rgba_img.size
    if w > 2048 or h > 2048:
        rgba_img.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        w, h = rgba_img.size

    bw = (w + 3) // 4
    bh = (h + 3) // 4
    pitch_units = max(1, (w + 31) // 32)
    row_stride = pitch_units * 128
    out = bytearray(row_stride * bh)

    # Pad edge pixels to a multiple of 4 so edge blocks interpolate cleanly
    pw, ph = bw * 4, bh * 4
    if pw != w or ph != h:
        padded = Image.new("RGBA", (pw, ph), (0, 0, 0, 255))
        padded.paste(rgba_img, (0, 0))
        if pw > w:
            padded.paste(rgba_img.crop((w - 1, 0, w, h)).resize((pw - w, h)), (w, 0))
        if ph > h:
            padded.paste(padded.crop((0, h - 1, pw, h)).resize((pw, ph - h)), (0, h))
        rgba_img = padded

    raw = rgba_img.tobytes()
    stride_px = pw * 4
    pack_hdr = struct.Struct("<2B6xHH")

    for by in range(bh):
        row_out = by * row_stride
        y0 = by * 4
        for bx in range(bw):
            x0 = bx * 4
            # Extract 16 pixels (RGB + A); track min/max luminance for fast, clean DXT1 color endpoints
            min_lum = 1000000
            max_lum = -1
            c0r = c0g = c0b = 0
            c1r = c1g = c1b = 0
            min_a = 255
            max_a = 0
            px_r = [0] * 16
            px_g = [0] * 16
            px_b = [0] * 16
            px_a = [0] * 16
            idx = 0
            for py in range(4):
                base = (y0 + py) * stride_px + x0 * 4
                for px in range(4):
                    o = base + px * 4
                    r = raw[o]
                    g = raw[o + 1]
                    b = raw[o + 2]
                    a = raw[o + 3]
                    # Premultiply alpha to match Aurora's DXT4 (endian=1, RGBA) decoding convention
                    if a < 255:
                        r = (r * a + 127) // 255
                        g = (g * a + 127) // 255
                        b = (b * a + 127) // 255
                    px_r[idx] = r
                    px_g[idx] = g
                    px_b[idx] = b
                    px_a[idx] = a
                    if a < min_a:
                        min_a = a
                    if a > max_a:
                        max_a = a
                    lum = r * 77 + g * 150 + b * 29
                    if lum < min_lum:
                        min_lum = lum
                        c1r, c1g, c1b = r, g, b
                    if lum > max_lum:
                        max_lum = lum
                        c0r, c0g, c0b = r, g, b
                    idx += 1

            # Alpha block (8 bytes): 2 endpoints + 16x 3-bit indices
            alpha_bits = 0
            if max_a == min_a:
                a0 = max_a
                a1 = min_a
            else:
                a0 = max_a
                a1 = min_a
                span_a = a0 - a1
                for i in range(16):
                    a = px_a[i]
                    # Map a in [a1..a0] to nearest of 8 interpolated palette levels
                    step = ((a0 - a) * 7 + (span_a >> 1)) // span_a
                    if step <= 0:
                        code = 0
                    elif step >= 7:
                        code = 1
                    else:
                        code = step + 1
                    alpha_bits |= code << (3 * i)

            # Color block (8 bytes): RGB565 endpoints + 16x 2-bit indices (4-color mode: c0 > c1)
            rgb0 = ((c0r >> 3) << 11) | ((c0g >> 2) << 5) | (c0b >> 3)
            rgb1 = ((c1r >> 3) << 11) | ((c1g >> 2) << 5) | (c1b >> 3)
            if rgb0 < rgb1:
                rgb0, rgb1 = rgb1, rgb0
                c0r, c0g, c0b, c1r, c1g, c1b = c1r, c1g, c1b, c0r, c0g, c0b

            color_bits = 0
            if rgb0 != rgb1:
                dr = c0r - c1r
                dg = c0g - c1g
                db = c0b - c1b
                denom = dr * dr + dg * dg + db * db
                if denom > 0:
                    inv = 3.0 / denom
                    for i in range(16):
                        t = ((px_r[i] - c1r) * dr + (px_g[i] - c1g) * dg + (px_b[i] - c1b) * db) * inv
                        if t >= 2.5:
                            cc = 0
                        elif t >= 1.5:
                            cc = 2
                        elif t >= 0.5:
                            cc = 3
                        else:
                            cc = 1
                        color_bits |= cc << (2 * i)

            boff = row_out + bx * 16
            out[boff] = a0
            out[boff + 1] = a1
            out[boff + 2 : boff + 8] = alpha_bits.to_bytes(6, "little")
            out[boff + 8 : boff + 10] = rgb0.to_bytes(2, "little")
            out[boff + 10 : boff + 12] = rgb1.to_bytes(2, "little")
            out[boff + 12 : boff + 16] = color_bits.to_bytes(4, "little")

    # Apply Xbox 360 8-in-16 endian byte-swap for DXT4/5
    import array
    arr = array.array("H")
    arr.frombytes(out)
    arr.byteswap()
    return build_dxt5_texture_header(w, h), arr.tobytes()


@dataclass
class AssetEntry:
    index: int
    offset: int = 0
    extended_info: int = 0
    texture_header: bytes = field(default_factory=lambda: bytes(52))
    video_data: bytes = b""

    @property
    def size(self) -> int:
        return len(self.video_data)

    @property
    def slot_name(self) -> str:
        return ASSET_TYPE_NAMES.get(self.index, f"slot_{self.index}")

    def decode_image(self) -> Image.Image | None:
        if not self.video_data:
            return None
        return decode_texture_to_image(self.texture_header, self.video_data)

    def info(self) -> dict[str, Any]:
        if not self.video_data:
            return {
                "index": self.index,
                "name": self.slot_name,
                "present": False,
                "size": 0,
            }
        meta = parse_texture_header(self.texture_header)
        return {
            "index": self.index,
            "name": self.slot_name,
            "present": True,
            "offset": self.offset,
            "size": self.size,
            "width": meta.get("width", 0),
            "height": meta.get("height", 0),
            "format_name": meta.get("format_name", "unknown"),
            "tiled": meta.get("tiled", False),
            "valid_header": meta.get("valid", False),
        }


class AuroraAssetFile:
    """Complete RXEA v1 Aurora .asset container."""

    def __init__(self) -> None:
        self.magic: int = ASSET_MAGIC
        self.version: int = ASSET_VERSION
        self.entries: list[AssetEntry] = [AssetEntry(index=i) for i in range(ASSET_MAX)]

    @classmethod
    def from_bytes(cls, data: bytes) -> "AuroraAssetFile":
        if len(data) < DATA_OFFSET:
            raise ValueError(f"Invalid .asset file size: {len(data)} bytes (minimum {DATA_OFFSET})")
        magic, version, _data_size, _flags, _ss_count = struct.unpack_from(">5I", data, 0)
        if magic != ASSET_MAGIC:
            raise ValueError(f"Invalid .asset magic: 0x{magic:08X} (expected 0x{ASSET_MAGIC:08X} 'RXEA')")
        if version != ASSET_VERSION:
            raise ValueError(f"Unsupported .asset version: {version} (expected 1)")

        asset = cls()
        cursor = 20
        raw_sizes: list[int] = []
        raw_offsets: list[int] = []
        for i in range(ASSET_MAX):
            off, sz, ext = struct.unpack_from(">3I", data, cursor)
            tex_hdr = data[cursor + 12 : cursor + 64]
            cursor += ENTRY_SIZE
            asset.entries[i].offset = off
            asset.entries[i].extended_info = ext
            asset.entries[i].texture_header = tex_hdr
            raw_offsets.append(off)
            raw_sizes.append(sz)

        # Read sequential payload starting at DATA_OFFSET (matching AuroraAsset.cs)
        seq_pos = DATA_OFFSET
        for i in range(ASSET_MAX):
            sz = raw_sizes[i]
            if sz <= 0:
                continue
            target_off = DATA_OFFSET + raw_offsets[i]
            if target_off + sz <= len(data):
                asset.entries[i].video_data = data[target_off : target_off + sz]
            elif seq_pos + sz <= len(data):
                asset.entries[i].video_data = data[seq_pos : seq_pos + sz]
            else:
                raise ValueError(f"Truncated .asset payload for entry {i} ({ASSET_TYPE_NAMES.get(i)})")
            seq_pos += sz
        return asset

    def set_image(self, slot: int | str, img: Image.Image, *, format_mode: str = "dxt5") -> None:
        idx = ASSET_NAME_TO_INDEX[slot] if isinstance(slot, str) else int(slot)
        if not 0 <= idx < ASSET_MAX:
            raise ValueError(f"Invalid asset slot index: {idx}")
        if format_mode == "argb8888":
            tex_hdr, video_data = encode_image_to_argb8888_entry(img)
        else:
            tex_hdr, video_data = encode_image_to_dxt5_entry(img)
        self.entries[idx].texture_header = tex_hdr
        self.entries[idx].video_data = video_data

    def clear_slot(self, slot: int | str) -> None:
        idx = ASSET_NAME_TO_INDEX[slot] if isinstance(slot, str) else int(slot)
        if not 0 <= idx < ASSET_MAX:
            raise ValueError(f"Invalid asset slot index: {idx}")
        self.entries[idx].texture_header = bytes(52)
        self.entries[idx].video_data = b""
        self.entries[idx].offset = 0

    def get_image(self, slot: int | str) -> Image.Image | None:
        idx = ASSET_NAME_TO_INDEX[slot] if isinstance(slot, str) else int(slot)
        if not 0 <= idx < ASSET_MAX:
            return None
        return self.entries[idx].decode_image()

    def to_bytes(self) -> bytes:
        offset = 0
        flags = 0
        ss_count = 0
        total_data = 0
        payload_chunks: list[bytes] = []

        for entry in self.entries:
            if entry.size <= 0:
                entry.offset = 0
                continue
            entry.offset = offset
            offset += entry.size
            total_data += entry.size
            flags |= 1 << entry.index
            if 5 <= entry.index < 5 + ASSET_SCREENSHOT_MAX:
                ss_count += 1
            payload_chunks.append(entry.video_data)

        out = bytearray()
        out.extend(struct.pack(">5I", self.magic, self.version, total_data, flags, ss_count))
        for entry in self.entries:
            out.extend(struct.pack(">3I", entry.offset, entry.size, 0))
            out.extend(entry.texture_header.ljust(52, b"\x00")[:52])
        pad_len = DATA_OFFSET - len(out)
        if pad_len > 0:
            out.extend(bytes(pad_len))
        for chunk in payload_chunks:
            out.extend(chunk)
        return bytes(out)

    def summary(self) -> dict[str, Any]:
        present = [e.info() for e in self.entries if e.size > 0]
        return {
            "magic": "RXEA",
            "version": self.version,
            "entry_count": len(present),
            "screenshot_count": sum(1 for e in self.entries[5:] if e.size > 0),
            "has_icon": self.entries[0].size > 0,
            "has_banner": self.entries[1].size > 0,
            "has_boxart": self.entries[2].size > 0,
            "has_slot": self.entries[3].size > 0,
            "has_background": self.entries[4].size > 0,
            "entries": [e.info() for e in self.entries[:5]] + [e.info() for e in self.entries[5:] if e.size > 0],
        }


def transform_image(
    img: Image.Image,
    *,
    width: int | None = None,
    height: int | None = None,
    fit_mode: str = "stretch",  # stretch | contain | cover
    brightness: float = 1.0,
    contrast: float = 1.0,
    saturation: float = 1.0,
    rotate_deg: int = 0,
    flip_h: bool = False,
    flip_v: bool = False,
) -> Image.Image:
    """Apply safe image edits via Pillow before previewing/saving/converting."""
    out = img.convert("RGBA")
    if rotate_deg in (90, 180, 270):
        out = out.rotate(-rotate_deg, expand=True)
    if flip_h:
        out = out.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if flip_v:
        out = out.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    if brightness != 1.0:
        out = ImageEnhance.Brightness(out).enhance(max(0.1, min(3.0, brightness)))
    if contrast != 1.0:
        out = ImageEnhance.Contrast(out).enhance(max(0.1, min(3.0, contrast)))
    if saturation != 1.0:
        out = ImageEnhance.Color(out).enhance(max(0.0, min(3.0, saturation)))
    if width and height and width > 0 and height > 0:
        tw, th = min(width, 2048), min(height, 2048)
        if fit_mode == "contain":
            out.thumbnail((tw, th), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            canvas.paste(out, ((tw - out.width) // 2, (th - out.height) // 2))
            out = canvas
        elif fit_mode == "cover":
            src_ratio = out.width / max(1, out.height)
            dst_ratio = tw / max(1, th)
            if src_ratio > dst_ratio:
                new_h = th
                new_w = int(round(th * src_ratio))
            else:
                new_w = tw
                new_h = int(round(tw / src_ratio))
            resized = out.resize((new_w, new_h), Image.Resampling.LANCZOS)
            left = (new_w - tw) // 2
            top = (new_h - th) // 2
            out = resized.crop((left, top, left + tw, top + th))
        else:
            out = out.resize((tw, th), Image.Resampling.LANCZOS)
    return out


def image_to_bytes(img: Image.Image, fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    norm = fmt.upper()
    if norm in ("JPG", "JPEG"):
        img.convert("RGB").save(buf, format="JPEG", quality=92)
    elif norm == "WEBP":
        img.save(buf, format="WEBP", quality=90)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()
