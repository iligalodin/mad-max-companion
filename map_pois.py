"""Read the shipped map catalog without treating authored flags as save state."""

from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import uuid

from game_text import load_asset, load_strings
from scrap_route import Adf


# layer_icons.set_icon_selection in map.guixc uses a 32768-unit world span.
# This is the map projection, not evidence that every point is playable.
MAP_BOUNDS = {"min_x": -16384.0, "max_x": 16384.0,
              "min_z": -16384.0, "max_z": 16384.0}
_ICON_MANIFEST = Path(__file__).with_name("web_assets") / "icons" / "catalog.json"
_NAMESPACE = uuid.UUID("ec9eeab8-4d76-5abc-b468-ec09538367b9")
_EVENT_FIELDS = ("EnableEvent", "DisableEvent", "ToolTipOnEvent", "ToolTipOffEvent",
                 "ShowEvent", "HideEvent", "OnShowEvent", "OnHideEvent",
                 "ShowGPSEvent", "HideGPSEvent", "DisableIconOverride")
_FLAG_FIELDS = ("Enabled", "Visible", "ClampToEdge", "Minimap", "MapZoomedIn",
                "MapZoomedOut", "TargetIndicator", "ClampToScreen", "AutoRouteGPS",
                "Save", "SavePosition", "Resetable")
_TEXT_FIELDS = ("IconText", "MissionHeader", "MissionBody", "MissionBody2")


def _asset(game_dir, name, key):
    raw = load_asset(game_dir, name)
    adf = Adf(raw)
    roots = [adf.decode(instance) for instance in adf.instances]
    roots = [root for root in roots if isinstance(root, dict) and key in root]
    if len(roots) != 1:
        raise ValueError(f"{name} has no unique {key} collection")
    return adf, roots[0], {"name": name, "sha256": hashlib.sha256(raw).hexdigest(),
                          "bytes": len(raw), "precedence": "patch_win64 over archives_win64"}


def _manifest():
    try:
        data = json.loads(_ICON_MANIFEST.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, {"status": "unavailable", "reason": "Icon manifest has not been built"}
    if not isinstance(data.get("types"), dict):
        raise ValueError("Map icon manifest must contain a types object")
    return data["types"], {"status": "available", "coverage": data.get("coverage", {})}


def _human_name(name):
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)


def _extent(points):
    if not points:
        return None
    return {f"{bound}_{axis}": function(point[axis] for point in points)
            for axis in ("x", "y", "z")
            for bound, function in (("min", min), ("max", max))}


def _identity(source, row, occurrences):
    # LocationInfo.ID is a reusable description/category hash, NOT unique.
    # GameObjectId is the entity identity; MapIcon.ID is the marker identity.
    identity = row["GameObjectId"] if source == "location_info" else row["ID"]
    key = f"{source}/{identity:016x}"
    occurrence = occurrences[key]
    occurrences[key] += 1
    suffix = f"/occurrence/{occurrence}" if occurrence else ""
    return str(uuid.uuid5(_NAMESPACE, key + suffix)), f"0x{identity:016x}"


def _position_kind(row, source):
    position = row["Position"]
    if len(position) != 3 or not all(math.isfinite(value) for value in position):
        return "invalid", "non_finite_or_invalid_position"
    if source == "mapicons":
        icon_type = row["Type"]
        if icon_type == 22:
            return "moving_actor", "player_vehicle_position_requires_runtime"
        if icon_type == 37:
            return "moving_actor", "patrol_position_requires_runtime"
        if icon_type == 54:
            # griffa_spawner.gsrc explicitly relocates the NPC on region change;
            # its lone MapIcon coordinate cannot locate the current encounter.
            return "script_position", "griffa_position_requires_runtime"
        if row["SavePosition"]:
            return "relocatable", "saved_or_runtime_position_not_decoded"
    if position[0] == 0.0 and position[2] == 0.0:
        return "origin_placeholder", "horizontal_origin_without_world_position_evidence"
    if source == "mapicons":
        if row["Type"] == 53:
            return "authored_vehicle_spawn", None
        if row["Type"] == 72:
            return "area_label", None
        if row["Type"] == 65:
            return "route_label", None
        if row["Type"] == 30:
            return "authored_unused_category", None
    return "authored_location", None


