"""Shipped Legend challenges and read-only, identity-matched autosave progress.

The XLSBook's active sheet is literally named ``Challanges``. Its other sheets
are rank authoring data and an obsolete challenge copy, not extra challenges.
The save property 0x16336C91 contains a six-byte prefix followed by 24-byte
challenge entries. Every entry's Jenkins(Name), category and positive target
match the shipped sheet across the active save and reference PT1/PT2/PT6 saves.

Entry layout: u32 Name hash, u32 CurrentAmount, u32 category string hash,
i32 RequiredAmount, u16 CurrentRepeats, u8 hidden, u8 unknown, u8 completed,
three uninterpreted bytes. The final bytes vary even for unchanged completed
challenges; they are not read as flags. Prefix semantics are also unknown.
The patched legend_rank.guixc's layer_challenge_list uses CurrentAmount,
RequiredAmount, CurrentRepeats and MaxRepeats, and displays a full progress bar
once a repeatable challenge has been completed at least once.
"""

import struct

from game_text import load_asset, load_strings
from scrap_route import Adf, jenkins, load_save


_CATALOG_ASSET = "legend_challenges.xlsc"
_LEGEND_PROPERTY = 0x16336C91
_PROPERTY_MAGIC = struct.pack("<Q", 0x4CF2625A)
_COMPLETED_CATEGORY = 0xEA54812D


def _challenge_sheet(raw):
    adf = Adf(raw)
    instances = [item for item in adf.instances if item[0] == "XLSBook"]
    if len(instances) != 1 or instances[0][1] != 192098653:
        raise ValueError("Unsupported Legend XLSBook instance")
    _, _, start, size = instances[0]
    data = raw[start:start + size]
    if len(data) != size or size < 128:
        raise ValueError("Truncated Legend XLSBook")

    def array(field, stride):
        offset, count = struct.unpack_from("<QQ", data, field * 16)
        if offset + count * stride > size:
            raise ValueError("Legend XLSBook array exceeds its instance")
        return offset, count

    def string(offset):
        end = data.find(b"\0", offset)
        if offset >= size or end < 0:
            raise ValueError("Invalid Legend XLSBook string")
        return data[offset:end].decode("utf-8")

    sheets, sheet_count = array(0, 32)
    cells, cell_count = array(1, 12)
    strings, string_count = array(2, 8)
    numbers, number_count = array(3, 4)
    booleans, boolean_count = array(4, 1)
    selected = []
    for number in range(sheet_count):
        columns, rows, indices, count, name = struct.unpack_from(
            "<IIQQQ", data, sheets + number * 32
        )
        if string(name) == "Challanges":
            selected.append((columns, rows, indices, count))
    if len(selected) != 1:
        raise ValueError("Legend XLSBook has no unique active challenge sheet")
    columns, rows, indices, count = selected[0]
    if columns < 10 or count != rows * columns or indices + count * 4 > size:
        raise ValueError("Invalid Legend challenge sheet dimensions")
    result = []
    for row in range(rows):
        values = []
        for column in range(columns):
            cell = struct.unpack_from("<I", data, indices + (row * columns + column) * 4)[0]
            if cell >= cell_count:
                raise ValueError("Legend sheet cell index exceeds its array")
            kind, index, _ = struct.unpack_from("<III", data, cells + cell * 12)
            if kind == 0 and index < boolean_count:
                value = bool(data[booleans + index])
            elif kind == 1 and index < string_count:
                value = string(struct.unpack_from("<Q", data, strings + index * 8)[0])
            elif kind == 2 and index < number_count:
                value = struct.unpack_from("<f", data, numbers + index * 4)[0]
            else:
                raise ValueError(f"Unsupported Legend spreadsheet cell type/index {kind}/{index}")
            values.append(value)
        result.append(values)
    return result


