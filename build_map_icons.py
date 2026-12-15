#!/usr/bin/env python3
"""Extract Mad Max's native map atlas and source-bound UI type inventory."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import struct
import tempfile

from extract_map import decode_dds
from game_text import load_asset, load_strings
from scrap_route import Adf, jenkins


ATLAS_NAME = "a00_gui_icons_icons_alpha_dif.ddsc"
ATLAS_RESOURCE = "textures/a00/gui/icons/" + ATLAS_NAME
DEATH_RUN_LABEL = 0x27327892
UNDERDUNE_LABEL = 0xD11B663A


def _name(value):
    return bytes(value).rstrip(b"\0").decode("utf-8")


def _modules(data):
    """The GUI presentation contains self-describing, nested ADF XVM modules."""
    result = {}
    for match in re.finditer(rb" FDA\x04\x00\x00\x00", data):
        offset = match.start()
        if offset == 0:
            continue
        size = struct.unpack_from("<I", data, offset + 40)[0]
        if size < 80 or offset + size > len(data):
            raise ValueError(f"Invalid embedded ADF at {offset:#x}")
        adf = Adf(data[offset:offset + size])
        instances = [entry for entry in adf.instances if entry[0] == "module"]
        if not instances:
            continue
        module = adf.decode(instances[0])
        name = _name(module["Name"])
        if name in result:
            raise ValueError(f"Duplicate embedded module {name}")
        result[name] = (offset, module)
    return result


def _function(module, name):
    return next(item for item in module["Functions"] if _name(item["Name"]) == name)


def _constant(module, index):
    constant = module["Constants"][index]
    if constant["Type"] == 196608:
        return struct.unpack("<f", struct.pack("<I", constant["Value"]))[0]
    if constant["Type"] == 262148:
        # Hash literals are four big-endian bytes, not necessarily printable text.
        # A text decompiler mistakes hash 58366920 for the string "X6i ".
        return struct.unpack_from(">I", bytes(module["StringBuffer"]), constant["Value"])[0]
    raise ValueError(f"Unsupported literal type {constant['Type']}")


def _literal_return(module):
    """Read only the constant-return bytecode forms used by the shipped tables."""
    words = _function(module, "get")["Instructions"]
    values = []
    cursor = 0
    while cursor < len(words) and words[cursor] & 31 == 19:
        values.append(_constant(module, words[cursor] >> 5))
        cursor += 1
    suffix = words[cursor:]
    if len(values) == 1 and suffix == [58]:
        return values[0]
    if suffix and suffix[0] & 31 == 8 and suffix[0] >> 5 == len(values):
        if suffix[1:] in ([58], [28, 22, 58]):
            return values
    raise ValueError(f"Unsupported literal-return bytecode in {_name(module['Name'])}")


def _predicate_types(module, name):
    """Extract the explicit type equalities from the native UI family predicate."""
    words = _function(module, name)["Instructions"]
    result = []
    cursor = 0
    while cursor + 2 < len(words):
        if words[cursor] != 22 or words[cursor + 1] & 31 != 19 or words[cursor + 2] != 10:
            break
        value = _constant(module, words[cursor + 1] >> 5)
        if not isinstance(value, float) or not value.is_integer():
            raise ValueError(f"Non-integral type in {name}")
        result.append(int(value))
        cursor += 3
        if len(result) > 1:
            if words[cursor] != 2:
                raise ValueError(f"Expected OR in {name}")
            cursor += 1
    if not result or len(words[cursor:]) != 6 or words[cursor + 1:cursor + 3] != [52, 58]:
        raise ValueError(f"Unsupported native type predicate {name}")
    return result


def _crop_atlas(data, count, output):
    """Crop block-aligned DDS cells, reusing the existing DXT decoder unchanged."""
    if data[:4] != b"DDS " or data[84:88] not in (b"DXT1", b"DXT5"):
        raise ValueError("Expected the native DXT1/DXT5 map atlas")
    height, width = struct.unpack_from("<II", data, 12)
    if width % count or height % 4 or (width // count) % 4:
        raise ValueError("Map atlas cells are not whole DXT blocks")
    cell_width = width // count
    block_size = 8 if data[84:88] == b"DXT1" else 16
    row_bytes = (width // 4) * block_size
    cell_row_bytes = (cell_width // 4) * block_size
    cell_bytes = cell_row_bytes * (height // 4)
    if len(data) < 128 + row_bytes * (height // 4):
        raise ValueError("Truncated native map atlas")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="madmax-icons-") as temporary:
        source = Path(temporary) / "atlas.dds"
        source.write_bytes(data)
        decode_dds(source, output / "atlas.png")
        header = bytearray(data[:128])
        struct.pack_into("<III", header, 12, height, cell_width, cell_bytes)
        struct.pack_into("<I", header, 28, 1)
        source = Path(temporary) / "cell.dds"
        for number in range(count):
            cell = bytearray(header)
            for row in range(height // 4):
                start = 128 + row * row_bytes + number * cell_row_bytes
                cell.extend(data[start:start + cell_row_bytes])
            source.write_bytes(cell)
            decode_dds(source, output / f"type-{number + 1:02d}.png")
    return width, height, cell_width


def build(game_dir, output, asset_url="/assets/icons"):
    game_dir = str(Path(game_dir).resolve())
    output = Path(output)
    ui = load_asset(game_dir, "map.guixc")
    atlas = load_asset(game_dir, ATLAS_NAME)
    mapicons = load_asset(game_dir, "mapicons.mapiconsc")
    strings = load_strings(game_dir)
    modules = _modules(ui)
    labels = _literal_return(modules["map_icon_descriptions"][1])
    atlas_count = int(_literal_return(modules["amount_of_map_icons_in_texture"][1]))
    legend_indices = [int(value) for value in _literal_return(modules["map_legend_list"][1])]
    layer = modules["layer_2d"][1]
    death_runs = _predicate_types(layer, "icon_type_is_death_run_icon")
    camps = _predicate_types(layer, "icon_type_is_camp_icon")
    tooltip = _function(layer, "set_icon_detailed_info")
    tooltip_hashes = {
        _constant(layer, word >> 5)
        for word in tooltip["Instructions"]
        if word & 31 == 19 and layer["Constants"][word >> 5]["Type"] == 262148
    }
    if DEATH_RUN_LABEL not in tooltip_hashes or UNDERDUNE_LABEL not in tooltip_hashes:
        raise ValueError("Native tooltip overrides changed; inspect the new UI bytecode")
    resource_hash = jenkins(ATLAS_RESOURCE.encode("ascii"))
    resource_refs = [match.start() for match in re.finditer(re.escape(struct.pack("<I", resource_hash)), ui)]
    if not resource_refs:
        raise ValueError("Map GUI does not reference the selected native atlas")
    adf = Adf(mapicons)
    rows = adf.decode(next(entry for entry in adf.instances if entry[0] == "mapiconcollection"))["MapIcons"]
    counts = Counter(row["Type"] for row in rows)
    width, height, cell_width = _crop_atlas(atlas, atlas_count, output)
    asset_url = asset_url.rstrip("/")
    types = {}
    for type_id in sorted(set(range(1, max(atlas_count, len(labels)) + 1)) | set(counts)):
        label_hash = labels[type_id - 1] if type_id <= len(labels) else None
        original_label = strings.get(label_hash)
        label = original_label
        label_source = "map_icon_descriptions.get()[Type - 1]"
        family = None
        if type_id in death_runs:
            label = strings.get(DEATH_RUN_LABEL)
            label_source = "layer_2d.set_icon_detailed_info: native Death Run tooltip override"
            family = "death_run"
        elif type_id == 58:
            label = strings.get(UNDERDUNE_LABEL)
            label_source = "layer_2d.set_icon_detailed_info: Type 58 fast-travel header override"
        elif type_id in camps:
            family = "camp"
        has_sprite = 1 <= type_id <= atlas_count
        header_hashes = sorted({row["MissionHeader"] & 0xFFFFFFFF for row in rows
                                if row["Type"] == type_id and row["MissionHeader"]})
        types[str(type_id)] = {
            "id": type_id,
            "label": label.strip() if label else f"Unresolved map type {type_id}",
            "label_status": "source_localized" if label else "missing_localization",
            "label_source": label_source,
            "source_label": original_label,
            "label_hash": f"{label_hash:08X}" if label_hash is not None else None,
            "icon": f"{asset_url}/type-{type_id:02d}.png" if has_sprite else None,
            "source_name": ATLAS_RESOURCE if has_sprite else None,
            "source_rect": [(type_id - 1) * cell_width, 0, cell_width, height] if has_sprite else None,
            "atlas_index": type_id - 1 if has_sprite else None,
            "artwork_status": "native_atlas_crop" if has_sprite else "outside_native_atlas",
            "observed_instances": counts[type_id],
            "native_family": family,
            "is_ui_variant": type_id in death_runs or type_id in (60, 71),
            "legend_entry": type_id - 1 in legend_indices,
            "motion_hint": {1: "player", 22: "player_vehicle", 37: "patrol"}.get(type_id),
            "authored_header_labels": [{"hash": f"{key:08X}", "text": strings.get(key)}
                                       for key in header_hashes],
        }
    same_labels = defaultdict(list)
    for item in types.values():
        if item["label_status"] == "source_localized":
            same_labels[item["label"].casefold()].append(item["id"])
    for item in types.values():
        item["same_label_types"] = same_labels.get(item["label"].casefold(), [])
    manifest = {
        "types": types,
        "atlas": {"icon": f"{asset_url}/atlas.png", "width": width, "height": height,
                  "cells": atlas_count, "cell_width": cell_width, "cell_height": height,
                  "index_rule": "Type - 1", "source_resource_hash": f"{resource_hash:08X}"},
        "ui_families": {
            "death_run": {"types": death_runs, "source": "layer_2d.icon_type_is_death_run_icon"},
            "camp": {"types": camps, "source": "layer_2d.icon_type_is_camp_icon"},
        },
        "coverage": {
            "observed_map_records": len(rows), "observed_map_types": len(counts),
            "observed_types_with_artwork": sum(type_id <= atlas_count for type_id in counts),
            "native_atlas_cells": atlas_count, "native_description_entries": len(labels),
            "inventory_types": len(types),
            "unresolved_labels": [item["id"] for item in types.values() if item["label_status"] != "source_localized"],
            "description_entries_without_artwork": [item["id"] for item in types.values() if item["icon"] is None],
            "same_label_note": "Shared labels group UI variants for display; they are not additional POI categories or proof of identical behavior.",
            "state_note": "Artwork and authored type inventory only; no current discovery/completion state inferred.",
            "extra_description_note": "The shipped description array has 77 entries, but the native atlas and bounds check have 76 cells. Type 77 is preserved without fabricated artwork.",
            "legend_indices": legend_indices,
            "legend_special_entries": [value for value in legend_indices if value >= atlas_count],
            "archive_precedence": ["archives_win64", "patch_win64"],
            "sources": [
                {"name": "map.guixc", "sha256": hashlib.sha256(ui).hexdigest()},
                {"name": ATLAS_NAME, "sha256": hashlib.sha256(atlas).hexdigest()},
                {"name": "mapicons.mapiconsc", "sha256": hashlib.sha256(mapicons).hexdigest()},
                {"name": "master_gui_eng.stringlookup", "sha256": hashlib.sha256(load_asset(game_dir, "master_gui_eng.stringlookup")).hexdigest()},
            ],
            "module_offsets": {name: modules[name][0] for name in (
                "map_icon_descriptions", "amount_of_map_icons_in_texture", "map_legend_list", "layer_2d", "layer_icons")},
            "atlas_resource_reference_count": len(resource_refs),
            "uv_source": "layer_2d.set_texture_icon_uv and layer_icons.show_icons: u=(Type-1)/amount_of_map_icons_in_texture.get()",
        },
    }
    (output / "catalog.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-dir", type=Path, default=Path.home() / ".local/share/Steam/steamapps/common/Mad Max")
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "web_assets/icons")
    parser.add_argument("--asset-url", default="/assets/icons")
    args = parser.parse_args()
    manifest = build(args.game_dir, args.out, args.asset_url)
    coverage = manifest["coverage"]
    print(f"Extracted {coverage['native_atlas_cells']} native sprites; preserved {coverage['inventory_types']} UI types and {coverage['observed_map_types']} observed map types")
    print(f"Missing localized type labels: {coverage['unresolved_labels']}; no atlas cell: {coverage['description_entries_without_artwork']}")


if __name__ == "__main__":
    main()
