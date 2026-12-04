"""Extract roads, localities and key amenities for the pilot area from the OSM snapshot.

The output is a small JSON artifact used by the site-screening engine for
road access, nearest-locality naming, offline place search and amenity counts.
"""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from typing import Any

from monsoon_property_intelligence.config import CityConfig
from monsoon_property_intelligence.ingest.downloaders.earth_engine import buffered_region

OUTPUT_NAME = "osm_context.json"
ROAD_CLASSES = ("motorway", "trunk", "primary", "secondary")
PLACE_CLASSES = (
    "city",
    "town",
    "suburb",
    "quarter",
    "neighbourhood",
    "village",
    "hamlet",
    "locality",
)
AMENITY_CLASSES = ("hospital", "university", "college", "school", "marketplace", "bus_station")


def _bounds(city: CityConfig) -> tuple[float, float, float, float]:
    region = buffered_region(city)
    return (
        min(point[0] for point in region),
        min(point[1] for point in region),
        max(point[0] for point in region),
        max(point[1] for point in region),
    )


def classify_way(tags: dict[str, str]) -> tuple[str, str] | None:
    """Return (group, class) for a way of interest, or None."""
    highway = tags.get("highway", "")
    base = highway.removesuffix("_link")
    if base in ROAD_CLASSES:
        return "roads", base
    if tags.get("railway") == "rail" and tags.get("usage", "main") in ("main", "branch"):
        return "rail", "rail"
    if tags.get("aeroway") == "aerodrome":
        return "anchors", "airport"
    if tags.get("amenity") in AMENITY_CLASSES:
        return "amenities", tags["amenity"]
    return None


def classify_node(tags: dict[str, str]) -> tuple[str, str] | None:
    if tags.get("place") in PLACE_CLASSES and tags.get("name"):
        return "places", tags["place"]
    if (
        tags.get("railway") in ("station", "halt")
        and tags.get("name")
        and "shop" not in tags
        and "office" not in tags
        # Stationery shops are a recurring mis-tag for railway=station in OSM.
        and "stationery" not in tags["name"].lower()
    ):
        return "anchors", "railway_station"
    if tags.get("aeroway") == "aerodrome":
        return "anchors", "airport"
    if tags.get("amenity") in AMENITY_CLASSES:
        return "amenities", tags["amenity"]
    return None


def export_context(input_path: Path, output_dir: Path, city: CityConfig) -> Path:
    osmium: Any = import_module("osmium")
    west, south, east, north = _bounds(city)

    def inside(lon: float, lat: float) -> bool:
        return west <= lon <= east and south <= lat <= north

    payload: dict[str, list[dict[str, Any]]] = {
        "roads": [],
        "rail": [],
        "places": [],
        "anchors": [],
        "amenities": [],
    }
    processor = (
        osmium.FileProcessor(str(input_path), osmium.osm.NODE | osmium.osm.WAY)
        .with_locations()
        .with_filter(osmium.filter.KeyFilter("highway", "railway", "aeroway", "place", "amenity"))
    )
    for obj in processor:
        tags = {tag.k: tag.v for tag in obj.tags}
        if obj.is_node():
            match = classify_node(tags)
            if match is None or not obj.location.valid():
                continue
            lon, lat = obj.location.lon, obj.location.lat
            if not inside(lon, lat):
                continue
            group, kind = match
            payload[group].append(
                {
                    "id": f"node/{obj.id}",
                    "kind": kind,
                    "name": tags.get("name:en") or tags.get("name"),
                    "lon": round(lon, 6),
                    "lat": round(lat, 6),
                }
            )
        elif obj.is_way():
            match = classify_way(tags)
            if match is None:
                continue
            coords = [
                (round(node.lon, 6), round(node.lat, 6))
                for node in obj.nodes
                if node.location.valid()
            ]
            if len(coords) < 2 or not any(inside(lon, lat) for lon, lat in coords):
                continue
            group, kind = match
            record: dict[str, Any] = {
                "id": f"way/{obj.id}",
                "kind": kind,
                "name": tags.get("name:en") or tags.get("name"),
            }
            if group in ("roads", "rail"):
                record["ref"] = tags.get("ref")
                record["coords"] = coords
            else:
                record["lon"] = round(sum(c[0] for c in coords) / len(coords), 6)
                record["lat"] = round(sum(c[1] for c in coords) / len(coords), 6)
            payload[group].append(record)

    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / OUTPUT_NAME
    temporary = output_dir / f"{OUTPUT_NAME}.part"
    document = {
        "source_key": "osm_transportation_hydrology",
        "bounds": [west, south, east, north],
        **payload,
    }
    temporary.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    temporary.replace(destination)
    return destination
