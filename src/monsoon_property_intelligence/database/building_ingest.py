from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Any

from psycopg import Connection

from monsoon_property_intelligence.config import SourceRegistry
from monsoon_property_intelligence.ingest.manifest import (
    load_manifest,
    manifest_path,
    verify_artifact,
)


def ingest_overture_buildings(
    connection: Connection[tuple[object, ...]],
    artifact: Path,
    registry: SourceRegistry,
    batch_size: int = 10_000,
) -> int:
    sidecar = manifest_path(artifact)
    if not sidecar.is_file():
        raise RuntimeError(f"manifest is missing: {sidecar}")
    manifest = load_manifest(sidecar)
    verification = verify_artifact(artifact, manifest, registry)
    if not verification.valid:
        raise RuntimeError(f"invalid artifact {artifact}: {'; '.join(verification.errors)}")

    source = registry.sources["overture_buildings"]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM source_datasets WHERE source_key = %s AND release = %s",
            ("overture_buildings", source.release),
        )
        row = cursor.fetchone()
        if row is None or not isinstance(row[0], int):
            raise RuntimeError("Overture source metadata is not synchronized")
        source_dataset_id = row[0]
        cursor.execute(
            """
            CREATE TEMP TABLE overture_building_stage (
                id text PRIMARY KEY,
                subtype text,
                class text,
                height double precision,
                geom_wkb bytea,
                sources_json text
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
            SELECT
                id,
                subtype,
                class,
                height,
                ST_AsWKB(geometry),
                to_json(sources)::VARCHAR
            FROM read_parquet(?)
            WHERE geometry IS NOT NULL
            """,
            [str(artifact)],
        )
        with connection.cursor() as cursor:
            with cursor.copy(
                "COPY overture_building_stage "
                "(id, subtype, class, height, geom_wkb, sources_json) FROM STDIN"
            ) as copy:
                while rows := result.fetchmany(batch_size):
                    for row in rows:
                        copy.write_row(row)

            cursor.execute(
                "DELETE FROM buildings WHERE source_dataset_id = %s",
                (source_dataset_id,),
            )
            cursor.execute(
                """
                INSERT INTO buildings (
                    id, source_dataset_id, geom, footprint_area_m2, source_properties
                )
                SELECT
                    id,
                    %s,
                    ST_GeomFromWKB(geom_wkb, 4326),
                    ST_Area(ST_Transform(ST_GeomFromWKB(geom_wkb, 4326), 32644)),
                    jsonb_build_object(
                        'subtype', subtype,
                        'class', class,
                        'height_m', height,
                        'sources', COALESCE(sources_json::jsonb, '[]'::jsonb)
                    )
                FROM overture_building_stage
                WHERE ST_IsValid(ST_GeomFromWKB(geom_wkb, 4326))
                  AND ST_Area(ST_Transform(ST_GeomFromWKB(geom_wkb, 4326), 32644)) > 0
                ON CONFLICT (id) DO UPDATE SET
                    source_dataset_id = EXCLUDED.source_dataset_id,
                    geom = EXCLUDED.geom,
                    footprint_area_m2 = EXCLUDED.footprint_area_m2,
                    source_properties = EXCLUDED.source_properties
                """,
                (source_dataset_id,),
            )
            inserted = cursor.rowcount
    finally:
        analytics.close()
    connection.commit()
    return inserted