def _legend_blob(payload):
    """Walk complete, counted property stores; do not truncate 64-bit keys.

    Header/record structure is documented in Rick-Thompson's
    MadMax_Savegame_Editor_Project/docs/FORMAT.md section 6.2. The old tail.py
    stream heuristic silently stops at high keys, so it is intentionally unused.
    """
    found = []
    search = 0
    valid_stores = 0
    while True:
        header = payload.find(_PROPERTY_MAGIC, search)
        if header < 0:
            break
        search = header + 8
        if header + 32 > len(payload):
            continue
        _, arena, _, zero, eight, count, reserved = struct.unpack_from("<Q6I", payload, header)
        if zero != 0 or eight != 8 or reserved != 0 or count == 0:
            continue
        end = header + 32 + arena
        if end > len(payload) or count > arena // 24:
            continue
        offset = header + 32
        previous_hash = -1
        match = None
        for number in range(1, count + 1):
            if offset + 24 > end:
                break
            index, length, key, value_length = struct.unpack_from("<IIQQ", payload, offset)
            if (index != number or length != value_length + 16
                    or key <= previous_hash or offset + 8 + length > end):
                break
            if key == _LEGEND_PROPERTY:
                match = (payload[offset + 24:offset + 24 + value_length], {
                    "property_key": f"{key:08X}",
                    "property_payload_offset": offset + 24,
                    "property_store_payload_offset": header,
                    "property_store_records": count,
                })
            previous_hash = key
            offset += 8 + length
        else:
            valid_stores += 1
            if match is not None:
                found.append(match)
    if not valid_stores:
        raise ValueError("No complete counted save property store was readable")
    if not found:
        raise ValueError("The save has no Legend challenge property")
    if len(found) != 1:
        raise ValueError("The save has multiple Legend challenge properties")
    return found[0]


def _saved_challenges(blob, catalog):
    """Admit only the complete exact catalog, never a coincidental hash hit."""
    if len(blob) < 6 or (len(blob) - 6) % 24:
        raise ValueError("Unsupported Legend challenge property layout")
    count = (len(blob) - 6) // 24
    if count != len(catalog):
        raise ValueError(f"Save has {count} Legend entries; catalog has {len(catalog)}")
    result = {}
    for number in range(count):
        offset = 6 + number * 24
        key, current, category, target, repeats, hidden, unknown, completed = struct.unpack_from(
            "<IIIiHBBB", blob, offset
        )
        item = catalog.get(key)
        if item is None or key in result:
            raise ValueError("Legend save entries do not uniquely match the shipped catalog")
        if hidden not in (0, 1) or completed not in (0, 1):
            raise ValueError("Unsupported Legend save boolean encoding")
        if category not in (item["category_hash"], _COMPLETED_CATEGORY):
            raise ValueError("Legend save category does not match the shipped catalog")
        expected = item["catalog_target"]
        if expected >= 0 and target != expected:
            raise ValueError("Legend save target does not match the shipped catalog")
        if target < -1 or repeats > item["max_repeats"]:
            raise ValueError("Unsupported Legend target or repeat count")
        if bool(completed) != (category == _COMPLETED_CATEGORY):
            raise ValueError("Legend completion flag and category disagree")
        result[key] = {
            "current": current,
            "target": target if target >= 0 else None,
            "completed": bool(completed),
            "current_repeats": repeats,
            "hidden": bool(hidden),
            "save_category_hash": category,
            "save_entry_offset": offset,
            "save_unknown_byte": unknown,
        }
    return result


