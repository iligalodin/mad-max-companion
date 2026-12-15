"""Route destinations over Mad Max's shipped roadgraph.roadgraphc.

Topology comes only from native node/edge IDs. Geometry is the ordered,
quantized route samples referenced by RoadGraphPersistentData, not guessed
junctions in the GUI overlay. The denser spatial-search samples have no encoded
order and are deliberately not joined by proximity. Native edge flags are
preserved but their driving restrictions are unknown; routes are undirected
and do not claim to account for gates, terrain, or current world state.
"""

import bisect
import hashlib
import heapq
import math
from array import array
from dataclasses import dataclass
from pathlib import Path

from scrap_route import Adf, archive_index, extract, jenkins


@dataclass(frozen=True, slots=True)
class _Edge:
    node_a: int
    node_b: int
    points: tuple
    cumulative: tuple
    flags: int

    @property
    def length(self):
        return self.cumulative[-1]


@dataclass(frozen=True, slots=True)
class _Snap:
    edge: int
    offset: float
    point: tuple
    distance: float
    available: bool = True


def _point_dict(point):
    return dict(zip(("x", "y", "z"), point))


def _graph_bytes(game_dir):
    name = "roadgraph.roadgraphc"
    name_hash = jenkins(name.encode("ascii"))
    for folder in ("patch_win64", "archives_win64"):
        directory = Path(game_dir) / folder
        if directory.is_dir():
            index = archive_index(directory)
            if name_hash in index:
                return extract(index, name)
    raise ValueError(f"could not locate {name} in the game archives")


def _decode(data):
    adf = Adf(data)
    instances = {instance[0]: instance for instance in adf.instances}
    try:
        graph_instance = instances["RoadGraph"]
        persistent_instance = instances["RoadGraphPersistentData"]
        root_type = adf.types[graph_instance[1]]
    except KeyError as error:
        raise ValueError("road graph ADF instances are missing") from error
    for instance in (graph_instance, persistent_instance):
        _, _, offset, size = instance
        if offset < 0 or size < 0 or offset + size > len(data):
            raise ValueError("road graph ADF instance exceeds file bounds")
    # RoadType is an unsupported ADF string (0x8955583e). Omit just that
    # field on this private decoder instance; never modify shared Adf types.
    adf.types[graph_instance[1]] = {
        **root_type,
        "members": [member for member in root_type["members"] if member[0] != "RoadType"],
    }
    try:
        return adf.decode(graph_instance), adf.decode(persistent_instance)["PersistentInfo"]
    except (KeyError, IndexError) as error:
        raise ValueError("road graph ADF schema is incomplete") from error


