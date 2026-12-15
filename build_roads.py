#!/usr/bin/env python3
"""Turn Mad Max's decoded GUI-road samples into a browser SVG overlay."""
import argparse
import math
import xml.etree.ElementTree as etree
from pathlib import Path

WORLD_BOUNDS = (-16384.0, 16384.0, -16384.0, 16384.0)


def positions(array):
    return [tuple(map(float, sample.find("member/array").text.split())) for sample in array.findall("struct")]


def simplify_pairs(left, right, spacing=0.04):
    if len(left) < 3:
        return list(zip(left, right))
    result = [(left[0], right[0])]
    previous_center = ((left[0][0] + right[0][0]) / 2, (left[0][1] + right[0][1]) / 2)
    for left_point, right_point in zip(left[1:-1], right[1:-1]):
        center = ((left_point[0] + right_point[0]) / 2, (left_point[1] + right_point[1]) / 2)
        if math.dist(center, previous_center) >= spacing:
            result.append((left_point, right_point))
            previous_center = center
    result.append((left[-1], right[-1]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roads_xml", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()

    min_x, max_x, min_z, max_z = WORLD_BOUNDS

    root = etree.parse(args.roads_xml).getroot()
    arrays = {array.attrib["id"]: array for array in root.findall(".//array[@id]")}
    roads = arrays["#1"]
    paths = []
    for road in roads.findall("struct"):
        samples = {member.attrib["name"]: arrays[member.text.strip()] for member in road.findall("member")}
        left, right = positions(samples["SamplesLeft"]), positions(samples["SamplesRight"])
        left = [((x - min_x) * 100 / (max_x - min_x), (z - min_z) * 100 / (max_z - min_z))
                for x, _, z in left]
        right = [((x - min_x) * 100 / (max_x - min_x), (z - min_z) * 100 / (max_z - min_z))
                 for x, _, z in right]
        pairs = simplify_pairs(left, right)
        if len(pairs) >= 2:
            road_left = [left_point for left_point, _ in pairs]
            road_right = [right_point for _, right_point in reversed(pairs)]
            paths.append("M" + " L".join(f"{x:.3f},{y:.3f}" for x, y in road_left + road_right) + " Z")

    args.destination.parent.mkdir(parents=True, exist_ok=True)
    args.destination.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" preserveAspectRatio="none">'
        '<g fill="#2a2017" opacity="0.86">'
        + "".join(f'<path d="{path}"/>' for path in paths)
        + '</g></svg>',
        encoding="utf-8",
    )
    print(f"roads.svg: {len(paths)} roads")


if __name__ == "__main__":
    main()
