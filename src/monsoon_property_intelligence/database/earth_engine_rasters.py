from __future__ import annotations

import json
from pathlib import Path

from psycopg import Binary, Connection, Cursor

from monsoon_property_intelligence.config import SourceRegistry
from monsoon_property_intelligence.ingest.manifest import (
    load_manifest,
    manifest_path,
    verify_artifact,
)

LAYER_IDENTITIES = {
    "esa_worldcover_2021_v200.tif": ("esa_worldcover", "worldcover_class"),
    "jrc_surface_water_v1_4.tif": ("jrc_global_surface_water", "surface_water"),
    "copernicus_dem_glo30.tif": ("copernicus_dem", "elevation_m"),
    "copernicus_dem_slope.tif": ("copernicus_dem", "slope_degrees"),
}


def ingest_earth_engine_rasters(
    connection: Connection[tuple[object, ...]],
    input_dir: Path,
    registry: SourceRegistry,
) -> dict[str, int]:
    counts: dict[str, int] = {}
    with connection.cursor() as cursor:
        for artifact_name, (source_key, layer_key) in LAYER_IDENTITIES.items():
            artifact = input_dir / artifact_name
            sidecar = manifest_path(artifact)
            if not sidecar.is_file():
                raise RuntimeError(f"manifest is missing: {sidecar}")
            manifest = load_manifest(sidecar)
            verification = verify_artifact(artifact, manifest, registry)
            if not verification.valid:
                raise RuntimeError(f"invalid artifact {artifact}: {'; '.join(verification.errors)}")

            source = registry.sources[source_key]
            cursor.execute(
                "SELECT id FROM source_datasets WHERE source_key = %s AND release = %s",
                (source_key, source.release),
            )
            row = cursor.fetchone()
            if row is None or not isinstance(row[0], int):
                raise RuntimeError(f"source metadata is not synchronized: {source_key}")
            source_dataset_id = row[0]
            metadata = {
                "artifact": artifact.name,
                "sha256": manifest.sha256,
                "source_release": manifest.source_release,
                "source_uri": manifest.source_uri,
                "parameters": manifest.parameters,
            }
            cursor.execute(
                "DELETE FROM raster_tiles WHERE source_dataset_id = %s AND layer_key = %s",
                (source_dataset_id, layer_key),
            )
            cursor.execute(
                """
                WITH source AS (SELECT ST_FromGDALRaster(%s::bytea) AS rast)
                INSERT INTO raster_tiles (
                    source_dataset_id, layer_key, return_period_years, rast, metadata
                )
                SELECT %s, %s, NULL, tile, %s::jsonb
                FROM source
                CROSS JOIN LATERAL ST_Tile(source.rast, 128, 128) AS tile
                WHERE NOT ST_IsEmpty(ST_ConvexHull(tile))
                """,
                (
                    Binary(artifact.read_bytes()),
                    source_dataset_id,
                    layer_key,
                    json.dumps(metadata),
                ),
            )
            counts[layer_key] = cursor.rowcount
        _derive_observed_water(cursor, registry)
    connection.commit()
    return counts


def _derive_observed_water(
    cursor: Cursor[tuple[object, ...]],
    registry: SourceRegistry,
) -> None:
    source = registry.sources["jrc_global_surface_water"]
    cursor.execute(
        "SELECT id FROM source_datasets WHERE source_key = %s AND release = %s",
        ("jrc_global_surface_water", source.release),
    )
    row = cursor.fetchone()
    if row is None or not isinstance(row[0], int):
        raise RuntimeError("JRC surface-water metadata is not synchronized")
    source_dataset_id = row[0]
    cursor.execute(
        "DELETE FROM hydrology_features WHERE source_dataset_id = %s",
        (source_dataset_id,),
    )
    cursor.execute(
        """
        WITH masks AS (
            SELECT
                id,
                ST_Reclass(rast, 1, '[0-0]:0,(0-100]:1', '1BB', 0) AS rast
            FROM raster_tiles
            WHERE source_dataset_id = %s AND layer_key = 'surface_water'
        ), polygons AS (
            SELECT
                id,
                row_number() OVER (
                    PARTITION BY id
                    ORDER BY ST_YMin((dump).geom), ST_XMin((dump).geom)
                )
                    AS polygon_id,
                (dump).val AS val,
                (dump).geom AS geom
            FROM masks
            CROSS JOIN LATERAL ST_DumpAsPolygons(rast, 1, true) AS dump
        )
        INSERT INTO hydrology_features (
            id, source_dataset_id, feature_type, name, geom, source_properties
        )
        SELECT
            'jrc-gsw/' || id || '/' || polygon_id,
            %s,
            'observed_surface_water',
            NULL,
            geom,
            jsonb_build_object('threshold', 'occurrence > 0')
        FROM polygons
        WHERE val = 1
        """,
        (source_dataset_id, source_dataset_id),
    )
