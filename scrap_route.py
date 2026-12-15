#!/usr/bin/env python3
"""Plan a near-optimal route through every non-empty Mad Max scrap pickup.

The planner reads the active save's economy roster, extracts the authoritative
world positions from the installed game archives, and writes every remaining
scrap location in visiting order to CSV.  It never modifies the save or game.
"""
import argparse
import csv
import math
import os
import struct
import sys
import zlib
import uuid

KEY = bytes.fromhex(
    "ead5bad5eed5abeeba57abaaabbaabee"
    "ba75aa57aed5abeaba75ae75ab ab5dd5".replace(" ", "")
)
PAYLOAD_START = 0xF0
MAGIC = 0x33116F7F
M32 = 0xFFFFFFFF


def xor(data):
    return bytes(byte ^ KEY[index % len(KEY)] for index, byte in enumerate(data))


def load_save(path):
    with open(path, "rb") as source:
        decoded = xor(source.read())
    if len(decoded) < PAYLOAD_START or struct.unpack_from("<I", decoded, 4)[0] != MAGIC:
        raise ValueError(f"{path}: not a Mad Max save")
    payload_end = struct.unpack_from("<Q", decoded, 0x10)[0]
    if not PAYLOAD_START <= payload_end <= len(decoded):
        raise ValueError(f"{path}: invalid payload extent")
    return decoded, decoded[PAYLOAD_START:payload_end]


def player_position(payload):
    # The transform begins at payload+0x28. Matrix translation is elements 12..14.
    values = struct.unpack_from("<16f", payload, 0x28)
    return values[12], values[13], values[14]


def records_end(payload):
    offset = 0x20
    end = offset
    while offset + 8 <= len(payload):
        _, size = struct.unpack_from("<II", payload, offset)
        if size > 4096 or size > len(payload) - offset - 8:
            break
        end = offset + 8 + size
        offset = end
    if end == 0x20:
        raise ValueError("save has no readable record stream")
    return end


def roster(payload):
    section = payload[records_end(payload):]
    tables = []
    occupied_until = 0
    for offset in range(0, len(section) - 28):
        if offset < occupied_until:
            continue
        fields = struct.unpack_from("<7I", section, offset)
        _, _, _, constant, count, one, byte_count = fields
        if constant != 4 or one != 1 or not count or not byte_count:
            continue
        if byte_count > len(section) - offset - 28 or byte_count % count:
            continue
        entry_size = byte_count // count
        if entry_size not in (4, 8, 12, 16, 20, 24, 28, 32, 48, 64):
            continue
        entries = [
            section[offset + 28 + index * entry_size:offset + 28 + (index + 1) * entry_size]
            for index in range(count)
        ]
        tables.append((entry_size, entries))
        occupied_until = offset + 28 + byte_count
    candidates = [entries for entry_size, entries in tables if entry_size == 24]
    if not candidates:
        raise ValueError("save has no 24-byte economy roster")
    return max(candidates, key=len)


# Avalanche uses Bob Jenkins lookup3/hashlittle2's c word for archive names.
def rot(value, shift):
    return ((value << shift) | (value >> (32 - shift))) & M32


def mix(a, b, c):
    a = (a - c) & M32; a ^= rot(c, 4); c = (c + b) & M32
    b = (b - a) & M32; b ^= rot(a, 6); a = (a + c) & M32
    c = (c - b) & M32; c ^= rot(b, 8); b = (b + a) & M32
    a = (a - c) & M32; a ^= rot(c, 16); c = (c + b) & M32
    b = (b - a) & M32; b ^= rot(a, 19); a = (a + c) & M32
    c = (c - b) & M32; c ^= rot(b, 4); b = (b + a) & M32
    return a, b, c


def final(a, b, c):
    c ^= b; c = (c - rot(b, 14)) & M32
    a ^= c; a = (a - rot(c, 11)) & M32
    b ^= a; b = (b - rot(a, 25)) & M32
    c ^= b; c = (c - rot(b, 16)) & M32
    a ^= c; a = (a - rot(c, 4)) & M32
    b ^= a; b = (b - rot(a, 14)) & M32
    c ^= b; c = (c - rot(b, 24)) & M32
    return a, b, c


