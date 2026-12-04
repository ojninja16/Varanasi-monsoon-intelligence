"""Transparent PNG map overlays rendered from the derived layers."""

from __future__ import annotations

import io
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from monsoon_property_intelligence.rating.policy import RETURN_PERIODS
from monsoon_property_intelligence.site.layers import MEANINGFUL_DEPTH_M, SiteLayers

# Sequential blues for depth: light is shallow, dark is deep.
DEPTH_STEPS: list[tuple[float, tuple[int, int, int, int], str]] = [
    (0.5, (158, 202, 225, 150), "0.1 to 0.5 m"),
    (1.0, (107, 174, 214, 170), "0.5 to 1 m"),
    (2.0, (49, 130, 189, 185), "1 to 2 m"),
    (5.0, (8, 81, 156, 200), "2 to 5 m"),
    (float("inf"), (8, 48, 107, 215), "over 5 m"),
]
WATER_STEPS: list[tuple[float, tuple[int, int, int, int], str]] = [
    (10, (199, 233, 192, 150), "Rarely (under 10% of views)"),
    (50, (65, 182, 196, 180), "Sometimes (10 to 50%)"),
    (101, (34, 94, 168, 210), "Mostly (over 50%)"),
]
LOW_STEPS: list[tuple[float, tuple[int, int, int, int], str]] = [
    (-3.0, (153, 52, 4, 200), "over 3 m below surroundings"),
    (-1.5, (217, 95, 14, 180), "1.5 to 3 m below"),
    (-0.5, (254, 196, 79, 150), "0.5 to 1.5 m below"),
]
RADAR_STEPS: list[tuple[float, tuple[int, int, int, int], str]] = [
    (1, (253, 204, 138, 160), "1 monsoon"),
    (2, (252, 141, 89, 180), "2 monsoons"),
    (4, (227, 74, 51, 200), "3 to 4 monsoons"),
    (99, (179, 0, 0, 215), "5 or more"),
]


def _legend(steps: list[tuple[float, tuple[int, int, int, int], str]]) -> list[dict[str, Any]]:
    return [
        {"label": label, "color": f"rgba({r},{g},{b},{round(a / 255, 2)})"}
        for _, (r, g, b, a), label in steps
    ]


def available_overlays(layers: SiteLayers) -> list[dict[str, Any]]:
    grid = layers.grid
    bounds = [[grid.south, grid.west], [grid.north, grid.east]]
    overlays: list[dict[str, Any]] = [
        {
            "key": f"flood_rp{period}",
            "group": "flood",
            "title": f"Modelled river flood, 1-in-{period}-year",
            "return_period": period,
            "legend": _legend(DEPTH_STEPS),
            "bounds": bounds,
            "source": "JRC Global River Flood Hazard v2.1.2, 90 m",
        }
        for period in RETURN_PERIODS
    ]
    overlays.append(
        {
            "key": "observed_water",
            "group": "observed",
            "title": "Open water observed, 1984-2021",
            "legend": _legend(WATER_STEPS),
            "bounds": bounds,
            "source": "JRC Global Surface Water v1.4, 30 m",
        }
    )
    if layers.has("s1_flood_years"):
        overlays.append(
            {
                "key": "radar_flood_years",
                "group": "observed",
                "title": "Monsoons with standing water, 2016-2025",
                "legend": _legend(RADAR_STEPS),
                "bounds": bounds,
                "source": "Sentinel-1 radar, 20 m",
            }
        )
    if layers.has("relative_elevation"):
        overlays.append(
            {
                "key": "low_spots",
                "group": "terrain",
                "title": "Low spots against the surrounding 500 m",
                "legend": _legend(LOW_STEPS),
                "bounds": bounds,
                "source": "Copernicus DEM GLO-30, 30 m",
            }
        )
    return overlays


def _paint(
    values: NDArray[Any],
    steps: list[tuple[float, tuple[int, int, int, int], str]],
    visible: NDArray[np.bool_],
    ascending: bool = True,
) -> bytes:
    rgba = np.zeros((*values.shape, 4), dtype=np.uint8)
    remaining = visible.copy()
    for threshold, color, _ in steps:
        hit = remaining & ((values < threshold) if ascending else (values <= threshold))
        rgba[hit] = color
        remaining &= ~hit
    buffer = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def render_overlay(layers: SiteLayers, key: str) -> bytes:
    if key.startswith("flood_rp"):
        period = int(key.removeprefix("flood_rp"))
        if period not in RETURN_PERIODS:
            raise KeyError(key)
        depth = layers.depth(period)
        visible = (depth >= MEANINGFUL_DEPTH_M) & ~layers.arrays["permanent_water"]
        return _paint(depth, DEPTH_STEPS, visible)
    if key == "observed_water":
        occurrence = layers.arrays["water_occurrence"]
        return _paint(occurrence, WATER_STEPS, occurrence > 0)
    if key == "radar_flood_years" and layers.has("s1_flood_years"):
        years = np.nan_to_num(layers.arrays["s1_flood_years"])
        return _paint(years, RADAR_STEPS, years >= 1, ascending=False)
    if key == "low_spots" and layers.has("relative_elevation"):
        relative = layers.arrays["relative_elevation"]
        return _paint(relative, LOW_STEPS, relative <= -0.5, ascending=False)
    raise KeyError(key)
