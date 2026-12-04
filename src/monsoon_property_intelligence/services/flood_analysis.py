from __future__ import annotations

from datetime import UTC, date, datetime

from pydantic import BaseModel, ConfigDict

from monsoon_property_intelligence.database.building_query import BuildingMatch
from monsoon_property_intelligence.database.environment_query import EnvironmentSample
from monsoon_property_intelligence.database.flood_query import FloodPointSample
from monsoon_property_intelligence.database.hydrology import HydrologyMatch
from monsoon_property_intelligence.domain.models import Confidence, ExposureFact, RatingResult
from monsoon_property_intelligence.rating.policy import (
    RETURN_PERIODS,
    flood_depth_field,
    rate_exposure,
)

JRC_SOURCE_DATE = date(2026, 1, 12)
JRC_SOURCE_KEY = "jrc_river_flood_hazard"
OVERTURE_SOURCE_DATE = date(2026, 8, 19)
OSM_SOURCE_DATE = date(2026, 9, 23)
WORLDCOVER_SOURCE_DATE = date(2021, 12, 31)
SURFACE_WATER_SOURCE_DATE = date(2021, 12, 31)
DEM_SOURCE_DATE = date(2024, 7, 1)
WORLDCOVER_CLASSES = {
    10: "Tree cover",
    20: "Shrubland",
    30: "Grassland",
    40: "Cropland",
    50: "Built-up",
    60: "Bare / sparse vegetation",
    70: "Snow and ice",
    80: "Permanent water bodies",
    90: "Herbaceous wetland",
    95: "Mangroves",
    100: "Moss and lichen",
}


class FloodPointReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    latitude: float
    longitude: float
    facts: list[ExposureFact]
    rating: RatingResult


def analyze_flood_sample(
    sample: FloodPointSample,
    latitude: float,
    longitude: float,
    building: BuildingMatch | None = None,
    hydrology: HydrologyMatch | None = None,
    environment: EnvironmentSample | None = None,
    observed_water: HydrologyMatch | None = None,
) -> FloodPointReport:
    computed_at = datetime.now(UTC)
    facts: list[ExposureFact] = []
    quality_reason = _quality_failure(sample)

    for period in RETURN_PERIODS:
        field_name = flood_depth_field(period)
        if quality_reason:
            fact = _unavailable_fact(field_name, quality_reason, computed_at)
        elif period not in sample.covered_periods:
            fact = _unavailable_fact(field_name, "outside_ingested_raster_coverage", computed_at)
        else:
            fact = ExposureFact(
                field_name=field_name,
                value=sample.depths_m.get(period) or 0.0,
                unit="m",
                source_dataset=JRC_SOURCE_KEY,
                source_date=JRC_SOURCE_DATE,
                confidence=Confidence.LOW,
                method="point_sample_nodata_as_no_modeled_inundation",
                resolution_m=90,
                computed_at=computed_at,
            )
        facts.append(fact)

    facts.append(_building_fact(building, computed_at))
    facts.append(_hydrology_fact(hydrology, computed_at))
    facts.extend(_environment_facts(environment, observed_water, computed_at))

    fact_map = {
        fact.field_name: fact for fact in facts if fact.field_name.startswith("flood_depth_rp")
    }
    return FloodPointReport(
        latitude=latitude,
        longitude=longitude,
        facts=facts,
        rating=rate_exposure(fact_map),
    )


def _quality_failure(sample: FloodPointSample) -> str | None:
    if sample.permanent_water:
        return "point_is_permanent_water"
    if sample.spurious_depth:
        return "point_intersects_spurious_depth_mask"
    return None


def _unavailable_fact(
    field_name: str,
    reason: str,
    computed_at: datetime,
) -> ExposureFact:
    return ExposureFact(
        field_name=field_name,
        source_dataset=JRC_SOURCE_KEY,
        source_date=JRC_SOURCE_DATE,
        confidence=Confidence.UNAVAILABLE,
        method="point_sample",
        resolution_m=90,
        missing_reason=reason,
        computed_at=computed_at,
    )


def _building_fact(building: BuildingMatch | None, computed_at: datetime) -> ExposureFact:
    if building is None:
        return ExposureFact(
            field_name="building_footprint",
            source_dataset="overture_buildings",
            source_date=OVERTURE_SOURCE_DATE,
            confidence=Confidence.UNAVAILABLE,
            method="containing_or_nearest_within_50m",
            missing_reason="no_building_within_50m",
            computed_at=computed_at,
        )
    confidence = (
        Confidence.HIGH
        if building.match_method == "contains_point"
        else Confidence.MEDIUM
        if building.distance_m <= 10
        else Confidence.LOW
    )
    return ExposureFact(
        field_name="building_footprint",
        value={
            "building_id": building.building_id,
            "area_m2": round(building.footprint_area_m2, 1),
            "distance_m": round(building.distance_m, 1),
            "match_method": building.match_method,
        },
        unit="m2",
        source_dataset="overture_buildings",
        source_date=OVERTURE_SOURCE_DATE,
        confidence=confidence,
        method="containing_or_nearest_within_50m",
        computed_at=computed_at,
    )