def jenkins(data):
    a = b = c = (0xDEADBEEF + len(data)) & M32
    offset = 0
    remaining = len(data)
    while remaining > 12:
        a = (a + int.from_bytes(data[offset:offset + 4], "little")) & M32
        b = (b + int.from_bytes(data[offset + 4:offset + 8], "little")) & M32
        c = (c + int.from_bytes(data[offset + 8:offset + 12], "little")) & M32
        a, b, c = mix(a, b, c)
        offset += 12
        remaining -= 12
    if not remaining:
        return c
    tail = data[offset:] + b"\0" * (12 - remaining)
    a = (a + int.from_bytes(tail[:4], "little")) & M32
    b = (b + int.from_bytes(tail[4:8], "little")) & M32
    c = (c + int.from_bytes(tail[8:12], "little")) & M32
    return final(a, b, c)[2]


def archive_index(directory):
    index = {}
    for filename in sorted(os.listdir(directory)):
        if not filename.endswith(".tab"):
            continue
        arc_path = os.path.join(directory, filename[:-4] + ".arc")
        if not os.path.isfile(arc_path):
            continue
        with open(os.path.join(directory, filename), "rb") as source:
            tab = source.read()
        _, chunk_lists = struct.unpack_from("<II", tab, 0)
        offset = 8
        chunks = {}
        for _ in range(chunk_lists):
            name_hash, chunk_count = struct.unpack_from("<II", tab, offset)
            offset += 8
            chunks[name_hash] = [struct.unpack_from("<II", tab, offset + 8 * item)
                                 for item in range(chunk_count)]
            offset += 8 * chunk_count
        while offset + 16 <= len(tab):
            name_hash, data_offset, compressed_size, uncompressed_size = struct.unpack_from("<IIII", tab, offset)
            index[name_hash] = (arc_path, data_offset, compressed_size, uncompressed_size, chunks.get(name_hash))
            offset += 16
    return index


def extract(index, name):
    item = index.get(jenkins(name.encode("ascii")))
    if item is None:
        raise ValueError(f"game archive does not contain {name}")
    arc_path, offset, compressed_size, uncompressed_size, chunks = item
    with open(arc_path, "rb") as source:
        source.seek(offset)
        raw = source.read(compressed_size)
    if compressed_size == uncompressed_size and not chunks:
        return raw
    if not chunks:
        return zlib.decompress(raw, -15, uncompressed_size)
    output = bytearray(uncompressed_size)
    for index, (uncompressed_offset, compressed_offset) in enumerate(chunks):
        next_offset = chunks[index + 1][0] if index + 1 < len(chunks) else uncompressed_size
        output[uncompressed_offset:next_offset] = zlib.decompress(
            raw[compressed_offset:], -15, next_offset - uncompressed_offset
        )
    return bytes(output)


STRUCTURE, ARRAY, INLINE_ARRAY, ENUM = 1, 3, 4, 8
PRIMITIVES = {}
for primitive, size in (("uint8", 1), ("uint16", 2), ("uint32", 4), ("uint64", 8),
                        ("int8", 1), ("int16", 2), ("int32", 4), ("int64", 8),
                        ("float", 4), ("double", 8)):
    PRIMITIVES[jenkins(f"{primitive}0{size}{size}".encode())] = (primitive, size)


def primitive_value(data, type_hash, offset):
    name, size = PRIMITIVES[type_hash]
    formats = {
        ("uint8", 1): "<B", ("uint16", 2): "<H", ("uint32", 4): "<I", ("uint64", 8): "<Q",
        ("int8", 1): "<b", ("int16", 2): "<h", ("int32", 4): "<i", ("int64", 8): "<q",
        ("float", 4): "<f", ("double", 8): "<d",
    }
    return struct.unpack_from(formats[(name, size)], data, offset)[0]


