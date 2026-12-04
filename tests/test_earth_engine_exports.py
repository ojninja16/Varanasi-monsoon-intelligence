from pathlib import Path
from typing import Any

import pytest

from monsoon_property_intelligence.config import Settings, get_city_config, get_source_registry
from monsoon_property_intelligence.ingest.downloaders.earth_engine import (
    EarthEngineExportSpec,
    _build_image,
    buffered_region,
    build_export_specs,
    export_all,
)


def test_export_plan_matches_configured_artifacts():
    specs = build_export_specs()
    registry = get_source_registry()

    by_source: dict[str, set[str]] = {}
    for spec in specs:
        by_source.setdefault(spec.source_key, set()).add(spec.artifact_name)

    assert by_source["esa_worldcover"] == set(registry.sources["esa_worldcover"].expected_artifacts)
    assert by_source["jrc_global_surface_water"] == set(
        registry.sources["jrc_global_surface_water"].expected_artifacts
    )
    assert by_source["copernicus_dem"] == set(registry.sources["copernicus_dem"].expected_artifacts)


def test_worldcover_export_preserves_categories():
    worldcover = build_export_specs()[0]

    assert worldcover.bands == ["Map"]
    assert worldcover.scale_m == 10
    assert worldcover.resampling == "nearest"


def test_surface_water_export_preserves_occurrence_and_seasonality():
    surface_water = next(
        spec for spec in build_export_specs() if spec.source_key == "jrc_global_surface_water"
    )

    assert surface_water.bands == ["occurrence", "seasonality"]
    assert surface_water.operation == "select"
    assert surface_water.scale_m == 30


def test_buffered_region_contains_pilot_bbox():
    city = get_city_config()
    region = buffered_region(city)

    assert region[0][0] < city.pilot_bbox.west
    assert region[0][1] < city.pilot_bbox.south
    assert region[2][0] > city.pilot_bbox.east
    assert region[2][1] > city.pilot_bbox.north
    assert region[0] == region[-1]


def test_export_requires_explicit_earth_engine_project(tmp_path: Path):
    settings = Settings(ee_project=None)

    with pytest.raises(RuntimeError, match="EE_PROJECT"):
        export_all(tmp_path, get_city_config(), settings, get_source_registry())


def test_build_image_selects_configured_band():
    calls: list[tuple[str, Any]] = []

    class FakeImage:
        def select(self, bands: list[str]):
            calls.append(("select", bands))
            return self

    class FakeCollection:
        def mosaic(self):
            calls.append(("mosaic", None))
            return FakeImage()

    class FakeEe:
        @staticmethod
        def ImageCollection(_asset_id: str):
            return FakeCollection()

    spec = EarthEngineExportSpec(
        source_key="esa_worldcover",
        artifact_name="worldcover.tif",
        asset_id="ESA/WorldCover/v200",
        asset_type="image_collection",
        bands=["Map"],
        scale_m=10,
        resampling="nearest",
    )

    _build_image(FakeEe(), spec)

    assert calls == [("mosaic", None), ("select", ["Map"])]


def test_bilinear_mosaic_restores_native_projection():
    """A mosaic defaults to a 1-degree projection; resampling it yields a flat plane."""
    calls: list[str] = []

    class FakeImage:
        def setDefaultProjection(self, projection: str):
            calls.append(f"projection:{projection}")
            return self

        def select(self, _bands: list[str]):
            calls.append("select")
            return self

        def resample(self, mode: str):
            calls.append(f"resample:{mode}")
            return self

        def projection(self):
            return "native"

    class FakeCollection:
        def mosaic(self):
            return FakeImage()

        def first(self):
            return FakeImage()

    class FakeEe:
        @staticmethod
        def ImageCollection(_asset_id: str):
            return FakeCollection()

    dem = next(spec for spec in build_export_specs() if spec.artifact_name.endswith("glo30.tif"))

    _build_image(FakeEe(), dem)

    assert calls == ["projection:native", "select", "resample:bilinear"]


def test_history_exports_are_optional_and_registered():
    registry = get_source_registry()
    optional = [spec for spec in build_export_specs() if spec.optional]

    assert {spec.operation for spec in optional} == {"s1_flood_frequency", "dw_built_first_year"}
    for spec in optional:
        source = registry.sources[spec.source_key]
        assert source.required is False
        assert source.expected_artifacts == [spec.artifact_name]
