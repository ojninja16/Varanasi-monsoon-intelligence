from pathlib import Path

from monsoon_property_intelligence.config import get_city_config, get_source_registry
from monsoon_property_intelligence.ingest.downloaders.overture import (
    ARTIFACT_NAME,
    build_extract_sql,
    extraction_bounds,
)


def test_overture_query_uses_pinned_release_and_expected_output():
    registry = get_source_registry()
    sql = build_extract_sql(get_city_config(), registry, Path("out") / ARTIFACT_NAME)

    assert registry.sources["overture_buildings"].uri in sql
    assert "2026-08-19.0" in sql
    assert "out/overture_buildings.parquet" in sql
    assert "FORMAT PARQUET" in sql
    assert "COMPRESSION ZSTD" in sql


def test_overture_query_uses_overlap_and_exact_spatial_filters():
    sql = build_extract_sql(get_city_config(), get_source_registry(), Path(ARTIFACT_NAME))

    assert "bbox.xmin <=" in sql
    assert "bbox.xmax >=" in sql
    assert "bbox.ymin <=" in sql
    assert "bbox.ymax >=" in sql
    assert "ST_Intersects" in sql
    assert "ST_MakeEnvelope" in sql


def test_overture_bounds_include_configured_buffer():
    city = get_city_config()
    west, south, east, north = extraction_bounds(city)

    assert west < city.pilot_bbox.west
    assert south < city.pilot_bbox.south
    assert east > city.pilot_bbox.east
    assert north > city.pilot_bbox.north


def test_overture_artifact_matches_source_contract():
    expected = get_source_registry().sources["overture_buildings"].expected_artifacts

    assert expected == [ARTIFACT_NAME]
