#!/usr/bin/env python3
"""Install magenta GPS textures, leaving normal and convoy roads unchanged.

Usage: python3 build_gps_textures.py GAME_DIR [--output DROPZONE_DIR]
The game reads these loose dropzone overrides at startup. Restart Mad Max after
installation. Only BC3 green color endpoints change; alpha, black outlines,
indices, dimensions and every mip level are preserved. Existing unrelated
texture overrides are never overwritten.
"""

import argparse
import hashlib
import struct
from pathlib import Path

from game_text import load_asset

TEXTURES = (
    ("hud_base.bl", "textures/a00/gui/minimap/roads/a00_gui_minimap_gps_road_alpha_dif.ddsc",
     "68ece5b963e9bff78f1584af20cbbb0fc36cd50c4faa2c94199efa1fa9d86aa4"),
    ("map.bl", "textures/a00/gui/map/mips/a00_gui_map_gps_road_alpha_dif.ddsc",
     "a084deb2e17bac4e162387b4e6223af6f8fc88372149256515f661cb5a223fef"),
)


def bundle_member(data, name):
    if len(data) < 16 or struct.unpack_from("<I4sI", data) != (4, b"SARC", 2):
        raise ValueError("Unsupported SARC texture bundle")
    end = 16 + struct.unpack_from("<I", data, 12)[0]
    if end > len(data):
        raise ValueError("Truncated SARC directory")
    cursor = 16
    matches = []
    while cursor < end:
        if cursor + 4 > end:
            raise ValueError("Truncated SARC entry")
        length = struct.unpack_from("<I", data, cursor)[0]
        cursor += 4
        if not length or cursor + length + 8 > end:
            raise ValueError("Invalid SARC filename length")
        member_name = data[cursor:cursor + length].split(b"\0", 1)[0].decode("utf-8")
        cursor += length
        offset, size = struct.unpack_from("<II", data, cursor)
        cursor += 8
        if offset < end or offset + size > len(data):
            raise ValueError("Invalid SARC member range")
        if member_name == name:
            matches.append(data[offset:offset + size])
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one bundled texture: {name}")
    return matches[0]


def magenta_dds(data):
    if len(data) < 128 or data[:4] != b"DDS " or data[84:88] != b"DXT5":
        raise ValueError("Expected a BC3/DXT5 DDS texture")
    height, width = struct.unpack_from("<II", data, 12)
    mips = max(1, struct.unpack_from("<I", data, 28)[0])
    if not width or not height or mips > max(width, height).bit_length():
        raise ValueError("Invalid DDS dimensions or mip count")
    blocks = 0
    for level in range(mips):
        blocks += ((max(1, width >> level) + 3) // 4) * ((max(1, height >> level) + 3) // 4)
    if 128 + blocks * 16 != len(data):
        raise ValueError("DDS mip payload size mismatch")
    result = bytearray(data)
    changed = 0
    for offset in range(128, len(data), 16):
        for field in (offset + 8, offset + 10):
            color = struct.unpack_from("<H", data, field)[0]
            red = ((color >> 11) & 31) * 255 // 31
            green = ((color >> 5) & 63) * 255 // 63
            blue = (color & 31) * 255 // 31
            if green >= 32 and green > red and green > blue:
                struct.pack_into("<H", result, field, 0xF81F)
                changed += 1
    if not changed:
        raise ValueError("Expected green GPS texture endpoints")
    return bytes(result), changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_dir", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = args.output or args.game_dir / "dropzone"
    prepared = []
    for bundle, name, digest in TEXTURES:
        original = bundle_member(load_asset(args.game_dir, bundle), name)
        if hashlib.sha256(original).hexdigest() != digest:
            raise ValueError(f"Unsupported GPS texture version: {name}")
        result, changed = magenta_dds(original)
        destination = root / name
        if destination.exists() and destination.read_bytes() != result:
            raise ValueError(f"Refusing to overwrite an existing texture override: {destination}")
        prepared.append((destination, result, changed))
    for destination, result, changed in prepared:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            with destination.open("xb") as stream:
                stream.write(result)
        print(f"{destination}: {len(result)} bytes, {changed} green endpoints changed to #FF00FF")


if __name__ == "__main__":
    main()
