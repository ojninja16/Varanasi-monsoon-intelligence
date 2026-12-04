"""Hexagonal area grid: the same evidence as a plot report, summarised per ~10 ha cell."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

from monsoon_property_intelligence.config import BoundingBox
from monsoon_property_intelligence.site.layers import MEANINGFUL_DEPTH_M, SiteLayers

HEX_RADIUS_M = 200.0
SCREENING_CLASSES = {
    "floodplain": "Frequent floodplain or water",
    "built_exposed": "Built on flood-exposed land",
    "open_exposed": "Open, flood-exposed land",
    "established": "Established, outside floodplain",
    "developing": "Developing, outside floodplain",
    "open": "Open land, outside floodplain",
}


def classify(flood_rp20: float, flood_rp100: float, water: float, built: float) -> str:
    """Screening class for one area cell. Arguments are shares of the cell's area."""
    if flood_rp20 >= 0.5 or water >= 0.5:
        return "floodplain"
    if flood_rp100 >= 0.2:
        return "built_exposed" if built >= 0.15 else "open_exposed"
    if built >= 0.6:
        return "established"
    if built >= 0.15:
        return "developing"
    return "open"


def _axial_round(
    q: NDArray[np.float64], r: NDArray[np.float64]
) -> tuple[NDArray[Any], NDArray[Any]]:
    x, z = q, r
    y = -x - z
    rx, ry, rz = np.round(x), np.round(y), np.round(z)
    dx, dy, dz = np.abs(rx - x), np.abs(ry - y), np.abs(rz - z)
    fix_x = (dx > dy) & (dx > dz)
    fix_z = ~fix_x & (dz > dy)
    rx = np.where(fix_x, -ry - rz, rx)
    rz = np.where(fix_z, -rx - ry, rz)
    return rx.astype(np.int64), rz.astype(np.int64)


def build_area_grid(layers: SiteLayers, bbox: BoundingBox) -> dict[str, Any]:
    grid = layers.grid
    size = HEX_RADIUS_M
    cols = np.arange(grid.width)
    rows = np.arange(grid.height)
    lon = grid.west + (cols + 0.5) * grid.dx
    lat = grid.north - (rows + 0.5) * grid.dy
    x = (lon - bbox.west) * grid.metres_per_deg_lon
    y = (lat - bbox.south) * grid.metres_per_deg_lat
    xx, yy = np.meshgrid(x, y)
    in_bbox = (
        (lon[None, :] >= bbox.west)
        & (lon[None, :] <= bbox.east)
        & (lat[:, None] >= bbox.south)
        & (lat[:, None] <= bbox.north)
    )
    # Pointy-top axial coordinates.
    q, r = _axial_round((math.sqrt(3) / 3 * xx - yy / 3) / size, (2 / 3 * yy) / size)
    q, r = q[in_bbox], r[in_bbox]
    q_min, r_min = int(q.min()), int(r.min())
    span = int(r.max()) - r_min + 1
    key = (q - q_min) * span + (r - r_min)
    unique, inverse, counts = np.unique(key, return_inverse=True, return_counts=True)

    def mean(values: NDArray[Any]) -> NDArray[np.float64]:
        data = np.nan_to_num(values[in_bbox].astype(np.float64))
        return np.bincount(inverse, weights=data, minlength=unique.size) / counts

    def maximum(values: NDArray[Any]) -> NDArray[np.float64]:
        out = np.zeros(unique.size)
        np.maximum.at(out, inverse, np.nan_to_num(values[in_bbox].astype(np.float64)))
        return out

    flood20 = mean(layers.depth(20) >= MEANINGFUL_DEPTH_M)
    flood100 = mean(layers.depth(100) >= MEANINGFUL_DEPTH_M)
    depth100 = maximum(layers.depth(100))
    water = mean(layers.arrays["water_occurrence"] >= 50)
    ever_water = mean(layers.arrays["water_occurrence"] > 0)
    built = mean(layers.arrays["built_share"])
    cover = mean(layers.arrays["building_cover"]) if layers.has("building_cover") else None
    relative = (
        mean(layers.arrays["relative_elevation"]) if layers.has("relative_elevation") else None
    )
    radar = maximum(layers.arrays["s1_flood_years"]) if layers.has("s1_flood_years") else None
    growth = None
    if layers.has("built_first_year"):
        first = np.nan_to_num(layers.arrays["built_first_year"])
        built_then = mean((first > 0) & (first <= 2019))
        built_now = mean(first > 0)
        growth = (built_then, built_now)

    full = counts.max()
    features: list[dict[str, Any]] = []
    for index, value in enumerate(unique):
        if counts[index] < 0.6 * full:
            continue
        hq = int(value // span) + q_min
        hr = int(value % span) + r_min
        cx = size * math.sqrt(3) * (hq + hr / 2)
        cy = size * 1.5 * hr
        ring = []
        for corner in range(7):
            angle = math.radians(60 * corner + 30)
            ring.append(
                [
                    round(bbox.west + (cx + size * math.cos(angle)) / grid.metres_per_deg_lon, 6),
                    round(bbox.south + (cy + size * math.sin(angle)) / grid.metres_per_deg_lat, 6),
                ]
            )
        properties: dict[str, Any] = {
            "id": f"{hq}_{hr}",
            "class": classify(
                float(flood20[index]),
                float(flood100[index]),
                float(water[index]),
                float(built[index]),
            ),
            "built_up_pct": round(float(built[index]) * 100),
            "flood_rp20_pct": round(float(flood20[index]) * 100),
            "flood_rp100_pct": round(float(flood100[index]) * 100),
            "depth_rp100_m": round(float(depth100[index]), 1),
            "observed_water_pct": round(float(ever_water[index]) * 100),
            "building_cover_pct": round(float(cover[index]) * 100) if cover is not None else None,
        }
        if relative is not None:
            properties["relative_elevation_m"] = round(float(relative[index]), 1)
        if radar is not None:
            properties["radar_flood_years"] = int(radar[index])
        if growth is not None:
            properties["built_2019_pct"] = round(float(growth[0][index]) * 100)
            properties["built_2025_pct"] = round(float(growth[1][index]) * 100)
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [ring]},
                "properties": properties,
            }
        )
    summary: dict[str, int] = {key: 0 for key in SCREENING_CLASSES}
    for feature in features:
        summary[feature["properties"]["class"]] += 1
    return {
        "type": "FeatureCollection",
        "features": features,
        "classes": SCREENING_CLASSES,
        "summary": summary,
        "cell_area_ha": round(3 * math.sqrt(3) / 2 * size * size / 10_000, 1),
    }
