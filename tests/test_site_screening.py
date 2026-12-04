from pathlib import Path

import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from rasterio.transform import from_origin
from shapely.geometry import Point, box

from monsoon_property_intelligence.config import BoundingBox, Settings
from monsoon_property_intelligence.domain.models import Confidence, ExposureRating
from monsoon_property_intelligence.rating.policy import RETURN_PERIODS
from monsoon_property_intelligence.site.analysis import (
    PlotError,
    analyze_plot,
    cell_weights,
    development_stage,
    holding_risk,
)
from monsoon_property_intelligence.site.context import LocalPlane, SiteContext
from monsoon_property_intelligence.site.grid import build_area_grid, classify
from monsoon_property_intelligence.site.layers import (
    LayerPaths,
    build_layers,
    dem_quality_problem,
    get_layers,
)
from monsoon_property_intelligence.site.overlays import available_overlays, render_overlay

WEST, NORTH, CELL, SIZE = 82.95, 25.35, 0.00027, 200
EAST, SOUTH = WEST + CELL * SIZE, NORTH - CELL * SIZE


def _write(path: Path, data: np.ndarray, nodata: float | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bands = data if data.ndim == 3 else data[None]
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=bands.shape[1],
        width=bands.shape[2],
        count=bands.shape[0],
        dtype=bands.dtype,
        crs="EPSG:4326",
        transform=from_origin(WEST, NORTH, CELL, CELL),
        nodata=nodata,
    ) as dataset:
        dataset.write(bands)


def make_dataset(root: Path, planar_dem: bool = False) -> LayerPaths:
    """Synthetic city: the western third floods, with a pond and a hollow in the east."""
    raw = root / "raw"
    rng = np.random.default_rng(7)
    cols = np.arange(SIZE)[None, :].repeat(SIZE, axis=0)
    dem = 80 + cols * 0.05
    if not planar_dem:
        dem = dem + rng.normal(0, 0.4, dem.shape)
        dem[100:120, 150:170] -= 4.0
    _write(raw / "earth_engine" / "copernicus_dem_glo30.tif", dem.astype("float32"))

    occurrence = np.zeros((SIZE, SIZE), dtype="int16")
    occurrence[40:50, 120:130] = 80
    seasonality = np.where(occurrence > 0, 10, 0).astype("int16")
    _write(
        raw / "earth_engine" / "jrc_surface_water_v1_4.tif",
        np.stack([occurrence, seasonality]),
        nodata=-32768,
    )
    cover = np.full((SIZE, SIZE), 40, dtype="uint8")
    cover[:, 100:] = 50
    _write(raw / "earth_engine" / "esa_worldcover_2021_v200.tif", cover, nodata=0)

    for period in RETURN_PERIODS:
        depth = np.full((SIZE, SIZE), -9999.0, dtype="float32")
        reach = {10: 30, 20: 40, 50: 60, 75: 60, 100: 70, 200: 70, 500: 80}[period]
        depth[:, :reach] = 2.0
        _write(raw / "jrc_flood" / f"jrc_flood_rp{period}.tif", depth, nodata=-9999.0)
    permanent = np.full((SIZE, SIZE), 255, dtype="uint8")
    permanent[:, :5] = 1
    _write(raw / "jrc_flood" / "jrc_flood_permanent_water.tif", permanent, nodata=255)
    return LayerPaths(raw, root / "processed", root / "derived")


def plot_at(col: int, row: int, cells: float = 2.0):
    lon = WEST + col * CELL
    lat = NORTH - row * CELL
    return box(lon, lat - cells * CELL, lon + cells * CELL, lat)


@pytest.fixture(scope="module")
def layers(tmp_path_factory: pytest.TempPathFactory):
    return build_layers(make_dataset(tmp_path_factory.mktemp("site")))


@pytest.fixture(scope="module")
def context():
    return SiteContext(LocalPlane((WEST + EAST) / 2, (NORTH + SOUTH) / 2), None, None, None)


