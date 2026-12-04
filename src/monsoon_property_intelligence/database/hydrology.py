from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Any

from psycopg import Connection

from monsoon_property_intelligence.config import SourceRegistry


def ingest_hydrology(
    connection: Connection[tuple[object, ...]],
    artifact: Path,
    registry: SourceRegistry,
    batch_size: int = 5_000,
) -> int:
    source = registry.sources["osm_transportation_hydrology"]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM source_datasets WHERE source_key = %s AND release = %s",
            ("osm_transportation_hydrology", source.release),
        )
        row = cursor.fetchone()
        if row is None or not isinstance(row[0], int):
            raise RuntimeError("OSM source metadata is not synchronized")
        source_dataset_id = row[0]
        cursor.execute(
            """
            CREATE TEMP TABLE hydrology_stage (
                id text PRIMARY KEY,
                feature_type text,
                name text,
                tags_json text,
                geom_wkb bytea
            ) ON COMMIT DROP
            """
        )

    duckdb: Any = import_module("duckdb")
    analytics = duckdb.connect()
    try:
        analytics.execute("INSTALL spatial")
        analytics.execute("LOAD spatial")
        result = analytics.execute(
            """
            SELECT id, feature_type, name, tags_json, ST_AsWKB(geometry)
            FROM read_parquet(?)
            """,
            [str(artifact)],
        )
        with connection.cursor() as cursor:
            with cursor.copy(
                "COPY hydrology_stage (id, feature_type, name, tags_json, geom_wkb) FROM STDIN"
            ) as copy:
                while rows := result.fetchmany(batch_size):
                    for row in rows:
                        copy.write_row(row)
            cursor.execute(
                "DELETE FROM hydrology_features WHERE source_dataset_id = %s",
                (source_dataset_id,),
            )
            cursor.execute(
                """
                INSERT INTO hydrology_features (
                    id, source_dataset_id, feature_type, name, geom, source_properties
                )
                SELECT
                    id, %s, COALESCE(feature_type, 'water'), name,
                    ST_GeomFromWKB(geom_wkb, 4326),
                    COALESCE(tags_json::jsonb, '{}'::jsonb)
                FROM hydrology_stage
                WHERE ST_IsValid(ST_GeomFromWKB(geom_wkb, 4326))
                ON CONFLICT (id) DO UPDATE SET
                    source_dataset_id = EXCLUDED.source_dataset_id,
                    feature_type = EXCLUDED.feature_type,
                    name = EXCLUDED.name,
                    geom = EXCLUDED.geom,
                    source_properties = EXCLUDED.source_properties
                """,
                (source_dataset_id,),
            )
            inserted = cursor.rowcount
    finally:
        analytics.close()
    connection.commit()
    return inserted


@dataclass(frozen=True)
class HydrologyMatch:
    feature_id: str
    feature_type: str
    name: str | None
    distance_m: float


def nearest_hydrology(
    connection: Connection[tuple[object, ...]],
    longitude: float,
    latitude: float,
    source_key: str | None = None,
) -> HydrologyMatch | None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            WITH point AS (SELECT ST_SetSRID(ST_Point(%s, %s), 4326) AS geom)
                 SELECT hydrology_features.id, hydrology_features.feature_type,
                     hydrology_features.name,
                     ST_Distance(hydrology_features.geom::geography, point.geom::geography)
                 FROM hydrology_features
                 JOIN source_datasets ON source_datasets.id = hydrology_features.source_dataset_id
                 CROSS JOIN point
                WHERE (%s::text IS NULL OR source_datasets.source_key = %s)
                 ORDER BY hydrology_features.geom <-> point.geom
            LIMIT 1
            """,
            (longitude, latitude, source_key, source_key),
        )
        row = cursor.fetchone()
    if row is None:
        return None
    feature_id, feature_type, name, distance = row
    if not isinstance(feature_id, str) or not isinstance(feature_type, str):
        raise RuntimeError("PostGIS returned invalid hydrology identity")
    if name is not None and not isinstance(name, str):
        raise RuntimeError("PostGIS returned invalid hydrology name")
    if not isinstance(distance, int | float):
        raise RuntimeError("PostGIS returned invalid hydrology distance")
    return HydrologyMatch(feature_id, feature_type, name, float(distance))