class RoadNetwork:
    """Immutable decoded graph, reusable across concurrent route requests.

    ``route`` accepts mappings with finite x/z and optional y. With y it snaps
    in 3D (important for overpasses); without y it snaps in the horizontal plane.
    Points and distances use game world units/meters. A successful response has
    status ``ok``, road-only ``points``/``distance``, and separate off-road legs:
    ``access_start=[start,snap]``, ``access_end=[snap,destination]``. Their total
    length is ``access_distance``. Missing input altitude uses the snapped
    altitude, rather than inventing a terrain height.

    Failure statuses are ``invalid_input``, ``disconnected`` and ``no_route``;
    their road points are empty and distance is None, never a straight line.
    Every response reports ``excluded_edges``: native self-loops lacking two
    distinct ordered samples. Snapping closest to their unordered samples
    explicitly returns no_route instead of fabricating loop geometry.
    """

    def __init__(self, game_dir):
        data = _graph_bytes(game_dir)
        graph, persistent = _decode(data)
        self.source_sha256 = hashlib.sha256(data).hexdigest()
        sample_data = graph["EdgeSamples"]
        patch_size, patch_count = sample_data["PatchSize"], sample_data["PatchCount"]
        # uint8 horizontal offsets encode one world unit; Y encodes decimeters.
        if patch_size != 256 or patch_count != 128:
            raise ValueError("unsupported road graph coordinate encoding")
        self.bounds = (-patch_size * patch_count / 2, patch_size * patch_count / 2)
        origin = self.bounds[0]
        native_nodes, native_edges = graph["Nodes"], graph["Edges"]
        self.nodes = tuple(tuple(node["Position"]) for node in native_nodes)
        if not self.nodes or not native_edges or len(native_edges) != len(persistent):
            raise ValueError("road graph node/edge counts are invalid")
        for point in self.nodes:
            if (len(point) != 3 or not all(math.isfinite(value) for value in point)
                    or not all(self.bounds[0] <= point[i] <= self.bounds[1] for i in (0, 2))):
                raise ValueError("road graph node is outside world bounds")
        samples, offsets = sample_data["Samples"], sample_data["PatchOffsets"]
        if (len(offsets) != patch_count * patch_count or offsets[0] != 0
                or any(a > b for a, b in zip(offsets, offsets[1:]))
                or offsets[-1] > len(samples)):
            raise ValueError("road graph patch offsets are invalid")
        offsets = (*offsets, len(samples))
        edge_points = []
        excluded = []
        for edge_id, (edge, info) in enumerate(zip(native_edges, persistent)):
            a, b = edge["NodeA"], edge["NodeB"]
            if not (0 <= a < len(self.nodes) and 0 <= b < len(self.nodes)):
                raise ValueError("road graph edge references an invalid node")
            points = []
            cursor = 0
            indices = info["SampleIndices"]
            for patch in info["Patches"]:
                px, pz, count = patch["PatchX"], patch["PatchZ"], patch["NumSamples"]
                if not (px < patch_count and pz < patch_count and cursor + count <= len(indices)):
                    raise ValueError("road graph persistent patch is out of bounds")
                patch_id = pz * patch_count + px
                for index in indices[cursor:cursor + count]:
                    sample_id = offsets[patch_id] + index
                    if not offsets[patch_id] <= sample_id < offsets[patch_id + 1]:
                        raise ValueError("road graph persistent sample is out of bounds")
                    sample = samples[sample_id]
                    if sample["EdgeId"] != edge_id:
                        raise ValueError("road graph persistent sample references another edge")
                    points.append((origin + px * patch_size + sample["OffsetX"],
                                   sample["Y"] / 10.0,
                                   origin + pz * patch_size + sample["OffsetZ"]))
                cursor += count
            if cursor != len(indices) or not points:
                raise ValueError("road graph ordered samples are incomplete")
            if len(set(points)) < 2:
                if a != b:
                    raise ValueError("road graph non-loop edge lacks ordered geometry")
                excluded.append(edge_id)
                edge_points.append(())
                continue
            # Exact native junction positions connect their own incident edges.
            # Keep every ordered sample, including quantized endpoint samples.
            geometry = []
            for point in (self.nodes[a], *points, self.nodes[b]):
                if not geometry or geometry[-1] != point:
                    geometry.append(point)
            edge_points.append(tuple(geometry))
        self.excluded_edges = tuple(excluded)
        edges = []
        for edge, points in zip(native_edges, edge_points):
            cumulative = [0.0]
            for a, b in zip(points, points[1:]):
                cumulative.append(cumulative[-1] + math.dist(a, b))
            edges.append(_Edge(edge["NodeA"], edge["NodeB"], points,
                               tuple(cumulative), edge["Flags"]))
        self.edges = tuple(edges)
        # Bounding boxes prune snapping without adding any proximity-based
        # topology. Cache vectors so live updates do not rebuild geometry.
        bounds, segments = [], []
        for edge in self.edges:
            bounds.append(tuple((min(p[i] for p in edge.points), max(p[i] for p in edge.points))
                                for i in range(3)) if edge.points else ())
            edge_segments = []
            for index, (a, b) in enumerate(zip(edge.points, edge.points[1:])):
                dx, dy, dz = (b[i] - a[i] for i in range(3))
                horizontal = dx * dx + dz * dz
                edge_segments.append((a, dx, dy, dz, horizontal, horizontal + dy * dy,
                                      edge.cumulative[index],
                                      edge.cumulative[index + 1] - edge.cumulative[index]))
            segments.append(tuple(edge_segments))
        self._edge_bounds, self._segments = tuple(bounds), tuple(segments)
        incidence = [[] for _ in edges]
        adjacency = []
        for node_id, node in enumerate(native_nodes):
            start, count = node["EdgesOffset"], node["EdgesCount"]
            if not 0 <= start <= start + count <= len(graph["NodeEdges"]):
                raise ValueError("road graph node incidence range is out of bounds")
            adjacent = []
            for edge_id in graph["NodeEdges"][start:start + count]:
                if not 0 <= edge_id < len(edges):
                    raise ValueError("road graph incidence references an invalid edge")
                edge = edges[edge_id]
                if node_id not in (edge.node_a, edge.node_b):
                    raise ValueError("road graph incidence disagrees with edge endpoints")
                incidence[edge_id].append(node_id)
                if edge.points:
                    adjacent.append((edge.node_b if node_id == edge.node_a else edge.node_a, edge_id))
            adjacency.append(tuple(adjacent))
        for edge, incident in zip(edges, incidence):
            if sorted(incident) != sorted({edge.node_a, edge.node_b}):
                raise ValueError("road graph edge incidence is incomplete")
        self.adjacency = tuple(adjacency)
        components = [-1] * len(self.nodes)
        component_count = 0
        for node_id in range(len(self.nodes)):
            if components[node_id] >= 0:
                continue
            components[node_id] = component_count
            pending = [node_id]
            while pending:
                current = pending.pop()
                for neighbor, _ in self.adjacency[current]:
                    if components[neighbor] < 0:
                        components[neighbor] = component_count
                        pending.append(neighbor)
            component_count += 1
        self.components = tuple(components)
        self.component_count = component_count
        # Keep unordered samples only to report unsupported loop snaps. They
        # never introduce graph connections or a fabricated route polyline.
        excluded_set = set(excluded)
        unavailable = []
        for patch_id, (begin, end) in enumerate(zip(offsets, offsets[1:])):
            for sample in samples[begin:end]:
                edge_id = sample["EdgeId"]
                if not 0 <= edge_id < len(edges):
                    raise ValueError("road graph spatial sample has an invalid edge ID")
                if edge_id in excluded_set:
                    unavailable.append((edge_id, (origin + (patch_id % patch_count) * patch_size + sample["OffsetX"],
                                                  sample["Y"] / 10.0,
                                                  origin + (patch_id // patch_count) * patch_size + sample["OffsetZ"])))
        self._unavailable_samples = tuple(unavailable)

    def _input(self, value):
        try:
            point = (float(value["x"]), float(value["y"]) if value.get("y") is not None else None,
                     float(value["z"]))
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as error:
            raise ValueError("positions require numeric x/z and optional y") from error
        if not all(v is None or math.isfinite(v) for v in point):
            raise ValueError("position coordinates must be finite")
        if not all(self.bounds[0] <= point[i] <= self.bounds[1] for i in (0, 2)):
            raise ValueError("position is outside the road graph world bounds")
        if point[1] is not None and not self.bounds[0] <= point[1] <= self.bounds[1]:
            raise ValueError("position altitude is outside world bounds")
        return point

    def _snap(self, point):
        x, y, z = point
        best_squared, best = math.inf, None
        for edge_id, (bounds, segments) in enumerate(zip(self._edge_bounds, self._segments)):
            if not bounds:
                continue
            x_gap = max(bounds[0][0] - x, 0.0, x - bounds[0][1])
            z_gap = max(bounds[2][0] - z, 0.0, z - bounds[2][1])
            y_gap = max(bounds[1][0] - y, 0.0, y - bounds[1][1]) if y is not None else 0.0
            if x_gap * x_gap + y_gap * y_gap + z_gap * z_gap >= best_squared:
                continue
            for a, dx, dy, dz, horizontal, squared_length, offset, length in segments:
                denominator = horizontal if y is None else squared_length
                numerator = (x - a[0]) * dx + (z - a[2]) * dz
                if y is not None:
                    numerator += (y - a[1]) * dy
                fraction = max(0.0, min(1.0, numerator / denominator)) if denominator else 0.0
                px, py, pz = a[0] + fraction * dx, a[1] + fraction * dy, a[2] + fraction * dz
                squared = (x - px) ** 2 + (z - pz) ** 2
                if y is not None:
                    squared += (y - py) ** 2
                if squared < best_squared:
                    best_squared = squared
                    best = _Snap(edge_id, offset + fraction * length, (px, py, pz), math.sqrt(squared))
        for edge_id, sample in self._unavailable_samples:
            squared = (x - sample[0]) ** 2 + (z - sample[2]) ** 2
            if y is not None:
                squared += (y - sample[1]) ** 2
            if squared < best_squared:
                best_squared = squared
                best = _Snap(edge_id, 0.0, sample, math.sqrt(squared), False)
        return best

    @staticmethod
    def _section(edge, start, end):
        reverse = start > end
        if reverse:
            start, end = end, start

        def at(offset):
            index = min(bisect.bisect_right(edge.cumulative, offset) - 1, len(edge.points) - 2)
            a, b = edge.points[index:index + 2]
            fraction = (offset - edge.cumulative[index]) / (edge.cumulative[index + 1] - edge.cumulative[index])
            return tuple(a[i] + fraction * (b[i] - a[i]) for i in range(3))

        points = [at(start)]
        points.extend(edge.points[bisect.bisect_right(edge.cumulative, start):bisect.bisect_left(edge.cumulative, end)])
        points.append(at(end))
        return points[::-1] if reverse else points

    def route(self, start, destination):
        result = {"status": "no_route", "points": [], "distance": None,
                  "access_start": [], "access_end": [], "access_distance": None,
                  "edge_ids": [], "excluded_edges": list(self.excluded_edges),
                  "geometry": "native_ordered_samples"}
        try:
            start, destination = self._input(start), self._input(destination)
        except ValueError as error:
            return {**result, "status": "invalid_input", "reason": str(error)}
        source, target = self._snap(start), self._snap(destination)
        if source is None or target is None:
            return {**result, "reason": "the native graph has no sample geometry"}
        start = (start[0], source.point[1] if start[1] is None else start[1], start[2])
        destination = (destination[0], target.point[1] if destination[1] is None else destination[1], destination[2])
        result.update(access_start=[_point_dict(start), _point_dict(source.point)],
                      access_end=[_point_dict(target.point), _point_dict(destination)],
                      access_distance=source.distance + target.distance)
        if not source.available or not target.available:
            return {**result, "reason": "nearest native edge is a self-loop without ordered geometry"}
        source_edge, target_edge = self.edges[source.edge], self.edges[target.edge]
        if self.components[source_edge.node_a] != self.components[target_edge.node_a]:
            return {**result, "status": "disconnected", "reason": "snapped roads belong to separate native graph components"}
        best = abs(source.offset - target.offset) if source.edge == target.edge else math.inf
        end_choice = None
        distances = [math.inf] * len(self.nodes)
        previous = [None] * len(self.nodes)
        seeds = {}
        queue = []
        for node, cost, offset in ((source_edge.node_a, source.offset, 0.0),
                                   (source_edge.node_b, source_edge.length - source.offset, source_edge.length)):
            if cost < distances[node]:
                distances[node] = cost
                seeds[node] = offset
                heapq.heappush(queue, (cost, node))
        ends = ((target_edge.node_a, target.offset, 0.0),
                (target_edge.node_b, target_edge.length - target.offset, target_edge.length))
        while queue:
            cost, node = heapq.heappop(queue)
            if cost != distances[node]:
                continue
            if cost >= best:
                break
            for end_node, extra, offset in ends:
                if node == end_node and cost + extra < best:
                    best, end_choice = cost + extra, (node, offset)
            for neighbor, edge_id in self.adjacency[node]:
                new_cost = cost + self.edges[edge_id].length
                if new_cost < distances[neighbor] and new_cost < best:
                    distances[neighbor] = new_cost
                    previous[neighbor] = (node, edge_id)
                    heapq.heappush(queue, (new_cost, neighbor))
        if not math.isfinite(best):
            return {**result, "reason": "no connected route exists in native road geometry"}
        if end_choice is None:
            points = self._section(source_edge, source.offset, target.offset)
            edge_ids = [source.edge] if best else []
        else:
            node, final_offset = end_choice
            steps = []
            while previous[node] is not None:
                before, edge_id = previous[node]
                steps.append((before, edge_id))
                node = before
            points = self._section(source_edge, source.offset, seeds[node])
            edge_ids = [source.edge] if source.offset != seeds[node] else []
            for before, edge_id in reversed(steps):
                edge = self.edges[edge_id]
                begin, end = (0.0, edge.length) if before == edge.node_a else (edge.length, 0.0)
                points.extend(self._section(edge, begin, end))
                edge_ids.append(edge_id)
            points.extend(self._section(target_edge, final_offset, target.offset))
            if final_offset != target.offset:
                edge_ids.append(target.edge)
        compact = []
        for point in points:
            if not compact or compact[-1] != point:
                compact.append(point)
        return {**result, "status": "ok", "points": [_point_dict(point) for point in compact],
                "distance": best, "edge_ids": edge_ids}

    def _snap_distances(self, source, targets):
        """Road-only distances from one snap, with one request-local Dijkstra."""
        edge = self.edges[source.edge]
        distances = [math.inf] * len(self.nodes)
        queue = []
        for node, cost in ((edge.node_a, source.offset),
                           (edge.node_b, edge.length - source.offset)):
            if cost < distances[node]:
                distances[node] = cost
                heapq.heappush(queue, (cost, node))
        pending = set()
        for target in targets:
            target_edge = self.edges[target.edge]
            pending.update((target_edge.node_a, target_edge.node_b))
        while queue and pending:
            cost, node = heapq.heappop(queue)
            if cost != distances[node]:
                continue
            pending.discard(node)
            if not pending:
                break
            for neighbor, edge_id in self.adjacency[node]:
                new_cost = cost + self.edges[edge_id].length
                if new_cost < distances[neighbor]:
                    distances[neighbor] = new_cost
                    heapq.heappush(queue, (new_cost, neighbor))
        result = []
        for target in targets:
            target_edge = self.edges[target.edge]
            result.append(min(
                abs(source.offset - target.offset) if source.edge == target.edge else math.inf,
                distances[target_edge.node_a] + target.offset,
                distances[target_edge.node_b] + target_edge.length - target.offset))
        return result

    def optimize(self, start, points, passes=3):
        """Order an open itinerary using road-distance nearest-neighbor/2-opt.

        This is a deterministic heuristic, not a global TSP optimum. Equal-cost
        choices retain input order. Waypoints are the original input mappings,
        each requiring a UUID; they and the decoded graph are never modified.
        Invalid, unsupported, or disconnected positions appear in ``unreachable``
        in input order. An invalid/unsupported start makes every stop unreachable.

        Distance includes the initial road access, both access legs at every
        intermediate stop, and the final exit, matching consecutive ``route``
        calls. Missing altitude uses the same horizontal snap as ``route``.
        No Euclidean substitute is used for missing road connections.

        One Dijkstra runs per relevant source, not per pair. Its node distances
        are discarded before the next source; pair costs occupy a packed double
        triangle (4*n*(n-1) bytes for n snaps including the start). Additional
        working memory is O(nodes + edges + n), all local to this request.
        Each 2-opt pass considers O(n²) candidates and applies at most n reversals.
        """
        if not isinstance(passes, int) or passes < 0:
            raise ValueError("passes must be a nonnegative integer")
        points = list(points)
        uuids = [point["uuid"] for point in points]
        result = {"status": "no_route", "waypoints": [], "distance": None,
                  "unreachable": [], "method": "road-network-nearest-neighbor-2opt"}
        if not points:
            return {**result, "status": "ok", "distance": 0.0}
        try:
            source = self._snap(self._input(start))
        except ValueError as error:
            return {**result, "unreachable": uuids, "reason": str(error)}
        if source is None or not source.available:
            return {**result, "unreachable": uuids,
                    "reason": "start has no supported native road geometry"}
        component = self.components[self.edges[source.edge].node_a]
        snaps, indices, rejected = [source], [], set()
        for index, point in enumerate(points):
            try:
                target = self._snap(self._input(point))
            except ValueError:
                target = None
            if (target is None or not target.available
                    or self.components[self.edges[target.edge].node_a] != component):
                rejected.add(index)
            else:
                snaps.append(target)
                indices.append(index)
        count = len(snaps)
        if count == 1:
            return {**result, "unreachable": uuids}
        costs = array("d", [math.inf]) * (count * (count - 1) // 2)
        for i, snap in enumerate(snaps[:-1]):
            for j, road_distance in enumerate(self._snap_distances(snap, snaps[i + 1:]), i + 1):
                costs[j * (j - 1) // 2 + i] = road_distance + snap.distance + snaps[j].distance

        def distance(a, b):
            if a == b:
                return 0.0
            if a < b:
                a, b = b, a
            return costs[a * (a - 1) // 2 + b]

        order, remaining = [0], set(range(1, count))
        while remaining:
            chosen = min(remaining, key=lambda index: (distance(order[-1], index), index))
            if not math.isfinite(distance(order[-1], chosen)):
                rejected.update(indices[index - 1] for index in remaining)
                break
            order.append(chosen)
            remaining.remove(chosen)
        for _ in range(passes):
            improved = False
            for i in range(1, len(order) - 1):
                previous, first = order[i - 1], order[i]
                best_gain, best_end = 1e-9, None
                for j in range(i + 1, len(order)):
                    last = order[j]
                    gain = distance(previous, first) - distance(previous, last)
                    if j + 1 < len(order):
                        following = order[j + 1]
                        gain += distance(last, following) - distance(first, following)
                    if gain > best_gain:
                        best_gain, best_end = gain, j
                if best_end is not None:
                    left, right = i, best_end
                    while left < right:
                        order[left], order[right] = order[right], order[left]
                        left += 1
                        right -= 1
                    improved = True
            if not improved:
                break
        waypoints = [points[indices[index - 1]] for index in order[1:]]
        unreachable = [uuid for index, uuid in enumerate(uuids) if index in rejected]
        return {**result, "status": ("partial" if unreachable else "ok") if waypoints else "no_route",
                "waypoints": waypoints,
                "distance": math.fsum(distance(a, b) for a, b in zip(order, order[1:])) if waypoints else None,
                "unreachable": unreachable}
