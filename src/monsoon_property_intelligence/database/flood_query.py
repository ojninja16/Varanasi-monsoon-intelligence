from __future__ import annotations

from dataclasses import dataclass

from psycopg import Connection

from monsoon_property_intelligence.rating.policy import RETURN_PERIODS


@dataclass(frozen=True)
class FloodPointSample:
    depths_m: dict[int, float | None]
    covered_periods: frozenset[int]
    permanent_water: bool
    spurious_depth: bool


def sample_flood_point(
    connection: Connection[tuple[object, ...]],
    longitude: float,
    latitude: float,
) -> FloodPointSample:
    depths: dict[int, float | None] = {}
    covered: set[int] = set()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            WITH point AS (
                SELECT ST_SetSRID(ST_Point(%s, %s), 4326) AS geom
            )
            SELECT return_period_years, ST_Value(rast, 1, point.geom)
            FROM raster_tiles
            CROSS JOIN point
            WHERE return_period_years = ANY(%s)
              AND ST_Intersects(rast, point.geom)
            ORDER BY return_period_years
            """,
            (longitude, latitude, list(RETURN_PERIODS)),
        )
        for period_value, depth_value in cursor.fetchall():
            if not isinstance(period_value, int):
                continue
            covered.add(period_value)
            if depth_value is not None and not isinstance(depth_value, int | float):
                raise RuntimeError("PostGIS returned a non-numeric flood depth")
            depths[period_value] = float(depth_value) if depth_value is not None else None

        masks: dict[str, bool] = {}
        for layer_key in ("jrc_flood_permanent_water", "jrc_flood_spurious_depths"):
            cursor.execute(
                """
                WITH point AS (
                    SELECT ST_SetSRID(ST_Point(%s, %s), 4326) AS geom
                )
                SELECT COALESCE(ST_Value(rast, 1, point.geom), 0) > 0
                FROM raster_tiles
                CROSS JOIN point
                WHERE layer_key = %s
                  AND ST_Intersects(rast, point.geom)
                LIMIT 1
                """,
                (longitude, latitude, layer_key),
            )
            row = cursor.fetchone()
            masks[layer_key] = bool(row[0]) if row else False

    return FloodPointSample(
        depths_m=depths,
        covered_periods=frozenset(covered),
        permanent_water=masks["jrc_flood_permanent_water"],
        spurious_depth=masks["jrc_flood_spurious_depths"],
    )