def _hydrology_fact(hydrology: HydrologyMatch | None, computed_at: datetime) -> ExposureFact:
    if hydrology is None:
        return ExposureFact(
            field_name="nearest_mapped_hydrology",
            source_dataset="osm_transportation_hydrology",
            source_date=OSM_SOURCE_DATE,
            confidence=Confidence.UNAVAILABLE,
            method="nearest_osm_way",
            missing_reason="no_mapped_hydrology",
            computed_at=computed_at,
        )
    return ExposureFact(
        field_name="nearest_mapped_hydrology",
        value={
            "feature_id": hydrology.feature_id,
            "feature_type": hydrology.feature_type,
            "name": hydrology.name,
            "distance_m": round(hydrology.distance_m, 1),
        },
        unit="m",
        source_dataset="osm_transportation_hydrology",
        source_date=OSM_SOURCE_DATE,
        confidence=Confidence.MEDIUM,
        method="nearest_osm_way",
        computed_at=computed_at,
    )


def _environment_facts(
    environment: EnvironmentSample | None,
    observed_water: HydrologyMatch | None,
    computed_at: datetime,
) -> list[ExposureFact]:
    return [
        _land_use_fact(environment, computed_at),
        _observed_water_fact(environment, observed_water, computed_at),
        _terrain_fact(environment, computed_at),
    ]


def _land_use_fact(
    environment: EnvironmentSample | None,
    computed_at: datetime,
) -> ExposureFact:
    class_id = environment.worldcover_class if environment else None
    if class_id is None or class_id not in WORLDCOVER_CLASSES:
        return _context_unavailable(
            "land_use_class",
            "esa_worldcover",
            WORLDCOVER_SOURCE_DATE,
            "worldcover_point_sample",
            "worldcover_class_unavailable",
            computed_at,
            10,
        )
    return ExposureFact(
        field_name="land_use_class",
        value={"class_id": class_id, "class_name": WORLDCOVER_CLASSES[class_id]},
        source_dataset="esa_worldcover",
        source_date=WORLDCOVER_SOURCE_DATE,
        confidence=Confidence.MEDIUM,
        method="worldcover_point_sample",
        resolution_m=10,
        computed_at=computed_at,
    )


def _observed_water_fact(
    environment: EnvironmentSample | None,
    observed_water: HydrologyMatch | None,
    computed_at: datetime,
) -> ExposureFact:
    if observed_water is None:
        return _context_unavailable(
            "nearest_observed_water",
            "jrc_global_surface_water",
            SURFACE_WATER_SOURCE_DATE,
            "occurrence_gt_zero_polygon_distance",
            "observed_water_unavailable",
            computed_at,
            30,
        )
    return ExposureFact(
        field_name="nearest_observed_water",
        value={
            "distance_m": round(observed_water.distance_m, 1),
            "occurrence_pct_at_point": (
                round(environment.surface_water_occurrence_pct, 1)
                if environment and environment.surface_water_occurrence_pct is not None
                else 0.0
            ),
            "seasonality_months_at_point": (
                round(environment.surface_water_seasonality_months, 1)
                if environment and environment.surface_water_seasonality_months is not None
                else 0.0
            ),
        },
        unit="m",
        source_dataset="jrc_global_surface_water",
        source_date=SURFACE_WATER_SOURCE_DATE,
        confidence=Confidence.MEDIUM,
        method="occurrence_gt_zero_polygon_distance",
        resolution_m=30,
        computed_at=computed_at,
    )


def _terrain_fact(
    environment: EnvironmentSample | None,
    computed_at: datetime,
) -> ExposureFact:
    if environment is None or environment.elevation_m is None or environment.slope_degrees is None:
        return _context_unavailable(
            "elevation_and_slope",
            "copernicus_dem",
            DEM_SOURCE_DATE,
            "point_sample",
            "terrain_sample_unavailable",
            computed_at,
            30,
        )
    return ExposureFact(
        field_name="elevation_and_slope",
        value={
            "elevation_m": round(environment.elevation_m, 1),
            "slope_degrees": round(environment.slope_degrees, 2),
        },
        source_dataset="copernicus_dem",
        source_date=DEM_SOURCE_DATE,
        confidence=Confidence.MEDIUM,
        method="point_sample_ee_terrain_slope",
        resolution_m=30,
        computed_at=computed_at,
    )


def _context_unavailable(
    field_name: str,
    source_dataset: str,
    source_date: date,
    method: str,
    reason: str,
    computed_at: datetime,
    resolution_m: float,
) -> ExposureFact:
    return ExposureFact(
        field_name=field_name,
        source_dataset=source_dataset,
        source_date=source_date,
        confidence=Confidence.UNAVAILABLE,
        method=method,
        resolution_m=resolution_m,
        missing_reason=reason,
        computed_at=computed_at,
    )