def test_planar_dem_is_rejected_and_real_terrain_accepted():
    cols = np.arange(100, dtype="float32")[None, :].repeat(100, axis=0)
    assert dem_quality_problem(80 + cols * 0.05) == "dem_is_interpolated_from_coarse_grid"
    rough = 80 + cols * 0.05 + np.random.default_rng(1).normal(0, 0.4, (100, 100))
    assert dem_quality_problem(rough.astype("float32")) is None


def test_planar_dem_disables_terrain_but_not_flood(tmp_path: Path, context: SiteContext):
    built = build_layers(make_dataset(tmp_path, planar_dem=True))

    assert built.meta["terrain_problem"] == "dem_is_interpolated_from_coarse_grid"
    assert not built.has("relative_elevation")
    report = analyze_plot(plot_at(150, 150), built, context)
    terrain = next(section for section in report.sections if section.key == "terrain")
    assert terrain.items[0].confidence is Confidence.UNAVAILABLE
    assert report.rating.rating is ExposureRating.LOW
    assert any("elevation file is faulty" in gap for gap in report.gaps)


def test_cell_weights_sum_to_one_for_a_plot_smaller_than_a_cell(layers):
    lon, lat = WEST + 50.5 * CELL, NORTH - 50.5 * CELL
    tiny = box(lon - CELL / 8, lat - CELL / 8, lon + CELL / 8, lat + CELL / 8)

    rows, cols, weights = cell_weights(layers.grid, tiny)

    assert weights.sum() == pytest.approx(1.0)
    assert (rows.start, cols.start) == (50, 50)


def test_plot_in_frequent_floodplain_rates_high(layers, context):
    report = analyze_plot(plot_at(10, 100), layers, context)

    assert report.rating.rating is ExposureRating.HIGH
    assert report.holding_risk.first_flooded_return_period == 10
    assert report.flood_profile[0].share_pct == pytest.approx(100, abs=1)
    assert report.flags[0].severity == "critical"


def test_plot_flooded_only_in_rare_events_rates_moderate(layers, context):
    report = analyze_plot(plot_at(64, 100), layers, context)

    assert report.rating.rating is ExposureRating.MODERATE
    assert report.holding_risk.first_flooded_return_period == 100
    assert report.holding_risk.annual_chance_low_pct == pytest.approx(1.0)
    assert report.holding_risk.annual_chance_high_pct == pytest.approx(100 / 75, abs=0.01)


def test_partial_flooding_reports_the_share_of_the_plot(layers, context):
    straddling = plot_at(28, 100, cells=4)

    report = analyze_plot(straddling, layers, context)

    assert report.flood_profile[0].share_pct == pytest.approx(50, abs=6)
    assert report.rating.rating is ExposureRating.HIGH


def test_dry_plot_on_a_pond_is_flagged_from_observed_water(layers, context):
    report = analyze_plot(plot_at(122, 42), layers, context)

    assert report.rating.rating is ExposureRating.LOW
    assert any(flag.title == "Part of the plot is a water body" for flag in report.flags)


def test_hollow_is_flagged_as_low_lying(layers, context):
    report = analyze_plot(plot_at(158, 108), layers, context)

    assert any(flag.title == "Sits lower than its surroundings" for flag in report.flags)


def test_missing_history_layers_are_reported_as_gaps(layers, context):
    report = analyze_plot(plot_at(150, 150), layers, context)
    evidence = {item.key: item for section in report.sections for item in section.items}

    assert evidence["radar_flood_years"].confidence is Confidence.UNAVAILABLE
    assert evidence["built_growth"].missing_reason == "built_up_history_not_exported"


def test_optional_history_layers_are_used_when_present(tmp_path: Path, context: SiteContext):
    paths = make_dataset(tmp_path)
    years = np.zeros((2, SIZE, SIZE), dtype="uint8")
    years[0, 140:160, 140:160] = 4
    years[1] = 10
    _write(paths.optional("s1_flood_years"), years)
    first = np.zeros((SIZE, SIZE), dtype="uint16")
    first[:, 100:140] = 2017
    first[:, 140:] = 2023
    _write(paths.optional("built_first_year"), first)

    report = analyze_plot(plot_at(150, 150), build_layers(paths), context)
    evidence = {item.key: item for section in report.sections for item in section.items}

    assert evidence["radar_flood_years"].data["max_years"] == 4
    assert evidence["radar_flood_years"].data["seasons"] == 10
    assert any(f.title == "Repeatedly under water in recent monsoons" for f in report.flags)
    assert (
        evidence["built_growth"].data["built_2025_pct"]
        > evidence["built_growth"].data["built_2019_pct"]
    )