class Adf:
    def __init__(self, data):
        if struct.unpack_from("<I", data, 0)[0] != 0x41444620:
            raise ValueError("not an ADF file")
        self.data = data
        fields = struct.unpack_from("<10I", data, 4)
        version, self.ninst, self.oinst, self.ntype, self.otype, _, _, self.nname, self.oname, _ = fields
        if version != 4:
            raise ValueError(f"unsupported ADF version {version}")
        self.names = self.read_names()
        self.types = self.read_types()
        self.instances = self.read_instances()

    def read_names(self):
        if not self.nname:
            return []
        offset = self.oname
        lengths = self.data[offset:offset + self.nname]
        offset += self.nname
        names = []
        for length in lengths:
            names.append(self.data[offset:offset + length].decode("latin1"))
            offset += length + 1
        return names

    def name(self, index):
        return self.names[index] if 0 <= index < len(self.names) else f"<{index}>"

    def read_types(self):
        result = {}
        offset = self.otype
        for _ in range(self.ntype):
            kind, size, _, name_hash = struct.unpack_from("<IIII", self.data, offset)
            name_index = struct.unpack_from("<q", self.data, offset + 16)[0]
            _, element_type, element_length = struct.unpack_from("<III", self.data, offset + 24)
            offset += 36
            count = struct.unpack_from("<I", self.data, offset)[0]
            offset += 4
            entry = {"kind": kind, "size": size, "name": self.name(name_index), "element": element_type,
                     "length": element_length, "members": []}
            if kind == STRUCTURE:
                for _ in range(count):
                    member_name = struct.unpack_from("<q", self.data, offset)[0]
                    member_type, _, member_offset, _, _, _ = struct.unpack_from("<IIIIII", self.data, offset + 8)
                    entry["members"].append((self.name(member_name), member_type, member_offset))
                    offset += 32
            elif kind == ENUM:
                for _ in range(count):
                    member_name = struct.unpack_from("<q", self.data, offset)[0]
                    value = struct.unpack_from("<i", self.data, offset + 8)[0]
                    entry["members"].append((self.name(member_name), value))
                    offset += 12
            elif count:
                raise ValueError(f"unhandled ADF type {entry['name']}")
            result[name_hash] = entry
        return result

    def read_instances(self):
        instances = []
        offset = self.oinst
        for _ in range(self.ninst):
            _, type_hash, data_offset, size = struct.unpack_from("<IIII", self.data, offset)
            name_index = struct.unpack_from("<q", self.data, offset + 16)[0]
            instances.append((self.name(name_index), type_hash, data_offset, size))
            offset += 24
        return instances

    def decode(self, instance):
        _, type_hash, data_offset, size = instance
        data = self.data[data_offset:data_offset + size]

        def walk(current_type, offset, depth=0):
            if depth > 32:
                raise ValueError("ADF nesting limit exceeded")
            if current_type in PRIMITIVES:
                return primitive_value(data, current_type, offset)
            item = self.types.get(current_type)
            if item is None:
                raise ValueError(f"unknown ADF type {current_type:08X}")
            if item["kind"] == STRUCTURE:
                return {name: walk(member_type, offset + member_offset, depth + 1)
                        for name, member_type, member_offset in item["members"]}
            if item["kind"] in (ARRAY, INLINE_ARRAY):
                element = item["element"]
                element_size = PRIMITIVES[element][1] if element in PRIMITIVES else self.types[element]["size"]
                if item["kind"] == ARRAY:
                    array_offset, count = struct.unpack_from("<qq", data, offset)
                else:
                    array_offset, count = offset, item["length"]
                return [walk(element, array_offset + number * element_size, depth + 1) for number in range(count)]
            if item["kind"] == ENUM:
                return int.from_bytes(data[offset:offset + (item["size"] or 4)], "little")
            raise ValueError(f"unhandled ADF type kind {item['kind']}")

        return walk(type_hash, 0)


def economy_data(game_dir):
    name = "economyresources.economyresourcesc"
    data = None
    for folder in ("patch_win64", "archives_win64"):
        directory = os.path.join(game_dir, folder)
        if not os.path.isdir(directory):
            continue
        try:
            data = extract(archive_index(directory), name)
            break
        except ValueError:
            continue
    if data is None:
        raise ValueError("could not locate economyresources.economyresourcesc in the game archives")
    adf = Adf(data)
    instances = {instance[0]: instance for instance in adf.instances}
    profiles = adf.decode(instances["profiles"])["EconomyProfiles"]
    resources = adf.decode(instances["resource_table"])
    positions = adf.decode(instances["positions"])["EconomyPositions"]
    return profiles, resources["EconomyResources"], resources["SpawnedStartIndex"], positions


def distance(a, b):
    return math.hypot(a["x"] - b["x"], a["z"] - b["z"])


def nearest_neighbor(start, points):
    route = []
    current = start
    pending = set(range(len(points)))
    while pending:
        index = min(pending, key=lambda candidate: (distance(current, points[candidate]), points[candidate]["id"]))
        route.append(index)
        pending.remove(index)
        current = points[index]
    return route


def two_opt(start, route, points, passes):
    # Open-path 2-opt: reverse a segment only when its two outside edges improve.
    for _ in range(passes):
        improved = False
        for left in range(len(route) - 1):
            before = start if left == 0 else points[route[left - 1]]
            first = points[route[left]]
            for right in range(left + 1, len(route)):
                last = points[route[right]]
                after = points[route[right + 1]] if right + 1 < len(route) else None
                old_cost = distance(before, first) + (distance(last, after) if after else 0.0)
                new_cost = distance(before, last) + (distance(first, after) if after else 0.0)
                if new_cost + 1e-6 < old_cost:
                    route[left:right + 1] = reversed(route[left:right + 1])
                    improved = True
        if not improved:
            break
    return route

