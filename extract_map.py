#!/usr/bin/env python3
"""Decode Mad Max's DXT1 world-map textures to browser PNGs."""
import argparse
import struct
import zlib
import re
from pathlib import Path


def rgb565(value):
    return ((value >> 11) * 255 // 31, ((value >> 5) & 63) * 255 // 63, (value & 31) * 255 // 31)


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)


def decode_dds(source, destination):
    data = source.read_bytes()
    fourcc = data[84:88]
    if data[:4] != b"DDS " or fourcc not in (b"DXT1", b"DXT5"):
        raise ValueError(f"{source}: expected DDS DXT1 or DXT5 texture")
    height, width = struct.unpack_from("<II", data, 12)
    blocks_per_row = (width + 3) // 4
    block_size = 8 if fourcc == b"DXT1" else 16
    payload = memoryview(data)[128:]
    expected = blocks_per_row * ((height + 3) // 4) * block_size
    if len(payload) < expected:
        raise ValueError(f"{source}: truncated {fourcc.decode()} payload")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("wb") as output:
        output.write(b"\x89PNG\r\n\x1a\n")
        output.write(png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)))
        compressor = zlib.compressobj(9)
        for y in range(height):
            row = bytearray(1 + width * 4)
            row[0] = 0
            block_y = y // 4
            pixel_y = y % 4
            for block_x in range(blocks_per_row):
                offset = (block_y * blocks_per_row + block_x) * block_size
                if fourcc == b"DXT5":
                    alpha0, alpha1 = payload[offset], payload[offset + 1]
                    alphas = [alpha0, alpha1]
                    if alpha0 > alpha1:
                        alphas += [((7 - i) * alpha0 + i * alpha1) // 7 for i in range(1, 7)]
                    else:
                        alphas += [((5 - i) * alpha0 + i * alpha1) // 5 for i in range(1, 5)] + [0, 255]
                    alpha_bits = int.from_bytes(payload[offset + 2:offset + 8], "little")
                    color_offset = offset + 8
                else:
                    alphas = [255, 255, 255, 0]
                    alpha_bits = 0
                    color_offset = offset
                first, second, bits = struct.unpack_from("<HHI", payload, color_offset)
                colors = [rgb565(first), rgb565(second)]
                if fourcc == b"DXT1" and first <= second:
                    colors += [tuple((colors[0][channel] + colors[1][channel]) // 2 for channel in range(3)), (0, 0, 0)]
                else:
                    colors += [tuple((2 * colors[0][channel] + colors[1][channel]) // 3 for channel in range(3)),
                               tuple((colors[0][channel] + 2 * colors[1][channel]) // 3 for channel in range(3))]
                for pixel_x in range(4):
                    x = block_x * 4 + pixel_x
                    if x >= width:
                        break
                    pixel = pixel_y * 4 + pixel_x
                    color_index = (bits >> (2 * pixel)) & 3
                    alpha_index = (alpha_bits >> (3 * pixel)) & 7 if fourcc == b"DXT5" else color_index
                    base = 1 + x * 4
                    row[base:base + 3] = bytes(colors[color_index])
                    row[base + 3] = alphas[alpha_index]
            compressed = compressor.compress(row)
            if compressed:
                output.write(png_chunk(b"IDAT", compressed))
        output.write(png_chunk(b"IDAT", compressor.flush()))
        output.write(png_chunk(b"IEND", b""))
    return width, height

def dxt1_pixel(data, x, y):
    width = struct.unpack_from("<I", data, 16)[0]
    payload = memoryview(data)[128:]
    offset = ((y // 4) * ((width + 3) // 4) + x // 4) * 8
    first, second, bits = struct.unpack_from("<HHI", payload, offset)
    first_rgb, second_rgb = rgb565(first), rgb565(second)
    index = (bits >> (2 * ((y % 4) * 4 + x % 4))) & 3
    if index == 0:
        return first_rgb
    if index == 1:
        return second_rgb
    if index == 2:
        return tuple((2 * first_rgb[channel] + second_rgb[channel]) // 3 for channel in range(3))
    return tuple((first_rgb[channel] + 2 * second_rgb[channel]) // 3 for channel in range(3))


def build_terrain_map(source_dir, destination, sample=8):
    tiles = {}
    for source in source_dir.glob("map_terrain_*x*.ddsc"):
        match = re.fullmatch(r"map_terrain_(\d+)x(\d+)\.ddsc", source.name)
        if match is None:
            continue
        tiles[tuple(map(int, match.groups()))] = source.read_bytes()
    if len(tiles) != 1024:
        raise ValueError(f"{source_dir}: expected 1024 terrain tiles, found {len(tiles)}")

    tile_size = 512
    grid_size = 32
    output_size = grid_size * tile_size // sample
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("wb") as output:
        output.write(b"\x89PNG\r\n\x1a\n")
        output.write(png_chunk(b"IHDR", struct.pack(">IIBBBBB", output_size, output_size, 8, 2, 0, 0, 0)))
        compressor = zlib.compressobj(9)
        for tile_y in range(grid_size):
            for local_y in range(0, tile_size, sample):
                row = bytearray(b"\0")
                for tile_x in range(grid_size):
                    tile = tiles[tile_x, tile_y]
                    for local_x in range(0, tile_size, sample):
                        row.extend(dxt1_pixel(tile, local_x + sample // 2, local_y + sample // 2))
                compressed = compressor.compress(row)
                if compressed:
                    output.write(png_chunk(b"IDAT", compressed))
        output.write(png_chunk(b"IDAT", compressor.flush()))
        output.write(png_chunk(b"IEND", b""))
    return output_size, output_size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path)
    parser.add_argument("destination_dir", type=Path)
    parser.add_argument("--terrain-dir", type=Path)
    parser.add_argument("--sample", type=int, default=8)
    parser.add_argument("--gui-layers", action="store_true")
    args = parser.parse_args()
    if args.terrain_dir is not None:
        width, height = build_terrain_map(args.terrain_dir, args.destination_dir / "map_terrain.png", args.sample)
        print(f"map_terrain.png: {width}x{height}")
    if args.gui_layers:
        for source in sorted(args.source_dir.parent.glob("a00_gui_map_*_dif.ddsc")):
            width, height = decode_dds(source, args.destination_dir / f"{source.stem}.png")
            print(f"{source.name}: {width}x{height}")


if __name__ == "__main__":
    main()
