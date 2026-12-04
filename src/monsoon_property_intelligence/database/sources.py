from __future__ import annotations

import json
from datetime import UTC, datetime

from psycopg import Connection

from monsoon_property_intelligence.config import SourceRegistry


def synchronize_sources(
    connection: Connection[tuple[object, ...]],
    registry: SourceRegistry,
) -> int:
    synchronized = 0
    with connection.cursor() as cursor:
        for source_key, source in registry.sources.items():
            metadata = {
                "title": source.title,
                "access": source.access,
                "resolution_m": source.resolution_m,
                "required": source.required,
                "expected_artifacts": source.expected_artifacts,
            }
            cursor.execute(
                """
                INSERT INTO source_datasets (
                    source_key, release, uri, license, attribution, accessed_at, metadata
                ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (source_key, release) DO UPDATE SET
                    uri = EXCLUDED.uri,
                    license = EXCLUDED.license,
                    attribution = EXCLUDED.attribution,
                    metadata = EXCLUDED.metadata
                """,
                (
                    source_key,
                    source.release,
                    source.uri,
                    source.license,
                    source.attribution,
                    datetime.now(UTC),
                    json.dumps(metadata),
                ),
            )
            synchronized += 1
    connection.commit()
    return synchronized


def database_status(connection: Connection[tuple[object, ...]]) -> dict[str, object]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT PostGIS_Version()")
        postgis_version = cursor.fetchone()
        cursor.execute("SELECT version_num FROM alembic_version")
        migration = cursor.fetchone()
        cursor.execute("SELECT count(*) FROM source_datasets")
        source_count = cursor.fetchone()
    return {
        "connected": True,
        "postgis_version": postgis_version[0] if postgis_version else None,
        "migration": migration[0] if migration else None,
        "source_dataset_count": source_count[0] if source_count else 0,
    }