def plan_route(game_dir, save, two_opt_passes=3, economy=None, itinerary=None):
    _, payload = load_save(save)
    player_x, player_y, player_z = player_position(payload)
    saved_rows = roster(payload)
    profiles, resources, saved_count, positions = economy or economy_data(game_dir)
    if saved_count != len(saved_rows):
        raise ValueError(f"save roster has {len(saved_rows)} rows; game data expects {saved_count}")
    if len(resources) < saved_count or len(positions) < saved_count:
        raise ValueError("game economy table is shorter than the save roster")

    points = []
    for index, entry in enumerate(saved_rows):
        object_id, profile_index = struct.unpack_from("<QB", entry, 0)
        amount = struct.unpack_from("<f", entry, 12)[0]
        profile = profiles[profile_index]
        if profile["Type"] != 3 or amount <= 1e-6:
            continue
        position = positions[index]["Position"]
        points.append({"index": index, "id": object_id, "amount": amount,
                       "uuid": str(uuid.uuid5(uuid.NAMESPACE_URL, f"mad-max-scrap:{object_id:016x}")),
                       "x": position[0], "y": position[1], "z": position[2]})

    start = {"x": player_x, "y": player_y, "z": player_z}
    if not points:
        return start, [], 0.0
    if itinerary is None:
        route = two_opt(start, nearest_neighbor(start, points), points, two_opt_passes)
        ranks = {points[index]["uuid"]: order for order, index in enumerate(route, 1)}
    else:
        # A collection changes membership, never the existing itinerary.
        ranks = {waypoint_uuid: order for order, waypoint_uuid in enumerate(itinerary, 1)}
        for point in points:
            if point["uuid"] not in ranks:
                ranks[point["uuid"]] = len(ranks) + 1
        route = sorted(range(len(points)), key=lambda index: ranks[points[index]["uuid"]])
    rows = []
    total = 0.0
    previous = start
    for point_index in route:
        point = points[point_index]
        leg = distance(previous, point)
        total += leg
        rows.append({"order": ranks[point["uuid"]], "roster_index": point["index"], "object_id": point["id"],
                     "uuid": point["uuid"],
                     "scrap": point["amount"], "x": point["x"], "y": point["y"], "z": point["z"],
                     "leg_distance": leg, "cumulative_distance": total})
        previous = point
    return start, rows, total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_dir", help="directory containing MadMax.exe")
    parser.add_argument("save", help="GameSaveNN.sav to inspect")
    parser.add_argument("--out", default="scrap-route.csv", help="CSV destination (default: scrap-route.csv)")
    parser.add_argument("--two-opt-passes", type=int, default=3, help="2-opt improvement passes (default: 3)")
    args = parser.parse_args()
    if args.two_opt_passes < 0:
        parser.error("--two-opt-passes must be non-negative")

    start, rows, total = plan_route(args.game_dir, args.save, args.two_opt_passes)
    if not rows:
        print("No non-empty scrap pickups remain in this save.")
        return

    with open(args.out, "w", newline="", encoding="utf-8") as destination:
        writer = csv.DictWriter(destination, fieldnames=(
            "order", "roster_index", "object_id", "uuid", "scrap", "x", "y", "z", "leg_distance", "cumulative_distance"
        ))
        writer.writeheader()
        for row in rows:
            writer.writerow({"order": row["order"], "roster_index": row["roster_index"], "object_id": row["object_id"],
                             "uuid": row["uuid"], "scrap": f"{row['scrap']:.3f}", "x": f"{row['x']:.3f}",
                             "y": f"{row['y']:.3f}", "z": f"{row['z']:.3f}",
                             "leg_distance": f"{row['leg_distance']:.3f}",
                             "cumulative_distance": f"{row['cumulative_distance']:.3f}"})
    print(f"Player position: {start['x']:.1f}, {start['y']:.1f}, {start['z']:.1f}")
    print(f"Remaining scrap pickups: {len(rows)}")
    print(f"Open route length (XZ straight-line heuristic): {total:.1f}")
    print(f"Route written to: {args.out}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, struct.error, zlib.error) as error:
        raise SystemExit(f"error: {error}")