def test_plot_size_limits(layers, context):
    with pytest.raises(PlotError, match="smaller"):
        analyze_plot(Point(WEST + 0.01, NORTH - 0.01).buffer(1e-6), layers, context)
    with pytest.raises(PlotError, match="larger"):
        analyze_plot(box(WEST, SOUTH, EAST, NORTH), layers, context)


def test_holding_risk_bounds():
    dry = holding_risk(None, 20)
    assert dry.annual_chance_high_pct == pytest.approx(0.2)
    assert dry.horizon_chance_high_pct == pytest.approx(3.9, abs=0.1)
    frequent = holding_risk(10, 20)
    assert frequent.horizon_chance_low_pct == pytest.approx(87.8, abs=0.1)
    assert frequent.horizon_chance_high_pct == 100


def test_development_stage_and_area_class_thresholds():
    assert development_stage(0.7) == "Established neighbourhood"
    assert development_stage(0.3) == "Developing fringe"
    assert development_stage(0.05) == "Largely open land"
    assert classify(0.6, 0.9, 0.0, 0.8) == "floodplain"
    assert classify(0.0, 0.3, 0.0, 0.3) == "built_exposed"
    assert classify(0.0, 0.3, 0.0, 0.0) == "open_exposed"
    assert classify(0.0, 0.0, 0.0, 0.3) == "developing"


def test_area_grid_separates_floodplain_from_dry_built_land(layers):
    bbox = BoundingBox(west=WEST, south=SOUTH, east=EAST, north=NORTH)

    grid = build_area_grid(layers, bbox)

    assert grid["summary"]["floodplain"] > 0
    assert grid["summary"]["established"] > 0
    assert sum(grid["summary"].values()) == len(grid["features"])


def test_overlays_render_transparent_pngs(layers):
    keys = {overlay["key"] for overlay in available_overlays(layers)}

    assert {"flood_rp100", "observed_water", "low_spots"} <= keys
    assert render_overlay(layers, "flood_rp100").startswith(b"\x89PNG")
    with pytest.raises(KeyError):
        render_overlay(layers, "flood_rp30")


def test_layer_cache_is_reused_and_invalidated(tmp_path: Path):
    paths = make_dataset(tmp_path)
    first = get_layers(paths)
    assert paths.cache.is_file()
    assert get_layers(paths) is first

    _write(paths.optional("built_first_year"), np.full((SIZE, SIZE), 2020, dtype="uint16"))

    assert get_layers(paths, rebuild=True).has("built_first_year")


def test_api_rejects_plots_outside_the_pilot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from monsoon_property_intelligence.api import site
    from monsoon_property_intelligence.api.app import app

    paths = make_dataset(tmp_path)
    monkeypatch.setattr(
        site,
        "get_settings",
        lambda: Settings(
            raw_data_dir=paths.raw_dir,
            processed_data_dir=paths.processed_dir,
            derived_data_dir=paths.derived_dir,
        ),
    )
    site.site_context.cache_clear()
    client = TestClient(app)

    outside = client.post("/site/analyze", json={"latitude": 26.5, "longitude": 83.0})
    inside = client.post(
        "/site/analyze",
        json={"latitude": NORTH - 100 * CELL, "longitude": WEST + 10 * CELL, "radius_m": 40},
    )
    batch = client.post(
        "/site/batch",
        json={
            "rows": [
                {"id": "a", "latitude": NORTH - 100 * CELL, "longitude": WEST + 10 * CELL},
                {"id": "b", "latitude": 26.5, "longitude": 83.0},
            ]
        },
    )
    site.site_context.cache_clear()

    assert outside.status_code == 422
    assert inside.status_code == 200
    assert inside.json()["rating"]["rating"] == "HIGH"
    assert [row["status"] for row in batch.json()["results"]] == ["ok", "error"]
