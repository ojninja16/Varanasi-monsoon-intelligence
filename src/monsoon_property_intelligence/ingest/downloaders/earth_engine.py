from __future__ import annotations

import math
from importlib import import_module
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from monsoon_property_intelligence.config import CityConfig, Settings, SourceRegistry
from monsoon_property_intelligence.ingest.manifest import create_manifest


class EarthEngineExportSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_key: str
    artifact_name: str
    asset_id: str
    asset_type: Literal["image", "image_collection"]
    bands: list[str] = Field(min_length=1)
    scale_m: int = Field(gt=0)
    resampling: Literal["nearest", "bilinear"]
    operation: Literal["select", "terrain_slope", "s1_flood_frequency", "dw_built_first_year"] = (
        "select"
    )
    optional: bool = False


def build_export_specs() -> list[EarthEngineExportSpec]:
    return [
        EarthEngineExportSpec(
            source_key="esa_worldcover",
            artifact_name="esa_worldcover_2021_v200.tif",
            asset_id="ESA/WorldCover/v200",
            asset_type="image_collection",
            bands=["Map"],
            scale_m=10,
            resampling="nearest",
        ),
        EarthEngineExportSpec(
            source_key="jrc_global_surface_water",
            artifact_name="jrc_surface_water_v1_4.tif",
            asset_id="JRC/GSW1_4/GlobalSurfaceWater",
            asset_type="image",
            bands=["occurrence", "seasonality"],
            scale_m=30,
            resampling="nearest",
        ),
        EarthEngineExportSpec(
            source_key="copernicus_dem",
            artifact_name="copernicus_dem_glo30.tif",
            asset_id="COPERNICUS/DEM/GLO30_2024_1",
            asset_type="image_collection",
            bands=["DEM"],
            scale_m=30,
            resampling="bilinear",
        ),
        EarthEngineExportSpec(
            source_key="copernicus_dem",
            artifact_name="copernicus_dem_slope.tif",
            asset_id="COPERNICUS/DEM/GLO30_2024_1",
            asset_type="image_collection",
            bands=["slope"],
            scale_m=30,
            resampling="bilinear",
            operation="terrain_slope",
        ),
        EarthEngineExportSpec(
            source_key="sentinel1_flood_history",
            artifact_name="sentinel1_flood_frequency.tif",
            asset_id="COPERNICUS/S1_GRD",
            asset_type="image_collection",
            bands=["years_flooded", "years_observed"],
            scale_m=20,
            resampling="nearest",
            operation="s1_flood_frequency",
            optional=True,
        ),
        EarthEngineExportSpec(
            source_key="dynamic_world_built_up",
            artifact_name="dynamic_world_built_first_year.tif",
            asset_id="GOOGLE/DYNAMICWORLD/V1",
            asset_type="image_collection",
            bands=["first_built_year"],
            scale_m=20,
            resampling="nearest",
            operation="dw_built_first_year",
            optional=True,
        ),
    ]


HISTORY_YEARS = tuple(range(2016, 2026))
S1_WATER_THRESHOLD_DB = -16.0
S1_DROP_THRESHOLD_DB = 3.0
S1_MIN_MONSOON_SCENES = 3
DW_BUILT_PROBABILITY = 0.5


def buffered_region(city: CityConfig) -> list[list[float]]:
    bbox = city.pilot_bbox
    latitude = (bbox.south + bbox.north) / 2
    latitude_delta = city.data_buffer_m / 111_320
    longitude_delta = city.data_buffer_m / (111_320 * math.cos(math.radians(latitude)))
    west = bbox.west - longitude_delta
    east = bbox.east + longitude_delta
    south = bbox.south - latitude_delta
    north = bbox.north + latitude_delta
    return [
        [west, south],
        [east, south],
        [east, north],
        [west, north],
        [west, south],
    ]


def export_all(
    output_dir: Path,
    city: CityConfig,
    settings: Settings,
    registry: SourceRegistry,
    only: set[str] | None = None,
) -> list[Path]:
    if not settings.ee_project:
        raise RuntimeError("EE_PROJECT must be set before Earth Engine export")

    ee: Any = import_module("ee")
    httpx: Any = import_module("httpx")
    ee.Initialize(project=settings.ee_project)
    output_dir.mkdir(parents=True, exist_ok=True)
    region = buffered_region(city)
    exported: list[Path] = []

    with httpx.Client(follow_redirects=True, timeout=300) as client:
        for spec in build_export_specs():
            if only is not None and spec.artifact_name not in only:
                continue
            image = _build_image(ee, spec, region)
            parameters = {
                "name": spec.artifact_name.removesuffix(".tif"),
                "region": region,
                "scale": spec.scale_m,
                "crs": city.storage_crs,
                "format": "GEO_TIFF",
                "filePerBand": False,
            }
            url = image.getDownloadURL(dict(parameters))
            destination = output_dir / spec.artifact_name
            temporary = destination.with_suffix(f"{destination.suffix}.part")
            with client.stream("GET", url) as response:
                if response.is_error:
                    response.read()
                    detail = response.text[:2_000]
                    raise RuntimeError(
                        f"Earth Engine download failed for {spec.artifact_name} "
                        f"(HTTP {response.status_code}): {detail}"
                    )
                with temporary.open("wb") as output:
                    for chunk in response.iter_bytes():
                        output.write(chunk)
            if temporary.stat().st_size == 0:
                temporary.unlink(missing_ok=True)
                raise RuntimeError(f"Earth Engine returned an empty artifact for {spec.source_key}")
            temporary.replace(destination)
            create_manifest(
                destination,
                spec.source_key,
                registry,
                {
                    **parameters,
                    "asset_id": spec.asset_id,
                    "bands": spec.bands,
                    "resampling": spec.resampling,
                    "operation": spec.operation,
                },
            )
            exported.append(destination)
    return exported