class MapPOIs:
    """Immutable, complete authored catalog; snapshot/save never modifies the game.

    ``points`` contains only renderable authored positions. ``exclusions`` retains
    every other source row with its UUID, coordinates, metadata, and exact reason.
    Neither collection claims that an authored position is a live actor position,
    or that a hidden marker is discovered. Returned objects are read-only to callers.
    """

    def __init__(self, game_dir):
        map_adf, map_root, map_asset = _asset(game_dir, "mapicons.mapiconsc", "MapIcons")
        location_adf, location_root, location_asset = _asset(
            game_dir, "location_info.locationinfoc", "LocationInfoEntry")
        del map_adf
        map_rows = map_root["MapIcons"]
        location_rows = location_root["LocationInfoEntry"]
        strings = load_strings(game_dir)
        icons, icon_coverage = _manifest()
        location_enum = next((entry["members"] for entry in location_adf.types.values()
                              if entry["kind"] == 8 and entry["name"] == "LocationInfoType"), [])
        location_names = {value: name for name, value in location_enum}
        self.types = []
        by_type = {}
        for number in sorted({row["Type"] for row in map_rows}):
            key = str(number)
            native = icons.get(key, {})
            label = native.get("label") or f"Map icon type {number}"
            entry = {"id": key, "label": label, "source": "mapicons",
                     "source_type": number, "source_name": native.get("source_name"),
                     "icon": native.get("icon"),
                     "icon_kind": "native" if native.get("icon") else "generic",
                     "generic_symbol": None if native.get("icon") else "circle",
                     "label_source": "icon_manifest" if native.get("label") else "numeric_ADF_type",
                     "visibility_exempt": number == 62,
                     "count": 0, "source_count": 0, "excluded_count": 0}
            self.types.append(entry)
            by_type[key] = entry
        for number in sorted({row["Type"] for row in location_rows}):
            key = f"location:{number}"
            source_name = location_names.get(number, f"LocationInfoType {number}")
            entry = {"id": key, "label": _human_name(source_name),
                     "source": "location_info", "source_type": number,
                     "source_name": source_name, "icon": None, "icon_kind": "generic",
                     "generic_symbol": "circle", "label_source": "LocationInfoType enum",
                     # The shipped location helper groups these four as scavenging locations.
                     "visibility_exempt": number in (4, 7, 8, 9),
                     "count": 0, "source_count": 0, "excluded_count": 0}
            self.types.append(entry)
            by_type[key] = entry

        points, excluded, records = [], [], []
        occurrences = Counter()
        missing_strings = Counter()
        location_points = []
        for source, rows in (("mapicons", map_rows), ("location_info", location_rows)):
            for ordinal, row in enumerate(rows):
                point_uuid, source_id = _identity(source, row, occurrences)
                key = str(row["Type"]) if source == "mapicons" else f"location:{row['Type']}"
                category = by_type[key]
                position_kind, reason = _position_kind(row, source)
                coordinates = list(row["Position"])
                text_fields = _TEXT_FIELDS if source == "mapicons" else ("Header", "Body")
                localized = {}
                text_hashes = {}
                for field in text_fields:
                    value = row[field]
                    text_hashes[field] = f"0x{value:08x}" if value else None
                    localized[field] = strings.get(value) if value else None
                    if value and value not in strings:
                        missing_strings[f"0x{value:08x}"] += 1
                name_field = "IconText" if source == "mapicons" else "Header"
                name = localized[name_field]
                name_source = name_field if name else category["label_source"]
                if not name:
                    name = category["label"]
                if source == "mapicons":
                    description = "\n\n".join(text for text in
                                              (localized["MissionBody"], localized["MissionBody2"])
                                              if text)
                    initial = {field: row[field] for field in _FLAG_FIELDS}
                    metadata = {"initial_flags": initial,
                                "fast_travel_id": f"0x{row['FastTravelId']:016x}",
                                "region_mask": f"0x{row['Region']:08x}",
                                "icon_alias": f"0x{row['IconAlias']:08x}",
                                "events": {field: [f"0x{value:016x}" for value in row[field]]
                                           for field in _EVENT_FIELDS},
                                "show_on_distance": row["ShowOnDistance"],
                                "blink_time": row["BlinkTime"],
                                "clamp_to_edge_distance_sq": row["ClampToEdgeDistanceSq"],
                                "tin_blend_start": row["TinBlendStart"],
                                "tin_blend_end": row["TinBlendEnd"]}
                else:
                    description = localized["Body"] or ""
                    metadata = {"description_id": f"0x{row['ID']:08x}",
                                "game_object_id": f"0x{row['GameObjectId']:08x}",
                                "icon_index": row["IconIndex"],
                                "icon_resource": f"0x{row['IconResource']:08x}",
                                "difficulty": row["Difficulty"], "game_difficulty": row["GameDifficulty"],
                                "initial_new": row["New"], "initial_intel": row["Intel"],
                                "initial_items": row["LocationInfoItems"],
                                "initial_armaments": row["LocationInfoArmaments"],
                                "tracked_object_ids": []}
                point = {"uuid": point_uuid, "type": key, "name": name,
                         "name_source": name_source, "description": description,
                         "x": coordinates[0] if len(coordinates) > 0 else None,
                         "y": coordinates[1] if len(coordinates) > 1 else None,
                         "z": coordinates[2] if len(coordinates) > 2 else None,
                         "state": "unknown", "discovered": None, "completed": None,
                         "current_position_known": False, "position_kind": position_kind,
                         "renderable": reason is None, "exclusion_reason": reason,
                         "source": source, "source_id": source_id, "source_row": ordinal,
                         "icon": category["icon"], "icon_kind": category["icon_kind"],
                         "text_hashes": text_hashes, "localized_text": localized,
                         "source_metadata": metadata}
                records.append(point)
                category["source_count"] += 1
                if reason is None:
                    points.append(point)
                    category["count"] += 1
                else:
                    excluded.append(point)
                    category["excluded_count"] += 1
                if source == "location_info":
                    location_points.append(point)

        links = location_root["LocationItemIDToInfoIndex"]
        invalid_links = []
        for ordinal, link in enumerate(links):
            index = link["IndexInArray"]
            if 0 <= index < len(location_points):
                location_points[index]["source_metadata"]["tracked_object_ids"].append(
                    f"0x{link['GameObjectId']:08x}")
            else:
                invalid_links.append({"source_row": ordinal, **link,
                                      "reason": "location_index_out_of_range"})

        shared_positions = defaultdict(list)
        for point in points:
            shared_positions[(point["x"], point["y"], point["z"])].append(point["source"])
        cross_source_groups = sum(len(set(sources)) > 1 for sources in shared_positions.values())
        identity_joins = {}
        location_ids = {row["GameObjectId"] for row in location_rows if row["GameObjectId"]}
        for field in ("ID", "FastTravelId", "IconAlias"):
            identity_joins[f"MapIcon.{field}=LocationInfo.GameObjectId"] = sum(
                row[field] in location_ids for row in map_rows if row[field])

        exclusions_by_reason = dict(Counter(point["exclusion_reason"] for point in excluded))
        outside_projection = [point["uuid"] for point in points
                              if not (MAP_BOUNDS["min_x"] <= point["x"] <= MAP_BOUNDS["max_x"]
                                      and MAP_BOUNDS["min_z"] <= point["z"] <= MAP_BOUNDS["max_z"])]
        coverage = {
            "status": "complete_authored_catalog_with_unknown_live_state",
            "source_rows": {"mapicons": len(map_rows), "location_info": len(location_rows)},
            "source_row_count": len(records), "accounted_source_rows": len(points) + len(excluded),
            "full_source_row_coverage": len(records) == len(points) + len(excluded),
            "point_count": len(points), "excluded_count": len(excluded),
            "exclusion_reasons": exclusions_by_reason,
            "source_assets": [map_asset, location_asset],
            "map_icon_types": sorted({row["Type"] for row in map_rows}),
            "location_info_types": [{"id": number, "name": name} for name, number in location_enum],
            "type_count": len(self.types), "icon_manifest": icon_coverage,
            "location_item_link_count": len(links), "invalid_location_item_links": invalid_links,
            "missing_localization_hashes": dict(sorted(missing_strings.items())),
            "source_identity_collisions": {key: count for key, count in occurrences.items() if count > 1},
            "direct_identity_join_counts": identity_joins,
            "unmerged_cross_source_coordinate_groups": cross_source_groups,
            "merged_source_rows": 0,
            "authored_extent": _extent(points), "outside_projection": outside_projection,
            "save_state_supported": False,
            "known_discovery_states": 0, "known_completion_states": 0,
            "limitations": [
                "This is the shipped authored catalog, including spoilers, not the player's discovered map.",
                "Enabled, Visible, New, Intel and item Active values are initial asset values, not current save state.",
                "No event-hash-to-save-state mapping is proven; events are preserved losslessly, not evaluated.",
                "Actor/template markers requiring runtime positions are retained in exclusions and cannot be selected.",
                "Other coordinates are authored positions, not proof of present actors, availability, or reachability.",
                "Same-coordinate records and cross-source records are not merged without an explicit identity relationship.",
                "LocationInfoType is independent of MapIcon.Type; location layers use explicitly generic symbols.",
                "The 32768-unit map projection is not a verified playable boundary.",
            ],
        }
        self._by_uuid = {point["uuid"]: point for point in points}
        self._snapshot = {"points": points, "types": self.types, "exclusions": excluded,
                          "bounds": dict(MAP_BOUNDS),
                          "coordinate_system": {"horizontal_axes": ["x", "z"], "elevation_axis": "y",
                                                "units": "game_world_units", "world_span": 32768.0,
                                                "bounds_kind": "map_projection",
                                                "playable_boundary_known": False},
                          "coverage": coverage}

    def snapshot(self, save):
        """Return the authored catalog; save is deliberately not interpreted as flags."""
        return self._snapshot

    def get(self, point_uuid):
        """Return a canonical renderable source point, never a runtime placeholder."""
        return self._by_uuid.get(point_uuid)
