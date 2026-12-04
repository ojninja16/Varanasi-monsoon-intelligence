from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Any

from monsoon_property_intelligence.config import CityConfig, SourceRegistry
from monsoon_property_intelligence.ingest.downloaders.earth_engine import buffered_region
from monsoon_property_intelligence.ingest.manifest import create_manifest

ARTIFACT_NAME = "overture_buildings.parquet"


def extraction_bounds(city: CityConfig) -> tuple[float, float, float, float]:
    region = buffered_region(city)
    longitudes = [point[0] for point in region]
    latitudes = [point[1] for point in region]
    return min(longitudes), min(latitudes), max(longitudes), max(latitudes)


def build_extract_sql(city: CityConfig, registry: SourceRegistry, destination: Path) -> str:
    source = registry.sources["overture_buildings"]
    west, south, east, north = extraction_bounds(city)
    escaped_uri = source.uri.replace("'", "''")
    escaped_destination = destination.as_posix().replace("'", "''")
    return f"""
COPY (
    SELECT id, subtype, class, height, geometry, sources
    FROM read_parquet('{escaped_uri}', filename = true, hive_partitioning = 1)
    WHERE bbox.xmin <= {east}
      AND bbox.xmax >= {west}
      AND bbox.ymin <= {north}
      AND bbox.ymax >= {south}
      AND ST_Intersects(
          geometry,
          ST_MakeEnvelope({west}, {south}, {east}, {north})
      )
) TO '{escaped_destination}' (FORMAT PARQUET, COMPRESSION ZSTD);
""".strip()


def export_buildings(
    output_dir: Path,
    city: CityConfig,
    registry: SourceRegistry,
) -> Path:
    duckdb: Any = import_module("duckdb")
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / ARTIFACT_NAME
    temporary = output_dir / f"{ARTIFACT_NAME}.part"
    temporary.unlink(missing_ok=True)

    connection = duckdb.connect()
    try:
        connection.execute("INSTALL spatial")
        connection.execute("LOAD spatial")
        connection.execute("INSTALL httpfs")
        connection.execute("LOAD httpfs")
        connection.execute("SET s3_region = 'us-west-2'")
        connection.execute(build_extract_sql(city, registry, temporary))
    finally:
        connection.close()

    if not temporary.is_file() or temporary.stat().st_size == 0:
        temporary.unlink(missing_ok=True)
        raise RuntimeError("Overture extraction produced no artifact")
    temporary.replace(destination)
    create_manifest(
        destination,
        "overture_buildings",
        registry,
        {
            "bounds": extraction_bounds(city),
            "format": "GeoParquet",
            "compression": "ZSTD",
            "spatial_predicate": "bbox_overlap_and_intersects",
        },
    )
    return destination