def _build_image(
    ee: Any, spec: EarthEngineExportSpec, region: list[list[float]] | None = None
) -> Any:
    if spec.operation == "s1_flood_frequency":
        return _s1_flood_frequency(ee, spec, region)
    if spec.operation == "dw_built_first_year":
        return _dw_built_first_year(ee, spec, region)

    if spec.asset_type == "image_collection":
        collection = ee.ImageCollection(spec.asset_id)
        image = collection.mosaic()
        if spec.resampling == "bilinear" or spec.operation == "terrain_slope":
            # A mosaic defaults to a 1-degree WGS84 projection. Resampling or computing
            # slope in that projection interpolates across whole degrees and returns a
            # featureless plane, so restore the native projection first.
            image = image.setDefaultProjection(collection.first().projection())
    else:
        image = ee.Image(spec.asset_id)

    if spec.operation == "terrain_slope":
        dem = image.select("DEM").resample("bilinear")
        return ee.Terrain.slope(dem).rename("slope")

    selected = image.select(spec.bands)
    if spec.resampling == "bilinear":
        return selected.resample("bilinear")
    return selected


def _region_geometry(ee: Any, region: list[list[float]] | None) -> Any:
    if region is None:
        raise RuntimeError("a region is required for time-series exports")
    return ee.Geometry.Polygon([region], None, False)


def _s1_flood_frequency(
    ee: Any, spec: EarthEngineExportSpec, region: list[list[float]] | None
) -> Any:
    """Count monsoons (2016-2025) in which open water appeared on normally dry land.

    Per year: the 10th-percentile VV backscatter of the 15 Jul - 15 Oct scenes must be
    below the open-water threshold and at least 3 dB below that year's dry-season
    median. Persistent water (JRC seasonality >= 10 months) is excluded.

    Radar sees open standing water. It also flags flooded paddy, and it misses water
    under roofs and dense canopy, so the count under-reports in dense built-up areas.
    """
    geometry = _region_geometry(ee, region)
    collection = (
        ee.ImageCollection(spec.asset_id)
        .filterBounds(geometry)
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
        .select("VV")
    )
    persistent = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("seasonality").unmask(0).gte(10)
    flooded_years = []
    observed_years = []
    for year in HISTORY_YEARS:
        monsoon = collection.filterDate(f"{year}-07-15", f"{year}-10-15")
        dry = collection.filterDate(f"{year}-01-15", f"{year}-04-15")
        observed = (
            monsoon.count().unmask(0).gte(S1_MIN_MONSOON_SCENES).And(dry.count().unmask(0).gte(1))
        )
        low = monsoon.reduce(ee.Reducer.percentile([10])).focalMedian(30, "circle", "meters")
        reference = dry.median().focalMedian(30, "circle", "meters")
        flooded = (
            low.lt(S1_WATER_THRESHOLD_DB)
            .And(reference.subtract(low).gt(S1_DROP_THRESHOLD_DB))
            .unmask(0)
            .And(persistent.Not())
            .And(observed)
        )
        flooded_years.append(flooded.rename("years_flooded").toByte())
        observed_years.append(observed.rename("years_observed").toByte())
    years_flooded = ee.ImageCollection(flooded_years).sum().rename("years_flooded")
    years_observed = ee.ImageCollection(observed_years).sum().rename("years_observed")
    return years_flooded.addBands(years_observed).toByte()


def _dw_built_first_year(
    ee: Any, spec: EarthEngineExportSpec, region: list[list[float]] | None
) -> Any:
    """First year (2016-2025) each cell was classed built-up and has stayed built-up.

    A cell counts as built in a year when its mean Dynamic World 'built' probability
    for that calendar year exceeds 0.5. Cells not built in the latest year are 0.
    """
    geometry = _region_geometry(ee, region)
    collection = ee.ImageCollection(spec.asset_id).filterBounds(geometry).select("built")
    yearly = []
    latest = None
    for year in HISTORY_YEARS:
        built = (
            collection.filterDate(f"{year}-01-01", f"{year + 1}-01-01")
            .mean()
            .gt(DW_BUILT_PROBABILITY)
        )
        yearly.append(built.selfMask().multiply(year).rename("first_built_year").toInt16())
        latest = built
    first = ee.ImageCollection(yearly).min()
    return first.updateMask(latest).unmask(0).toUint16().rename("first_built_year")
