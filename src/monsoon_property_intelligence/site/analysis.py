"""Deterministic site-screening report for a drawn plot.

Every number is computed from local artifacts. Sentences are filled-in templates, so a
report can always be traced back to the evidence rows beneath it.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field
from rasterio.features import rasterize
from rasterio.transform import Affine
from shapely.geometry import Point, Polygon, mapping
from shapely.geometry.base import BaseGeometry

from monsoon_property_intelligence.domain.models import (
    Confidence,
    ExposureFact,
    ExposureRating,
    RatingResult,
)
from monsoon_property_intelligence.rating.policy import (
    MEANINGFUL_DEPTH_M,
    RETURN_PERIODS,
    flood_depth_field,
    rate_exposure,
)
from monsoon_property_intelligence.site.context import SiteContext
from monsoon_property_intelligence.site.layers import GridSpec, SiteLayers

MIN_PLOT_AREA_M2 = 20.0
MAX_PLOT_AREA_M2 = 5_000_000.0
NEIGHBOURHOOD_RADIUS_M = 500.0
AMENITY_RADIUS_M = 2_000.0
PROJECT_RADIUS_M = 5_000.0
RERA_RADIUS_M = 2_000.0
RERA_ADJACENT_M = 150.0
RERA_PIPELINE_YEARS = 3
RERA_LIST_LIMIT = 30
CIRCLE_RADIUS_M = 1_500.0
CIRCLE_CLOSE_M = 500.0
CIRCLE_LIST_LIMIT = 12
CIRCLE_STALE_YEARS = 5
DEFAULT_HORIZON_YEARS = 20

SOURCES: dict[str, tuple[str, date, float | None]] = {
    "jrc_flood": ("JRC Global River Flood Hazard v2.1.2", date(2026, 1, 12), 90),
    "jrc_gsw": ("JRC Global Surface Water v1.4 (Landsat, 1984-2021)", date(2021, 12, 31), 30),
    "worldcover": ("ESA WorldCover 2021 v200", date(2021, 12, 31), 10),
    "overture": ("Overture Maps Buildings 2026-08-19", date(2026, 8, 19), None),
    "osm": ("OpenStreetMap, Geofabrik extract 2026-09-23", date(2026, 9, 23), None),
    "dem": ("Copernicus DEM GLO-30", date(2024, 7, 1), 30),
    "sentinel1": ("Sentinel-1 observed monsoon water, 2016-2025", date(2025, 10, 15), 20),
    "dynamic_world": ("Dynamic World built-up, 2016-2025", date(2025, 12, 31), 20),
    "register": ("Project register (config/projects-varanasi.yaml)", date(2026, 11, 12), None),
    "rera": ("UP-RERA registered projects, portal snapshot", date(2026, 12, 1), None),
    "circle_rates": ("IGRS UP valuation list (circle rates)", date(2019, 8, 1), None),
}
RERA_STATUS_TEXT = {
    "ongoing": "ongoing",
    "past_declared_completion": "past the declared completion date",
    "completed": "completed",
    "deregistered": "de-registered",
}
WORLDCOVER_CLASSES = {
    10: "Tree cover",
    20: "Shrubland",
    30: "Grassland",
    40: "Cropland",
    50: "Built-up",
    60: "Bare / sparse vegetation",
    80: "Permanent water",
    90: "Herbaceous wetland",
}
STANDING_GAPS = [
    "Title, ownership and encumbrances: not assessed. Needs a legal search.",
    "Zoning and permitted land use under the master plan: not assessed. Confirm with VDA.",
    "Waterlogging from rain and blocked drains: the flood model covers river flooding only.",
    "Ground levels, soil and filling: not assessed. Needs a site survey.",
]
DISCLAIMER = (
    "Screening only. Built from public satellite and map data at 10 to 90 m resolution. "
    "It indicates where to look harder; it does not replace a title search, a zoning "
    "confirmation or a site survey, and it is not a valuation or investment advice."
)

Severity = Literal["critical", "caution", "positive", "info"]


class PlotError(ValueError):
    """The supplied plot cannot be analysed."""


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    label: str
    value: str
    detail: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    source: str
    source_date: date
    resolution_m: float | None = None
    confidence: Confidence
    missing_reason: str | None = None


class Section(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    title: str
    items: list[Evidence]


class Flag(BaseModel):
    model_config = ConfigDict(frozen=True)

    severity: Severity
    title: str
    detail: str


class FloodStep(BaseModel):
    model_config = ConfigDict(frozen=True)

    return_period: int
    annual_chance_pct: float
    share_pct: float
    max_depth_m: float
    mean_wet_depth_m: float


class HoldingRisk(BaseModel):
    model_config = ConfigDict(frozen=True)

    horizon_years: int
    first_flooded_return_period: int | None
    annual_chance_low_pct: float
    annual_chance_high_pct: float
    horizon_chance_low_pct: float
    horizon_chance_high_pct: float
    statement: str


class NearbyProject(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    category: str
    status: str
    status_note: str
    status_as_of: str
    distance_km: float | None
    precision: str
    precision_note: str
    source_title: str
    source_url: str


class NearbyReraProject(BaseModel):
    model_config = ConfigDict(frozen=True)

    registration_no: str
    name: str
    promoter: str
    project_type: str
    status: str
    qpr_default: bool
    declared_completion: date | None
    project_complaints: int | None
    distance_km: float
    location_check: str
    source_url: str | None


class NearbyCircleRate(BaseModel):
    model_config = ConfigDict(frozen=True)

    v_code: str
    name_en: str
    name_hi: str
    office: str
    area_class: str | None
    ward_or_pargana: str | None
    land_rate: float
    shop_land_rate: float | None
    road_rates: list[dict[str, Any]]
    distance_km: float
    location_method: str


class SiteReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    label: str
    geometry: dict[str, Any]
    centroid: tuple[float, float]
    area_m2: float
    locality: str | None
    rating: RatingResult
    headline: str
    flags: list[Flag]
    flood_profile: list[FloodStep]
    holding_risk: HoldingRisk
    sections: list[Section]
    projects: list[NearbyProject]
    rera_projects: list[NearbyReraProject] = Field(default_factory=list)
    circle_rates: list[NearbyCircleRate] = Field(default_factory=list)
    gaps: list[str]
    disclaimer: str
    generated_at: datetime


def circle_polygon(context: SiteContext, lon: float, lat: float, radius_m: float) -> Polygon:
    centre = context.plane.forward(Point(lon, lat))
    polygon = context.plane.inverse(centre.buffer(radius_m, quad_segs=16))
    if not isinstance(polygon, Polygon):
        raise PlotError("could not build a circular plot")
    return polygon


def cell_weights(grid: GridSpec, polygon: BaseGeometry) -> tuple[slice, slice, NDArray[np.float64]]:
    """Area weights of the plot over grid cells (weights sum to 1).

    The plot is rasterised on a finer sub-grid so plots smaller than one 30 m cell are
    still weighted by the area they actually cover.
    """
    minx, miny, maxx, maxy = polygon.bounds
    c0 = max(0, math.floor((minx - grid.west) / grid.dx))
    c1 = min(grid.width, math.ceil((maxx - grid.west) / grid.dx))
    r0 = max(0, math.floor((grid.north - maxy) / grid.dy))
    r1 = min(grid.height, math.ceil((grid.north - miny) / grid.dy))
    if c1 <= c0 or r1 <= r0:
        raise PlotError("the plot is outside the data coverage")
    height, width = r1 - r0, c1 - c0
    factor = int(min(24, max(1, math.ceil(96 / max(height, width)))))
    transform = Affine(
        grid.dx / factor,
        0.0,
        grid.west + c0 * grid.dx,
        0.0,
        -grid.dy / factor,
        grid.north - r0 * grid.dy,
    )
    shape = (height * factor, width * factor)
    fine = rasterize([(polygon, 1)], out_shape=shape, transform=transform, dtype="uint8")
    if fine.sum() == 0:
        fine = rasterize(
            [(polygon, 1)], out_shape=shape, transform=transform, dtype="uint8", all_touched=True
        )
    total = float(fine.sum())
    if total == 0:
        raise PlotError("the plot is too small to analyse")
    weights = fine.reshape(height, factor, width, factor).sum(axis=(1, 3)) / total
    return slice(r0, r1), slice(c0, c1), weights.astype(np.float64)


def disc_mask(
    grid: GridSpec, lon: float, lat: float, radius_m: float
) -> tuple[slice, slice, NDArray[np.bool_]]:
    col = (lon - grid.west) / grid.dx
    row = (grid.north - lat) / grid.dy
    half_cols = radius_m / grid.cell_width_m
    half_rows = radius_m / grid.cell_height_m
    c0, c1 = max(0, int(col - half_cols)), min(grid.width, int(col + half_cols) + 1)
    r0, r1 = max(0, int(row - half_rows)), min(grid.height, int(row + half_rows) + 1)
    rows, cols = np.mgrid[r0:r1, c0:c1]
    distance = np.hypot(
        (cols + 0.5 - col) * grid.cell_width_m, (rows + 0.5 - row) * grid.cell_height_m
    )
    return slice(r0, r1), slice(c0, c1), distance <= radius_m


def development_stage(built_share: float) -> str:
    """Name the development stage from the built-up share of the surrounding land."""
    if built_share >= 0.6:
        return "Established neighbourhood"
    if built_share >= 0.15:
        return "Developing fringe"
    return "Largely open land"


def holding_risk(first_flooded: int | None, horizon_years: int) -> HoldingRisk:
    """Bound the chance of at least one modelled flood over a holding period.

    The model is only evaluated at fixed return periods, so the true annual chance lies
    between the first return period that floods the plot and the one before it.
    """
    periods = list(RETURN_PERIODS)
    if first_flooded is None:
        low, high = 0.0, 1 / periods[-1]
    else:
        index = periods.index(first_flooded)
        low = 1 / first_flooded
        high = 1.0 if index == 0 else 1 / periods[index - 1]

    def over(p: float) -> float:
        return 1 - (1 - p) ** horizon_years

    if first_flooded is None:
        statement = (
            f"No modelled river flooding up to the 1-in-{periods[-1]}-year event: under "
            f"{over(high) * 100:.0f}% chance of a modelled flood in {horizon_years} years."
        )
    elif first_flooded == periods[0]:
        statement = (
            f"Floods in the 1-in-{first_flooded}-year event, the most frequent one modelled: "
            f"at least {over(low) * 100:.0f}% chance of a flood in {horizon_years} years."
        )
    else:
        statement = (
            f"First floods in the 1-in-{first_flooded}-year event: roughly "
            f"{over(low) * 100:.0f}% to {over(high) * 100:.0f}% chance of a flood in "
            f"{horizon_years} years."
        )
    return HoldingRisk(
        horizon_years=horizon_years,
        first_flooded_return_period=first_flooded,
        annual_chance_low_pct=round(low * 100, 2),
        annual_chance_high_pct=round(high * 100, 2),
        horizon_chance_low_pct=round(over(low) * 100, 1),
        horizon_chance_high_pct=round(over(high) * 100, 1),
        statement=statement,
    )


def _evidence(
    key: str,
    label: str,
    value: str,
    source: str,
    confidence: Confidence,
    detail: str | None = None,
    data: dict[str, Any] | None = None,
    as_of: date | None = None,
) -> Evidence:
    title, source_date, resolution = SOURCES[source]
    if as_of is not None:
        source_date = as_of
    return Evidence(
        key=key,
        label=label,
        value=value,
        detail=detail,
        data=data or {},
        source=title,
        source_date=source_date,
        resolution_m=resolution,
        confidence=confidence,
    )


def _missing(key: str, label: str, source: str, reason: str, detail: str) -> Evidence:
    title, source_date, resolution = SOURCES[source]
    return Evidence(
        key=key,
        label=label,
        value="Not available",
        detail=detail,
        source=title,
        source_date=source_date,
        resolution_m=resolution,
        confidence=Confidence.UNAVAILABLE,
        missing_reason=reason,
    )


def _fmt_share(share: float) -> str:
    if 0 < share < 0.01:
        return "under 1%"
    return f"{share * 100:.0f}%"


def _fmt_distance(metres: float) -> str:
    return f"{metres:.0f} m" if metres < 1000 else f"{metres / 1000:.1f} km"


def _fmt_area(area_m2: float) -> str:
    if area_m2 >= 10_000:
        return f"{area_m2 / 10_000:.2f} ha ({area_m2 / 4046.86:.2f} acres)"
    return f"{area_m2:,.0f} m² ({area_m2 * 10.7639:,.0f} sq ft)"


def analyze_plot(
    polygon: BaseGeometry,
    layers: SiteLayers,
    context: SiteContext,
    label: str = "Untitled plot",
    horizon_years: int = DEFAULT_HORIZON_YEARS,
) -> SiteReport:
    if not isinstance(polygon, Polygon) or polygon.is_empty:
        raise PlotError("the plot must be a single polygon")
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
        if not isinstance(polygon, Polygon) or polygon.is_empty:
            raise PlotError("the plot outline crosses itself")
    grid = layers.grid
    metric = context.plane.forward(polygon)
    area_m2 = float(metric.area)
    if area_m2 < MIN_PLOT_AREA_M2:
        raise PlotError("the plot is smaller than 20 m²")
    if area_m2 > MAX_PLOT_AREA_M2:
        raise PlotError("the plot is larger than 500 ha; draw a smaller area")

    rows, cols, weights = cell_weights(grid, polygon)
    inside = weights > 0
    centroid = polygon.centroid
    lon, lat = float(centroid.x), float(centroid.y)
    now = datetime.now(UTC)

    def window(key: str) -> NDArray[Any]:
        return layers.arrays[key][rows, cols]

    def wmean(values: NDArray[Any]) -> float:
        return float(np.nansum(weights * values))

    flags: list[Flag] = []
    gaps: list[str] = []

    # --- Modelled river flood -------------------------------------------------------
    f_rows, f_cols, f_weights = cell_weights(layers.flood_grid, polygon)
    f_inside = f_weights > 0
    permanent_share = float(
        (f_weights * layers.arrays["native_permanent_water"][f_rows, f_cols]).sum()
    )
    profile: list[FloodStep] = []
    facts: dict[str, ExposureFact] = {}
    for period in RETURN_PERIODS:
        depth = layers.arrays[f"native_depth_rp{period}"][f_rows, f_cols]
        wet = depth >= MEANINGFUL_DEPTH_M
        share = float((f_weights * wet).sum())
        max_depth = float(depth[f_inside].max())
        wet_weight = float((f_weights * wet).sum())
        mean_wet = float((f_weights * depth * wet).sum() / wet_weight) if wet_weight > 0 else 0.0
        profile.append(
            FloodStep(
                return_period=period,
                annual_chance_pct=round(100 / period, 2),
                share_pct=round(share * 100, 1),
                max_depth_m=round(max_depth, 2),
                mean_wet_depth_m=round(mean_wet, 2),
            )
        )
        field_name = flood_depth_field(period)
        if permanent_share >= 0.5:
            facts[field_name] = ExposureFact(
                field_name=field_name,
                source_dataset="jrc_river_flood_hazard",
                source_date=SOURCES["jrc_flood"][1],
                confidence=Confidence.UNAVAILABLE,
                method="plot_zonal_max",
                resolution_m=90,
                missing_reason="plot_is_mostly_permanent_water",
                computed_at=now,
            )
        else:
            facts[field_name] = ExposureFact(
                field_name=field_name,
                value=max_depth,
                unit="m",
                source_dataset="jrc_river_flood_hazard",
                source_date=SOURCES["jrc_flood"][1],
                confidence=Confidence.LOW,
                method="plot_zonal_max_nodata_as_no_modeled_inundation",
                resolution_m=90,
                computed_at=now,
            )
    rating = rate_exposure(facts)
    first_flooded = next(
        (step.return_period for step in profile if step.max_depth_m >= MEANINGFUL_DEPTH_M), None
    )
    risk = holding_risk(first_flooded, horizon_years)
    by_period = {step.return_period: step for step in profile}

    flood_items = [
        _evidence(
            "flood_first_event",
            "First modelled flood",
            f"1-in-{first_flooded}-year event" if first_flooded else "None up to 1-in-500",
            "jrc_flood",
            Confidence.LOW,
            detail=risk.statement,
            data={"first_flooded_return_period": first_flooded},
        ),
        _evidence(
            "flood_rp100",
            "1-in-100-year flood",
            f"{by_period[100].share_pct:.0f}% of plot, up to {by_period[100].max_depth_m:.1f} m"
            if by_period[100].max_depth_m >= MEANINGFUL_DEPTH_M
            else "Plot stays dry",
            "jrc_flood",
            Confidence.LOW,
            detail="Share of the plot under at least 0.1 m of water, and the deepest point.",
            data=by_period[100].model_dump(),
        ),
        _evidence(
            "flood_rp20",
            "1-in-20-year flood",
            f"{by_period[20].share_pct:.0f}% of plot, up to {by_period[20].max_depth_m:.1f} m"
            if by_period[20].max_depth_m >= MEANINGFUL_DEPTH_M
            else "Plot stays dry",
            "jrc_flood",
            Confidence.LOW,
            data=by_period[20].model_dump(),
        ),
    ]
    if rating.rating is ExposureRating.HIGH and first_flooded is not None:
        step = by_period[first_flooded]
        flags.append(
            Flag(
                severity="critical",
                title="Floods in frequent river-flood events",
                detail=(
                    f"{step.share_pct:.0f}% of the plot is under water in the modelled "
                    f"1-in-{first_flooded}-year flood, up to {step.max_depth_m:.1f} m deep."
                ),
            )
        )
    elif rating.rating is ExposureRating.MODERATE and first_flooded is not None:
        step = by_period[first_flooded]
        flags.append(
            Flag(
                severity="caution",
                title="Floods only in rarer river-flood events",
                detail=(
                    f"Dry in the 1-in-10 and 1-in-20-year floods. In the 1-in-{first_flooded}"
                    f"-year flood {step.share_pct:.0f}% of the plot is under water, up to "
                    f"{step.max_depth_m:.1f} m."
                ),
            )
        )
    elif rating.rating is ExposureRating.LOW:
        flags.append(
            Flag(
                severity="positive",
                title="Outside the modelled river floodplain",
                detail=risk.statement + " This says nothing about rain-driven waterlogging.",
            )
        )
    else:
        flags.append(
            Flag(
                severity="critical",
                title="Plot is mostly permanent water",
                detail="The flood model masks permanent water, so no rating can be given.",
            )
        )

    # --- Observed water -------------------------------------------------------------
    occurrence = window("water_occurrence")
    ever_share = wmean((occurrence > 0).astype(np.float64))
    max_occurrence = float(occurrence[inside].max())
    seasonality = float(window("water_seasonality")[inside].max())
    observed_items = [
        _evidence(
            "observed_water_share",
            "Open water seen on the plot, 1984-2021",
            f"{_fmt_share(ever_share)} of plot" if ever_share > 0 else "Never observed",
            "jrc_gsw",
            Confidence.MEDIUM,
            detail=(
                f"Wettest point was water in {max_occurrence:.0f}% of clear satellite views, "
                f"for up to {seasonality:.0f} months of the year."
                if ever_share > 0
                else "Optical imagery is often clouded in the monsoon, so short floods are missed."
            ),
            data={
                "share_pct": round(ever_share * 100, 1),
                "max_occurrence_pct": max_occurrence,
                "max_seasonality_months": seasonality,
            },
        )
    ]
    if max_occurrence >= 50:
        flags.append(
            Flag(
                severity="critical",
                title="Part of the plot is a water body",
                detail=(
                    f"Satellite records show standing water on {_fmt_share(ever_share)} of the "
                    f"plot, present in up to {max_occurrence:.0f}% of views between 1984 and 2021."
                ),
            )
        )
    elif ever_share > 0:
        flags.append(
            Flag(
                severity="caution",
                title="Water has been observed on this land",
                detail=(
                    f"Open water was seen on {_fmt_share(ever_share)} of the plot at some point "
                    "between 1984 and 2021. Check for a filled pond, a seasonal channel or "
                    "past flooding."
                ),
            )
        )

    if layers.has("s1_flood_years"):
        years = window("s1_flood_years")
        observed_years = window("s1_observed_years") if layers.has("s1_observed_years") else None
        worst = float(np.nanmax(years[inside])) if np.isfinite(years[inside]).any() else 0.0
        share = wmean((np.nan_to_num(years) >= 1).astype(np.float64))
        seasons = (
            int(np.nanmax(observed_years[inside]))
            if observed_years is not None and np.isfinite(observed_years[inside]).any()
            else 10
        )
        observed_items.append(
            _evidence(
                "radar_flood_years",
                "Monsoons with standing water, 2016-2025",
                f"{worst:.0f} of {seasons} monsoons"
                if worst > 0
                else f"None in {seasons} monsoons",
                "sentinel1",
                Confidence.MEDIUM,
                detail=(
                    f"{share * 100:.0f}% of the plot was flagged at least once. Radar also "
                    "flags flooded paddy and misses water under roofs and dense trees."
                ),
                data={"max_years": worst, "share_pct": round(share * 100, 1), "seasons": seasons},
            )
        )
        if worst >= 3:
            flags.append(
                Flag(
                    severity="critical",
                    title="Repeatedly under water in recent monsoons",
                    detail=(
                        f"Radar imagery shows standing water here in {worst:.0f} of the last "
                        f"{seasons} monsoons."
                    ),
                )
            )
        elif worst >= 1:
            flags.append(
                Flag(
                    severity="caution",
                    title="Standing water seen in a recent monsoon",
                    detail=(
                        f"Radar imagery shows standing water here in {worst:.0f} of the last "
                        f"{seasons} monsoons. On farmland this can be paddy."
                    ),
                )
            )
    else:
        observed_items.append(
            _missing(
                "radar_flood_years",
                "Monsoons with standing water, 2016-2025",
                "sentinel1",
                "sentinel1_history_not_exported",
                "Run: mpi data ee-export --history, then restart the API.",
            )
        )
        gaps.append("Year-by-year monsoon flooding from radar (Sentinel-1): not yet exported.")

    water_distance = float(window("water_distance")[inside].min())
    nearest_water = context.water.nearest(metric)
    if nearest_water is not None:
        record, distance = nearest_water
        water_name = record.get("name") or f"unnamed {record.get('feature_type', 'water')}"
        observed_items.append(
            _evidence(
                "nearest_mapped_water",
                "Nearest mapped river, drain or pond",
                f"{water_name}, {_fmt_distance(distance)}",
                "osm",
                Confidence.MEDIUM,
                detail="Community-mapped; small drains are often missing.",
                data={
                    "name": record.get("name"),
                    "feature_type": record.get("feature_type"),
                    "distance_m": round(distance, 1),
                },
            )
        )
        if distance <= 100 and record.get("feature_type") in ("drain", "stream", "river", "canal"):
            flags.append(
                Flag(
                    severity="caution",
                    title=f"Within {max(distance, 1):.0f} m of a {record.get('feature_type')}",
                    detail=(
                        f"{water_name.capitalize()} runs beside or through the plot. Check "
                        "setback rules, bank condition and overflow in heavy rain."
                    ),
                )
            )
    else:
        observed_items.append(
            _evidence(
                "nearest_water_grid",
                "Nearest persistent water",
                _fmt_distance(water_distance),
                "jrc_gsw",
                Confidence.MEDIUM,
                data={"distance_m": round(water_distance, 1)},
            )
        )

    # --- Terrain --------------------------------------------------------------------
    terrain_items: list[Evidence] = []
    if layers.has("relative_elevation"):
        relative = wmean(window("relative_elevation"))
        elevation = wmean(window("ground"))
        slope = wmean(window("slope"))
        above_water = wmean(window("height_above_water"))
        position = (
            "Low-lying"
            if relative <= -1.5
            else "Slightly low"
            if relative <= -0.5
            else "Raised"
            if relative >= 1.5
            else "Level with surroundings"
        )
        terrain_items.extend(
            [
                _evidence(
                    "relative_elevation",
                    "Height against the surrounding 500 m",
                    f"{position} ({relative:+.1f} m)",
                    "dem",
                    Confidence.LOW,
                    detail=(
                        "Satellite elevation has about 2 m of local error and includes roofs "
                        "and trees. Treat as a prompt for a level survey, not a measurement."
                    ),
                    data={"relative_m": round(relative, 2), "elevation_m": round(elevation, 1)},
                ),
                _evidence(
                    "height_above_water",
                    "Height above nearest water",
                    f"{above_water:+.1f} m",
                    "dem",
                    Confidence.LOW,
                    data={"height_m": round(above_water, 2), "slope_degrees": round(slope, 2)},
                ),
            ]
        )
        if relative <= -1.5:
            flags.append(
                Flag(
                    severity="caution",
                    title="Sits lower than its surroundings",
                    detail=(
                        f"The plot is about {abs(relative):.1f} m below the average ground level "
                        "within 500 m. Rainwater will tend to collect here; check drainage "
                        "and whether filling is needed."
                    ),
                )
            )
    else:
        reason = str(layers.meta.get("terrain_problem") or "terrain_unavailable")
        terrain_items.append(
            _missing(
                "relative_elevation",
                "Height against surroundings (low-spot check)",
                "dem",
                reason,
                "The stored elevation file failed a quality check: it is a smooth plane, not "
                "terrain. Re-export it with: mpi data ee-export --only copernicus_dem_glo30.tif",
            )
        )
        gaps.append(
            "Low-spot and drainage check from elevation: the elevation file is faulty and "
            "must be re-exported."
        )

    # --- Development ----------------------------------------------------------------
    development_items: list[Evidence] = []
    land_cover = window("land_cover")
    cover_weights: dict[int, float] = {}
    for class_id in np.unique(land_cover[inside]):
        cover_weights[int(class_id)] = float(weights[land_cover == class_id].sum())
    dominant = max(cover_weights, key=lambda key: cover_weights[key])
    mix = ", ".join(
        f"{WORLDCOVER_CLASSES.get(key, 'Other')} {share * 100:.0f}%"
        for key, share in sorted(cover_weights.items(), key=lambda item: -item[1])
        if share >= 0.05
    )
    development_items.append(
        _evidence(
            "land_cover",
            "Land cover on the plot (2021)",
            WORLDCOVER_CLASSES.get(dominant, "Other"),
            "worldcover",
            Confidence.MEDIUM,
            detail=mix,
            data={
                "shares": {
                    WORLDCOVER_CLASSES.get(k, str(k)): round(v, 3) for k, v in cover_weights.items()
                }
            },
        )
    )

    if layers.has("building_cover"):
        table = layers.arrays["building_table"]
        minx, miny, maxx, maxy = polygon.bounds
        near = table[
            (table[:, 0] >= minx)
            & (table[:, 0] <= maxx)
            & (table[:, 1] >= miny)
            & (table[:, 1] <= maxy)
        ]
        on_plot = [row for row in near if polygon.contains(Point(float(row[0]), float(row[1])))]
        footprint = float(sum(row[2] for row in on_plot))
        plot_cover = min(1.0, footprint / area_m2)
        development_items.append(
            _evidence(
                "buildings_on_plot",
                "Buildings on the plot",
                f"{len(on_plot)} building{'s' if len(on_plot) != 1 else ''}, "
                f"{plot_cover * 100:.0f}% covered"
                if on_plot
                else "None mapped",
                "overture",
                Confidence.MEDIUM,
                detail="Counted by footprint centre. Recent construction may be missing.",
                data={"count": len(on_plot), "footprint_m2": round(footprint, 1)},
            )
        )
    d_rows, d_cols, disc = disc_mask(grid, lon, lat, NEIGHBOURHOOD_RADIUS_M)
    built_share = float(layers.arrays["built_share"][d_rows, d_cols][disc].mean())
    stage = development_stage(built_share)
    roof_note = ""
    if layers.has("building_cover"):
        roofs = float(layers.arrays["building_cover"][d_rows, d_cols][disc].mean())
        roof_note = f" Mapped building footprints cover {roofs * 100:.0f}% of the ground."
    development_items.append(
        _evidence(
            "neighbourhood_built",
            "Built-up land within 500 m (2021)",
            f"{stage} ({built_share * 100:.0f}% built-up)",
            "worldcover",
            Confidence.MEDIUM,
            detail="Share of land classed built-up by satellite around the plot." + roof_note,
            data={"built_share_pct": round(built_share * 100, 1), "stage": stage},
        )
    )
    flags.append(
        Flag(
            severity="info",
            title=stage,
            detail=(
                f"{built_share * 100:.0f}% of the land within 500 m was built-up in 2021. "
                + (
                    "The area is already built out."
                    if stage == "Established neighbourhood"
                    else "Construction has started around the plot but land is not built out."
                    if stage == "Developing fringe"
                    else "Little construction nearby; services and access need checking."
                )
            ),
        )
    )

    if layers.has("built_first_year"):
        d_rows, d_cols, disc = disc_mask(grid, lon, lat, 1000.0)
        first_year = np.nan_to_num(layers.arrays["built_first_year"][d_rows, d_cols][disc])
        cells = max(1, first_year.size)
        built_2019 = float(((first_year > 0) & (first_year <= 2019)).sum()) / cells
        built_now = float((first_year > 0).sum()) / cells
        growth = (built_now - built_2019) / built_2019 * 100 if built_2019 > 0.005 else None
        development_items.append(
            _evidence(
                "built_growth",
                "Built-up land within 1 km, 2019 to 2025",
                f"{built_2019 * 100:.0f}% to {built_now * 100:.0f}%"
                + (f" ({growth:+.0f}%)" if growth is not None else ""),
                "dynamic_world",
                Confidence.MEDIUM,
                detail="Share of land classed built-up by satellite in each year.",
                data={
                    "built_2019_pct": round(built_2019 * 100, 1),
                    "built_2025_pct": round(built_now * 100, 1),
                    "growth_pct": round(growth, 1) if growth is not None else None,
                },
            )
        )
        if growth is not None and growth >= 30 and built_now >= 0.05:
            flags.append(
                Flag(
                    severity="info",
                    title="Fast construction around the plot",
                    detail=(
                        f"Built-up land within 1 km grew from {built_2019 * 100:.0f}% to "
                        f"{built_now * 100:.0f}% between 2019 and 2025."
                    ),
                )
            )
    else:
        development_items.append(
            _missing(
                "built_growth",
                "Built-up land within 1 km, 2019 to 2025",
                "dynamic_world",
                "built_up_history_not_exported",
                "Run: mpi data ee-export --history, then restart the API.",
            )
        )
        gaps.append("Year-by-year construction growth around the plot: not yet exported.")

    # --- Access ---------------------------------------------------------------------
    access_items: list[Evidence] = []
    locality: str | None = None
    if context.has_osm:
        place = context.places.nearest(metric)
        if place is not None:
            locality = place[0]["name"]
        road = context.major_roads.nearest(metric)
        if road is not None:
            record, distance = road
            road_name = (
                " ".join(part for part in (record.get("ref"), record.get("name")) if part)
                or f"unnamed {record['kind']} road"
            )
            access_items.append(
                _evidence(
                    "nearest_major_road",
                    "Nearest highway or main road",
                    f"{road_name}, {_fmt_distance(distance)}",
                    "osm",
                    Confidence.MEDIUM,
                    detail="Straight-line distance, not the driving route.",
                    data={"distance_m": round(distance, 1), "kind": record["kind"]},
                )
            )
            if distance <= 500:
                flags.append(
                    Flag(
                        severity="positive",
                        title="Close to a main road",
                        detail=f"{road_name} is {_fmt_distance(distance)} away in a straight line.",
                    )
                )
            elif distance > 2000:
                flags.append(
                    Flag(
                        severity="caution",
                        title="Far from any main road",
                        detail=(
                            f"The nearest highway or main road ({road_name}) is "
                            f"{_fmt_distance(distance)} away. Check the approach road."
                        ),
                    )
                )
        for key, label_text, layer in (
            ("nearest_station", "Nearest railway station", context.stations),
            ("airport", "Airport", context.airports),
        ):
            match = layer.nearest(metric)
            if match is not None:
                access_items.append(
                    _evidence(
                        key,
                        label_text,
                        f"{match[0]['name']}, {_fmt_distance(match[1])}",
                        "osm",
                        Confidence.MEDIUM,
                        data={"distance_m": round(match[1], 1)},
                    )
                )
        nearby = context.amenities.within(metric, AMENITY_RADIUS_M)
        counts = {
            "hospitals": sum(1 for a in nearby if a["kind"] == "hospital"),
            "schools": sum(1 for a in nearby if a["kind"] == "school"),
            "colleges": sum(1 for a in nearby if a["kind"] in ("college", "university")),
        }
        access_items.append(
            _evidence(
                "amenities",
                "Mapped within 2 km",
                f"{counts['hospitals']} hospitals, {counts['schools']} schools, "
                f"{counts['colleges']} colleges",
                "osm",
                Confidence.LOW,
                detail="Community-mapped and incomplete, especially for schools.",
                data=counts,
            )
        )
    else:
        access_items.append(
            _missing(
                "nearest_major_road",
                "Road access and amenities",
                "osm",
                "osm_context_not_processed",
                "Run: mpi data osm-context",
            )
        )
        gaps.append("Road access and amenities: OSM context has not been processed.")

    # --- Projects -------------------------------------------------------------------
    projects: list[NearbyProject] = []
    for project, gap_m in context.project_distances(metric):
        if gap_m is not None and gap_m > 15_000:
            continue
        projects.append(
            NearbyProject(
                id=project.id,
                name=project.name,
                category=project.category,
                status=project.status,
                status_note=project.status_note.strip(),
                status_as_of=project.status_as_of,
                distance_km=round(gap_m / 1000, 2) if gap_m is not None else None,
                precision=project.precision,
                precision_note=project.precision_note.strip(),
                source_title=project.source_title,
                source_url=project.source_url,
            )
        )
    projects.sort(key=lambda item: (item.distance_km is None, item.distance_km or 0.0))
    close = [
        p
        for p in projects
        if p.distance_km is not None
        and p.distance_km * 1000 <= PROJECT_RADIUS_M
        and p.precision != "indicative"
    ]
    if close:
        names = "; ".join(f"{p.name} ({p.distance_km:.1f} km)" for p in close[:3])
        flags.append(
            Flag(
                severity="info",
                title=f"{len(close)} located project{'s' if len(close) != 1 else ''} within 5 km",
                detail=names + ". Statuses are dated; confirm before relying on them.",
            )
        )

    rera_items, rera_projects = _rera_evidence(context, metric, now.date(), flags, gaps)
    circle_items, circle_rates = _circle_rate_evidence(
        context, metric, area_m2, now.date(), flags, gaps
    )

    sections = [
        Section(key="flood", title="Modelled river flood", items=flood_items),
        Section(key="observed", title="Observed water", items=observed_items),
        Section(key="terrain", title="Terrain", items=terrain_items),
        Section(key="development", title="Development around the plot", items=development_items),
        Section(key="access", title="Access and amenities", items=access_items),
        Section(key="rera", title="Registered private projects (UP-RERA)", items=rera_items),
        Section(key="circle_rates", title="Official circle rate", items=circle_items),
    ]
    order = {"critical": 0, "caution": 1, "positive": 2, "info": 3}
    flags.sort(key=lambda flag: order[flag.severity])
    criticals = sum(1 for flag in flags if flag.severity == "critical")
    cautions = sum(1 for flag in flags if flag.severity == "caution")
    if criticals:
        headline = (
            f"{criticals} serious issue{'s' if criticals != 1 else ''} to resolve "
            "before going further."
        )
    elif cautions:
        headline = (
            f"No serious issue found; {cautions} point{'s' if cautions != 1 else ''} "
            "to check on site."
        )
    else:
        headline = "Nothing adverse found in the data available."

    return SiteReport(
        label=label,
        geometry=mapping(polygon),
        centroid=(round(lon, 6), round(lat, 6)),
        area_m2=round(area_m2, 1),
        locality=locality,
        rating=rating,
        headline=headline,
        flags=flags,
        flood_profile=profile,
        holding_risk=risk,
        sections=sections,
        projects=projects,
        rera_projects=rera_projects,
        circle_rates=circle_rates,
        gaps=[*gaps, *STANDING_GAPS],
        disclaimer=DISCLAIMER,
        generated_at=now,
    )


def format_area(area_m2: float) -> str:
    return _fmt_area(area_m2)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _rera_evidence(
    context: SiteContext,
    metric: BaseGeometry,
    today: date,
    flags: list[Flag],
    gaps: list[str],
) -> tuple[list[Evidence], list[NearbyReraProject]]:
    """Registered private projects around the plot, from the UP-RERA snapshot.

    Counts, statuses and warnings are fixed rules over the snapshot, not model output.
    """
    if context.rera is None:
        gaps.append("Registered private projects: the UP-RERA snapshot has not been downloaded.")
        return [
            _missing(
                "rera_nearby",
                "Registered projects within 2 km",
                "rera",
                "rera_snapshot_missing",
                "Run: mpi data rera-download",
            )
        ], []

    as_of = context.rera.retrieved_at.date()
    nearby = context.rera_layer.within_with_distance(metric, RERA_RADIUS_M)

    def completion(record: dict[str, Any]) -> date | None:
        value = record.get("declared_completion")
        return date.fromisoformat(value) if value else None

    counts = {
        status: sum(1 for record, _ in nearby if record["status"] == status)
        for status in RERA_STATUS_TEXT
    }
    types: dict[str, int] = {}
    for record, _ in nearby:
        types[record["project_type"]] = types.get(record["project_type"], 0) + 1
    unplaced = (
        f" {context.rera_unlocated} of the district's {len(context.rera.projects)} registered "
        "projects have no usable coordinates and are not counted."
        if context.rera_unlocated
        else ""
    )

    items: list[Evidence] = []
    if nearby:
        parts = [f"{counts[key]} {text}" for key, text in RERA_STATUS_TEXT.items() if counts[key]]
        value = f"{_plural(len(nearby), 'project')}: {', '.join(parts)}"
    else:
        value = "None"
    items.append(
        _evidence(
            "rera_nearby",
            "Registered projects within 2 km",
            value,
            "rera",
            Confidence.MEDIUM,
            detail=(
                "Locations are the coordinates promoters entered on the portal. Small plotted "
                "layouts and unregistered developments are not included." + unplaced
            ),
            data={"count": len(nearby), "by_status": counts, "by_type": types},
            as_of=as_of,
        )
    )
    if not nearby:
        return items, []

    horizon = date(today.year + RERA_PIPELINE_YEARS, today.month, min(today.day, 28))
    pipeline: list[tuple[dict[str, Any], float, date]] = []
    for record, gap in nearby:
        due = completion(record)
        if record["status"] == "ongoing" and due is not None and due <= horizon:
            pipeline.append((record, gap, due))
    pipeline.sort(key=lambda item: item[2])
    soonest = "; ".join(
        f"{record['name']} ({due:%b %Y}, {_fmt_distance(gap)})" for record, gap, due in pipeline[:3]
    )
    items.append(
        _evidence(
            "rera_pipeline",
            f"Due for completion in the next {RERA_PIPELINE_YEARS} years",
            _plural(len(pipeline), "project") if pipeline else "None declared",
            "rera",
            Confidence.MEDIUM,
            detail=(soonest + ". " if soonest else "")
            + "Dates are the promoters' own declarations and often slip.",
            data={"count": len(pipeline)},
            as_of=as_of,
        )
    )

    troubled = [
        (record, gap)
        for record, gap in nearby
        if record["qpr_default"] or record["status"] == "deregistered"
    ]
    items.append(
        _evidence(
            "rera_warnings",
            "Nearby projects with a regulator warning",
            _plural(len(troubled), "project") if troubled else "None",
            "rera",
            Confidence.HIGH,
            detail=(
                "Projects de-registered, or marked by UP-RERA as having missed quarterly "
                "progress reports. A project past its declared completion date is not counted: "
                "UP-RERA's completed list cannot be read in full, so many of those are finished."
            ),
            data={
                "count": len(troubled),
                "qpr_default": sum(1 for record, _ in nearby if record["qpr_default"]),
                "past_declared_completion": counts["past_declared_completion"],
                "deregistered": counts["deregistered"],
            },
            as_of=as_of,
        )
    )

    flags.append(
        Flag(
            severity="info",
            title=f"{_plural(len(nearby), 'registered private project')} within 2 km",
            detail=(
                f"{counts['ongoing']} ongoing, {len(pipeline)} due within "
                f"{RERA_PIPELINE_YEARS} years by the promoters' own dates. "
                f"Source: UP-RERA portal, {as_of:%d %b %Y}."
            ),
        )
    )
    for record, gap in nearby:
        if gap > RERA_ADJACENT_M:
            break
        problems = []
        if record["status"] == "deregistered":
            problems.append(RERA_STATUS_TEXT["deregistered"])
        if record["qpr_default"]:
            problems.append("marked by UP-RERA for missing quarterly progress reports")
        if problems and record["status"] == "past_declared_completion":
            problems.append(RERA_STATUS_TEXT["past_declared_completion"])
        if problems:
            flags.append(
                Flag(
                    severity="caution",
                    title=f"Next to a RERA project with a regulator warning: {record['name']}",
                    detail=(
                        f"{record['registration_no']} is {_fmt_distance(gap)} away and is "
                        f"{' and '.join(problems)}. If the plot is part of this project, check "
                        "its record on the UP-RERA portal before paying anything."
                    ),
                )
            )
            break

    listed = [
        NearbyReraProject(
            registration_no=record["registration_no"],
            name=record["name"],
            promoter=record["promoter"],
            project_type=record["project_type"],
            status=record["status"],
            qpr_default=record["qpr_default"],
            declared_completion=completion(record),
            project_complaints=record.get("project_complaints"),
            distance_km=round(gap / 1000, 2),
            location_check=record["location_check"],
            source_url=record.get("source_url"),
        )
        for record, gap in nearby[:RERA_LIST_LIMIT]
    ]
    return items, listed


def format_inr(value: float) -> str:
    """Rupees in Indian units: ₹4.20 crore, ₹18.50 lakh, ₹45,000."""
    if value >= 1e7:
        return f"₹{value / 1e7:.2f} crore"
    if value >= 1e5:
        return f"₹{value / 1e5:.2f} lakh"
    return f"₹{value:,.0f}"


def _circle_rate_evidence(
    context: SiteContext,
    metric: BaseGeometry,
    area_m2: float,
    today: date,
    flags: list[Flag],
    gaps: list[str],
) -> tuple[list[Evidence], list[NearbyCircleRate]]:
    """Circle rates of listed localities near the plot, from the IGRS valuation lists.

    The list gives rates by named locality, not by map position, so the nearest located
    name is a guide to the applicable rate, never a determination of it.
    """
    snapshot = context.circle_rates
    if snapshot is None or not snapshot.lists:
        gaps.append("Circle rate: no IGRS valuation list has been read yet.")
        return [
            _missing(
                "circle_nearest",
                "Circle rate of the nearest listed locality",
                "circle_rates",
                "circle_rates_missing",
                "Save a RateList_*.pdf from igrsup.gov.in in data/raw/igrs, then run: "
                "mpi data circle-rates",
            )
        ], []

    effective = min(item.effective_from for item in snapshot.lists)
    offices = ", ".join(sorted({item.office for item in snapshot.lists}))
    coverage = (
        f"Lists read: {offices} (in force since {effective:%d %b %Y}). Areas under other "
        "sub-registrar offices are not covered yet."
    )
    nearby = [
        (record, gap)
        for record, gap in context.circle_layer.within_with_distance(metric, CIRCLE_RADIUS_M)
        if record.get("land_rate")
    ]
    if not nearby:
        gaps.append(
            "Circle rate: no listed locality has a confirmed map position near the plot. Look up "
            "the mohalla or village named in the deed with the circle-rate lookup."
        )
        return [
            _evidence(
                "circle_nearest",
                "Circle rate for this plot",
                "Enter the deed's locality under Check a deal",
                "circle_rates",
                Confidence.UNAVAILABLE,
                detail=(
                    f"{coverage} The list names localities, not map positions. Matching names "
                    "to the map is unreliable here (the same village name recurs across the "
                    "district), so no listed locality is assumed to be the plot's. The "
                    "rate that applies is the one for the locality named in the deed."
                ),
                as_of=effective,
            )
        ], []

    record, gap = nearby[0]
    rate = float(record["land_rate"])
    geocoded = record["location_method"] == "geocoded"
    confidence = Confidence.LOW if geocoded or gap > CIRCLE_CLOSE_M else Confidence.MEDIUM
    placed_by = (
        "placed by a name search, which can pick a same-named place"
        if geocoded
        else f"placed at the OpenStreetMap place '{record['location_match']}'"
    )
    ward = record.get("ward_or_pargana") or "ward not read"
    klass = record.get("area_class") or "unclassified"
    value = rate * round(area_m2, 1)  # the area the report shows
    items = [
        _evidence(
            "circle_nearest",
            "Circle rate of the nearest listed locality",
            f"{format_inr(rate)} per m² — {record['name_en']} ({record['name_hi']}), "
            f"{_fmt_distance(gap)} away",
            "circle_rates",
            confidence,
            detail=(
                f"V-code {record['v_code']}, {klass}, {ward}, {record['office']} office; "
                f"{placed_by}. The rate that applies is the one for the mohalla or village "
                f"named in the sale deed. {coverage}"
            ),
            data={"v_code": record["v_code"], "land_rate": rate, "distance_m": round(gap)},
            as_of=effective,
        ),
        _evidence(
            "circle_land_value",
            "Minimum land value at that rate",
            f"{format_inr(value)} for {_fmt_area(area_m2)}",
            "circle_rates",
            confidence,
            detail=(
                "Rate × plot area, land only. Stamp duty is charged on the higher of this and "
                "the agreed price. The list's own rules add to it for road frontage, corner "
                "plots, buildings and commercial use. It is not a market price."
            ),
            data={"value_inr": round(value), "area_m2": round(area_m2, 1)},
            as_of=effective,
        ),
    ]
    rates = sorted(float(r["land_rate"]) for r, _ in nearby)
    items.append(
        _evidence(
            "circle_range",
            "Range among listed localities within 1.5 km",
            f"{format_inr(rates[0])} – {format_inr(rates[-1])} per m² "
            f"({len(rates)} {'locality' if len(rates) == 1 else 'localities'})",
            "circle_rates",
            Confidence.LOW,
            detail="How much the applicable rate could differ if the plot's locality is "
            "another nearby name.",
            data={"min": rates[0], "max": rates[-1], "count": len(rates)},
            as_of=effective,
        )
    )
    road = record.get("road_rates") or []
    if road:
        top = max(road, key=lambda item: item["land_rate"])
        items.append(
            _evidence(
                "circle_road",
                "Higher rate for plots on a listed main road",
                f"Up to {format_inr(top['land_rate'])} per m²",
                "circle_rates",
                Confidence.MEDIUM,
                detail=f"{record['name_en']} is also listed under a road stretch: "
                f"{top['segment']}. Plots fronting it are valued at the road rate.",
                data={"road_rates": road},
                as_of=effective,
            )
        )

    before_anniversary = (today.month, today.day) < (effective.month, effective.day)
    age = today.year - effective.year - before_anniversary
    stale = (
        f" The list has not been revised for {age} years, so it is likely well below "
        "today's prices."
        if age >= CIRCLE_STALE_YEARS
        else ""
    )
    flags.append(
        Flag(
            severity="info",
            title=f"Circle rate near the plot: about {format_inr(rate)} per m²",
            detail=(
                f"Nearest listed locality {record['name_en']} ({_fmt_distance(gap)}); "
                f"minimum land value {format_inr(value)}.{stale}"
            ),
        )
    )
    listed = [
        NearbyCircleRate(
            v_code=r["v_code"],
            name_en=r["name_en"],
            name_hi=r["name_hi"],
            office=r["office"],
            area_class=r.get("area_class"),
            ward_or_pargana=r.get("ward_or_pargana"),
            land_rate=float(r["land_rate"]),
            shop_land_rate=(r.get("commercial") or {}).get("shop_land"),
            road_rates=r.get("road_rates") or [],
            distance_km=round(d / 1000, 2),
            location_method=r["location_method"],
        )
        for r, d in nearby[:CIRCLE_LIST_LIMIT]
    ]
    return items, listed
