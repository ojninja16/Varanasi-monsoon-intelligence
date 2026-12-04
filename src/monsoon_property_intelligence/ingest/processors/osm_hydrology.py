from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Any

from monsoon_property_intelligence.config import CityConfig
from monsoon_property_intelligence.ingest.downloaders.earth_engine import buffered_region

OUTPUT_NAME = "osm_hydrology.parquet"


def build_hydrology_sql(input_path: Path, output_path: Path, city: CityConfig) -> str:
    region = buffered_region(city)
    west = min(point[0] for point in region)
    south = min(point[1] for point in region)
    east = max(point[0] for point in region)
    north = max(point[1] for point in region)
    source = input_path.as_posix().replace("'", "''")
    destination = output_path.as_posix().replace("'", "''")
    return f"""
COPY (
    WITH hydro AS (
        SELECT id, tags, refs
        FROM ST_ReadOSM('{source}')
        WHERE kind = 'way' AND (
            map_extract_value(tags, 'waterway') IN
                ('river', 'stream', 'canal', 'drain', 'ditch')
            OR map_extract_value(tags, 'natural') = 'water'
            OR map_extract_value(tags, 'water') IS NOT NULL
        )
    ), expanded AS (
        SELECT
            id AS way_id,
            tags,
            unnest(refs) AS node_id,
            generate_subscripts(refs, 1) AS node_order
        FROM hydro
    ), nodes AS (
        SELECT id, lon, lat FROM ST_ReadOSM('{source}') WHERE kind = 'node'
    ), lines AS (
        SELECT
            way_id,
            any_value(tags) AS tags,
            ST_MakeLine(list(ST_Point(lon, lat) ORDER BY node_order)) AS geometry
        FROM expanded
        JOIN nodes ON node_id = nodes.id
        GROUP BY way_id
        HAVING count(*) >= 2
    )
    SELECT
        'way/' || way_id::VARCHAR AS id,
        COALESCE(map_extract_value(tags, 'waterway'),
                 map_extract_value(tags, 'water'),
                 map_extract_value(tags, 'natural')) AS feature_type,
        map_extract_value(tags, 'name') AS name,
        to_json(tags)::VARCHAR AS tags_json,
        geometry
    FROM lines
    WHERE ST_Intersects(
        geometry,
        ST_MakeEnvelope({west}, {south}, {east}, {north})
    )
) TO '{destination}' (FORMAT PARQUET, COMPRESSION ZSTD);
""".strip()


def export_hydrology(input_path: Path, output_dir: Path, city: CityConfig) -> Path:
    duckdb: Any = import_module("duckdb")
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / OUTPUT_NAME
    temporary = output_dir / f"{OUTPUT_NAME}.part"
    temporary.unlink(missing_ok=True)
    connection = duckdb.connect()
    try:
        connection.execute("INSTALL spatial")
        connection.execute("LOAD spatial")
        connection.execute(build_hydrology_sql(input_path, temporary, city))
    finally:
        connection.close()
    if not temporary.is_file() or temporary.stat().st_size == 0:
        temporary.unlink(missing_ok=True)
        raise RuntimeError("OSM hydrology processing produced no artifact")
    temporary.replace(destination)
    return destination
