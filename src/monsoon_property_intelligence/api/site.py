"""Site-screening API: plot reports, batch screening, map layers and the project register.

These endpoints read local raster and vector files only. They do not need PostGIS.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from shapely.geometry import mapping, shape

from monsoon_property_intelligence.config import get_city_config, get_settings
from monsoon_property_intelligence.site.analysis import (
    DEFAULT_HORIZON_YEARS,
    PlotError,
    SiteReport,
    analyze_plot,
    circle_polygon,
)
from monsoon_property_intelligence.site.context import SiteContext, load_context
from monsoon_property_intelligence.site.deal import (
    DealCheck,
    DealError,
    DealRules,
    DealTerms,
    check_deal,
    load_deal_rules,
)
from monsoon_property_intelligence.site.grid import build_area_grid
from monsoon_property_intelligence.site.layers import (
    OPTIONAL_LAYERS,
    LayerPaths,
    MissingSourceError,
    SiteLayers,
    get_layers,
)
from monsoon_property_intelligence.site.overlays import available_overlays, render_overlay

router = APIRouter(prefix="/site", tags=["site screening"])

MAX_BATCH_ROWS = 2000


def layer_paths() -> LayerPaths:
    settings = get_settings()
    return LayerPaths(
        raw_dir=settings.raw_data_dir,
        processed_dir=settings.processed_data_dir,
        derived_dir=settings.derived_data_dir,
    )


def site_layers() -> SiteLayers:
    try:
        return get_layers(layer_paths())
    except MissingSourceError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@lru_cache
def site_context() -> SiteContext:
    settings = get_settings()
    bbox = get_city_config().pilot_bbox
    return load_context(
        settings.processed_data_dir,
        settings.mpi_config_dir,
        (bbox.west + bbox.east) / 2,
        (bbox.south + bbox.north) / 2,
        raw_dir=settings.raw_data_dir,
    )


@lru_cache
def _area_grid() -> dict[str, Any]:
    return build_area_grid(site_layers(), get_city_config().pilot_bbox)


@lru_cache(maxsize=32)
def _overlay_png(key: str) -> bytes:
    return render_overlay(site_layers(), key)


class PlotRequest(BaseModel):
    geometry: dict[str, Any] | None = Field(
        default=None, description="GeoJSON Polygon in longitude/latitude"
    )
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    radius_m: float = Field(default=30, ge=5, le=1000)
    label: str = Field(default="Untitled plot", max_length=120)
    horizon_years: int = Field(default=DEFAULT_HORIZON_YEARS, ge=1, le=50)


class BatchRow(BaseModel):
    id: str = Field(max_length=120)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    radius_m: float = Field(default=30, ge=5, le=1000)


class BatchRequest(BaseModel):
    rows: list[BatchRow] = Field(min_length=1, max_length=MAX_BATCH_ROWS)
    horizon_years: int = Field(default=DEFAULT_HORIZON_YEARS, ge=1, le=50)


def _check_bounds(longitude: float, latitude: float) -> None:
    bbox = get_city_config().pilot_bbox
    if not (bbox.west <= longitude <= bbox.east and bbox.south <= latitude <= bbox.north):
        raise PlotError("outside the Varanasi pilot bounds")


def _report(request: PlotRequest) -> SiteReport:
    context = site_context()
    if request.geometry is not None:
        try:
            polygon = shape(request.geometry)
        except Exception as error:  # shapely raises several types for malformed GeoJSON
            raise PlotError("the plot geometry is not valid GeoJSON") from error
    elif request.latitude is not None and request.longitude is not None:
        polygon = circle_polygon(context, request.longitude, request.latitude, request.radius_m)
    else:
        raise PlotError("send either a polygon geometry or a latitude and longitude")
    if polygon.is_empty:
        raise PlotError("the plot geometry is empty")
    centroid = polygon.centroid
    _check_bounds(float(centroid.x), float(centroid.y))
    return analyze_plot(polygon, site_layers(), context, request.label, request.horizon_years)


@router.get("/status")
def status() -> dict[str, Any]:
    layers = site_layers()
    context = site_context()
    bbox = get_city_config().pilot_bbox
    pending = []
    if layers.meta.get("terrain_problem"):
        pending.append(
            {
                "key": "terrain",
                "title": "Low-spot and drainage check",
                "reason": "The stored elevation file is a smooth plane, not terrain.",
                "fix": "mpi data ee-export --only copernicus_dem_glo30.tif",
            }
        )
    titles = {
        "s1_flood_years": "Year-by-year monsoon flooding from radar",
        "built_first_year": "Year-by-year construction growth",
    }
    for key in OPTIONAL_LAYERS:
        if not layers.has(key):
            pending.append(
                {
                    "key": key,
                    "title": titles[key],
                    "reason": "Not exported from Earth Engine yet.",
                    "fix": "mpi data ee-export --history",
                }
            )
    if not context.has_osm:
        pending.append(
            {
                "key": "osm_context",
                "title": "Road access, localities and amenities",
                "reason": "OSM context has not been processed.",
                "fix": "mpi data osm-context",
            }
        )
    if context.rera is None:
        pending.append(
            {
                "key": "rera",
                "title": "Registered private projects (UP-RERA)",
                "reason": "The UP-RERA snapshot has not been downloaded.",
                "fix": "mpi data rera-download",
            }
        )
    if context.circle_rates is None:
        pending.append(
            {
                "key": "circle_rates",
                "title": "Official circle rates (IGRS UP)",
                "reason": "No IGRS valuation list has been read yet.",
                "fix": "Save RateList_*.pdf in data/raw/igrs, then: mpi data circle-rates",
            }
        )
    return {
        "city": get_city_config().city,
        "bounds": [[bbox.south, bbox.west], [bbox.north, bbox.east]],
        "overlays": available_overlays(layers),
        "pending": pending,
        "projects": len(context.register.projects) if context.register else 0,
        "rera_projects": len(context.rera_layer.records),
        "circle_rate_localities": len(context.circle_layer.records),
    }


@router.get("/overlays/{key}.png")
def overlay(key: str) -> Response:
    try:
        payload = _overlay_png(key)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="unknown overlay") from error
    return Response(
        content=payload, media_type="image/png", headers={"Cache-Control": "max-age=3600"}
    )


@router.get("/grid")
def area_grid() -> dict[str, Any]:
    return _area_grid()


@router.get("/projects")
def projects() -> dict[str, Any]:
    context = site_context()
    if context.register is None:
        return {"compiled_on": None, "method": None, "projects": []}
    items = []
    for project in context.register.projects:
        geometry = context.project_geometry_lonlat(project.id)
        items.append(
            {
                **project.model_dump(mode="json", exclude={"geometry"}),
                "geometry": mapping(geometry) if geometry is not None else None,
            }
        )
    return {
        "compiled_on": context.register.compiled_on,
        "method": context.register.method.strip(),
        "projects": items,
    }


@router.get("/rera")
def rera_projects() -> dict[str, Any]:
    """UP-RERA projects with usable coordinates, plus a count of those without."""
    context = site_context()
    if context.rera is None:
        return {"retrieved_at": None, "source": None, "unlocated": 0, "projects": []}
    return {
        "retrieved_at": context.rera.retrieved_at.isoformat(),
        "source": context.rera.source,
        "method": context.rera.method,
        "unlocated": context.rera_unlocated,
        "projects": context.rera_layer.records,
    }


@router.get("/circle-rates")
def circle_rates() -> dict[str, Any]:
    """Listed localities with a map position and rates, plus what the lists cover."""
    context = site_context()
    snapshot = context.circle_rates
    if snapshot is None:
        return {"built_at": None, "lists": [], "unlocated": 0, "issues": 0, "localities": []}
    return {
        "built_at": snapshot.built_at.isoformat(),
        "source": snapshot.source,
        "method": snapshot.method,
        "lists": [item.model_dump(mode="json") for item in snapshot.lists],
        "unlocated": context.circle_unlocated,
        "issues": len(snapshot.issues),
        "localities": context.circle_layer.records,
    }


@router.get("/circle-rates/search")
def circle_rate_search(q: str) -> dict[str, Any]:
    """Listed localities matching a name or V-code, placed on the map or not."""
    from monsoon_property_intelligence.ingest.processors.igrs_rates import search_localities

    snapshot = site_context().circle_rates
    if snapshot is None:
        return {"results": []}
    effective = {item.office_code: item.effective_from.isoformat() for item in snapshot.lists}
    district_notes = [note.model_dump(mode="json") for note in snapshot.district_notes]
    office_notes = {
        item.office_code: [note.model_dump(mode="json") for note in item.amendments]
        for item in snapshot.lists
    }
    return {
        "results": [
            {
                **item.model_dump(mode="json"),
                "effective_from": effective.get(item.office_code),
                "notes": office_notes.get(item.office_code, []) + district_notes,
            }
            for item in search_localities(snapshot.localities, q)
        ]
    }


@router.get("/places")
def places(q: str) -> dict[str, Any]:
    return {"results": site_context().search_places(q)}


@router.post("/analyze", response_model=SiteReport)
def analyze(request: PlotRequest) -> SiteReport:
    try:
        return _report(request)
    except PlotError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@lru_cache
def deal_rules() -> DealRules:
    return load_deal_rules(get_settings().mpi_config_dir / "deal-rules.yaml")


class DealRequest(BaseModel):
    plot: PlotRequest
    terms: DealTerms


@router.post("/deal", response_model=DealCheck)
def deal(request: DealRequest) -> DealCheck:
    """Price a plot against its circle rate and rank what to resolve before paying."""
    context = site_context()
    if context.circle_rates is None:
        raise HTTPException(status_code=503, detail="circle-rate lists are not loaded")
    project = None
    if request.terms.rera_registration_no and context.rera is not None:
        wanted = request.terms.rera_registration_no.strip().upper()
        project = next(
            (p for p in context.rera.projects if p.registration_no.upper() == wanted), None
        )
    try:
        report = _report(request.plot)
        return check_deal(
            report,
            context.circle_rates,
            request.terms,
            deal_rules(),
            project,
            drawn=request.plot.geometry is not None,
            today=date.today(),
        )
    except (PlotError, DealError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/batch")
def batch(request: BatchRequest) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for row in request.rows:
        try:
            report = _report(
                PlotRequest(
                    latitude=row.latitude,
                    longitude=row.longitude,
                    radius_m=row.radius_m,
                    label=row.id,
                    horizon_years=request.horizon_years,
                )
            )
        except PlotError as error:
            results.append(
                {
                    "id": row.id,
                    "latitude": row.latitude,
                    "longitude": row.longitude,
                    "status": "error",
                    "error": str(error),
                }
            )
            continue
        results.append(summarise(report, row))
    return {"count": len(results), "horizon_years": request.horizon_years, "results": results}


def summarise(report: SiteReport, row: BatchRow) -> dict[str, Any]:
    evidence = {item.key: item for section in report.sections for item in section.items}
    steps = {step.return_period: step for step in report.flood_profile}

    def data(key: str, field: str) -> Any:
        item = evidence.get(key)
        return item.data.get(field) if item is not None else None

    return {
        "id": row.id,
        "latitude": row.latitude,
        "longitude": row.longitude,
        "status": "ok",
        "locality": report.locality,
        "flood_rating": report.rating.rating.value,
        "first_flooded_return_period": report.holding_risk.first_flooded_return_period,
        "flood_chance_low_pct": report.holding_risk.horizon_chance_low_pct,
        "flood_chance_high_pct": report.holding_risk.horizon_chance_high_pct,
        "rp20_share_pct": steps[20].share_pct,
        "rp100_share_pct": steps[100].share_pct,
        "rp100_max_depth_m": steps[100].max_depth_m,
        "observed_water_share_pct": data("observed_water_share", "share_pct"),
        "radar_flood_years": data("radar_flood_years", "max_years"),
        "nearest_water_m": data("nearest_mapped_water", "distance_m"),
        "built_up_500m_pct": data("neighbourhood_built", "built_share_pct"),
        "development_stage": data("neighbourhood_built", "stage"),
        "nearest_main_road_m": data("nearest_major_road", "distance_m"),
        "rera_within_2km": data("rera_nearby", "count"),
        "rera_due_3y": data("rera_pipeline", "count"),
        "rera_warnings_2km": data("rera_warnings", "count"),
        "circle_rate_per_m2": data("circle_nearest", "land_rate"),
        "circle_rate_distance_m": data("circle_nearest", "distance_m"),
        "circle_land_value_inr": data("circle_land_value", "value_inr"),
        "serious_flags": sum(1 for flag in report.flags if flag.severity == "critical"),
        "caution_flags": sum(1 for flag in report.flags if flag.severity == "caution"),
        "headline": report.headline,
    }
