from __future__ import annotations

import json
import re
from pathlib import Path

from psycopg import Binary, Connection

from monsoon_property_intelligence.config import CityConfig, SourceRegistry
from monsoon_property_intelligence.ingest.downloaders.earth_engine import buffered_region
from monsoon_property_intelligence.ingest.manifest import (
    load_manifest,
    manifest_path,
    verify_artifact,
)

RETURN_PERIOD_PATTERN = re.compile(r"jrc_flood_rp(?P<period>\d+)\.tif$")


def jrc_layer_identity(path: Path) -> tuple[str, int | None]:
    match = RETURN_PERIOD_PATTERN.fullmatch(path.name)
    if match:
        period = int(match.group("period"))
        return f"jrc_flood_depth_rp{period}", period
    if path.name == "jrc_flood_permanent_water.tif":
        return "jrc_flood_permanent_water", None
    if path.name == "jrc_flood_spurious_depths.tif":
        return "jrc_flood_spurious_depths", None
    raise ValueError(f"unsupported JRC raster artifact: {path.name}")


def ingest_jrc_rasters(
    connection: Connection[tuple[object, ...]],
    input_dir: Path,
    city: CityConfig,
    registry: SourceRegistry,
) -> dict[str, int]:
    source = registry.sources["jrc_river_flood_hazard"]
    region = buffered_region(city)
    west = min(point[0] for point in region)
    south = min(point[1] for point in region)
    east = max(point[0] for point in region)
    north = max(point[1] for point in region)
    counts: dict[str, int] = {}

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM source_datasets WHERE source_key = %s AND release = %s",
            ("jrc_river_flood_hazard", source.release),
        )
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError("JRC source metadata is not synchronized")
        if not isinstance(row[0], int):
            raise RuntimeError("JRC source metadata returned an invalid identifier")
        source_dataset_id = row[0]

        for artifact_name in source.expected_artifacts:
            artifact = input_dir / artifact_name
            sidecar = manifest_path(artifact)
            if not sidecar.is_file():
                raise RuntimeError(f"manifest is missing: {sidecar}")
            manifest = load_manifest(sidecar)
            verification = verify_artifact(artifact, manifest, registry)
            if not verification.valid:
                raise RuntimeError(f"invalid artifact {artifact}: {'; '.join(verification.errors)}")

            layer_key, return_period = jrc_layer_identity(artifact)
            metadata = {
                "artifact": artifact.name,
                "sha256": manifest.sha256,
                "source_release": manifest.source_release,
                "source_uri": manifest.source_uri,
                "clip_bounds": [west, south, east, north],
            }
            cursor.execute(
                "DELETE FROM raster_tiles WHERE source_dataset_id = %s AND layer_key = %s",
                (source_dataset_id, layer_key),
            )
            cursor.execute(
                """
                WITH source AS (
                    SELECT ST_FromGDALRaster(%s::bytea) AS rast
                ), clipped AS (
                    SELECT ST_Clip(
                        rast,
                        ST_Transform(
                            ST_MakeEnvelope(%s, %s, %s, %s, 4326),
                            ST_SRID(rast)
                        ),
                        true
                    ) AS rast
                    FROM source
                )
                INSERT INTO raster_tiles (
                    source_dataset_id, layer_key, return_period_years, rast, metadata
                )
                SELECT %s, %s, %s, tile, %s::jsonb
                FROM clipped
                CROSS JOIN LATERAL ST_Tile(clipped.rast, 128, 128) AS tile
                WHERE NOT ST_IsEmpty(ST_ConvexHull(tile))
                """,
                (
                    Binary(artifact.read_bytes()),
                    west,
                    south,
                    east,
                    north,
                    source_dataset_id,
                    layer_key,
                    return_period,
                    json.dumps(metadata),
                ),
            )
            counts[layer_key] = cursor.rowcount
    connection.commit()
    return counts