class LegendProgress:
    def __init__(self, game_dir):
        strings = load_strings(game_dir)
        sheet = _challenge_sheet(load_asset(game_dir, _CATALOG_ASSET))
        expected = ["Name", "Category", "String name", "String description", "Hidden",
                    "repetitions", "Repeatable", "StatHandlingCmd",
                    "AccomplishmentRuleStringID", "Unlocked by (challenge)"]
        if not sheet or sheet[0][:10] != expected:
            raise ValueError("Unsupported Legend challenge spreadsheet columns")
        self._catalog = {}
        self._missing_strings = set()
        by_name = {}
        for source_row, row in enumerate(sheet[1:], 2):
            if not all(isinstance(row[index], str) for index in (0, 1, 2, 3, 8)):
                raise ValueError(f"Legend challenge row {source_row} has invalid identifiers")
            name, category_key, name_key, description_key = row[:4]
            hashes = [jenkins(key.encode("utf-8")) for key in (category_key, name_key, description_key)]
            for key, value in zip((category_key, name_key, description_key), hashes):
                if value not in strings or not strings[value]:
                    self._missing_strings.add(key)
            key = jenkins(name.encode("utf-8"))
            if key in self._catalog or name in by_name:
                raise ValueError("Legend catalog has duplicate challenge identities")
            target, max_repeats = int(row[5]), int(row[6])
            if target != row[5] or max_repeats != row[6] or target < -1 or max_repeats < 0:
                raise ValueError("Unsupported Legend challenge numeric fields")
            item = {
                "id": row[2],
                "name": strings.get(hashes[1]) or name,
                "description_template": strings.get(hashes[2]) or None,
                "category": strings.get(hashes[0]) or category_key,
                "category_id": category_key,
                "category_hash": hashes[0],
                "catalog_target": target,
                "repeatable": max_repeats > 0,
                "max_repeats": max_repeats,
                "initially_hidden": bool(row[4]),
                "prerequisite_source_name": row[9] if isinstance(row[9], str) else None,
                "stat_handling": row[7] if isinstance(row[7], str) else None,
                "rule_id": row[8],
                "source": _CATALOG_ASSET,
                "source_sheet": "Challanges",
                "source_row": source_row,
                "source_name": name,
                "source_id": key,
                "name_string_hash": hashes[1],
                "description_string_hash": hashes[2],
            }
            self._catalog[key] = item
            by_name[name] = item
        for item in self._catalog.values():
            parent = item["prerequisite_source_name"]
            item["prerequisite_id"] = by_name[parent]["id"] if parent in by_name else None
            current = item
            seen = set()
            tier = 1
            while current["prerequisite_source_name"]:
                name = current["source_name"]
                if name in seen or current["prerequisite_source_name"] not in by_name:
                    raise ValueError("Legend catalog has an invalid challenge tier chain")
                seen.add(name)
                current = by_name[current["prerequisite_source_name"]]
                tier += 1
            item["tier"] = tier
            item["chain_id"] = current["id"]

    def snapshot(self, save):
        errors = []
        saved = {}
        source = {}
        try:
            _, payload = load_save(save)
            blob, source = _legend_blob(payload)
            saved = _saved_challenges(blob, self._catalog)
            source["blob_prefix_hex"] = blob[:6].hex()
        except (OSError, ValueError, struct.error) as error:
            errors.append(str(error))
        challenges = []
        for key, catalog_item in self._catalog.items():
            item = dict(catalog_item)
            item.update({
                "current": None,
                "target": item["catalog_target"] if item["catalog_target"] >= 0 else None,
                "completed": None,
                "current_repeats": None,
                "hidden": None,
                "state": "unknown",
                "progress_source": None,
                "target_source": "catalog" if item["catalog_target"] >= 0 else None,
            })
            if key in saved:
                item.update(saved[key])
                item["state"] = "completed" if item["completed"] else "hidden" if item["hidden"] else "active"
                item["progress_source"] = "autosave-property-16336C91"
                item["target_source"] = "autosave" if item["target"] is not None else None
            # The actual UI fills repeatable completed bars; preserve the raw cycle
            # counter separately instead of changing it to the target.
            item["display_current"] = (item["target"]
                if item["repeatable"] and item["current_repeats"] else item["current"])
            template = item["description_template"]
            item["description"] = (template.replace("%i", str(item["target"]))
                if template and item["target"] is not None else template)
            challenges.append(item)
        return {
            "challenges": challenges,
            "coverage": {
                "catalog_challenges": len(self._catalog),
                "save_matched_challenges": len(saved),
                "unknown_progress": len(self._catalog) - len(saved),
                "unknown_targets": sum(item["target"] is None for item in challenges),
                "missing_localization_keys": sorted(self._missing_strings),
                "source": source,
                "errors": errors,
                "limitations": [
                    "Progress is from the latest disk autosave, not unsaved live game state.",
                    "Completed means completed at least once; repeatable current is the current cycle.",
                    "Dynamic targets stay unknown while the save stores the uninitialized -1 sentinel.",
                    "The six-byte blob prefix and unused entry bytes are not interpreted.",
                    "Rank authoring and the obsolete 'copy of old challenges' sheet are not challenge catalog rows.",
                ],
            },
        }
