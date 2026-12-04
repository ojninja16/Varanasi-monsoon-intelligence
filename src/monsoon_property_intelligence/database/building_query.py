from __future__ import annotations

from dataclasses import dataclass

from psycopg import Connection


@dataclass(frozen=True)
class BuildingMatch:
    building_id: str
    footprint_area_m2: float
    distance_m: float
    match_method: str


def match_building(
    connection: Connection[tuple[object, ...]],
    longitude: float,
    latitude: float,
    search_radius_m: float = 50,
) -> BuildingMatch | None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            WITH point AS (
                SELECT ST_SetSRID(ST_Point(%s, %s), 4326) AS geom
            )
            SELECT
                buildings.id,
                buildings.footprint_area_m2,
                ST_Distance(buildings.geom::geography, point.geom::geography) AS distance_m,
                CASE
                    WHEN ST_Covers(buildings.geom, point.geom) THEN 'contains_point'
                    ELSE 'nearest_within_50m'
                END AS match_method
            FROM buildings
            CROSS JOIN point
            WHERE ST_DWithin(buildings.geom::geography, point.geom::geography, %s)
            ORDER BY
                CASE WHEN ST_Covers(buildings.geom, point.geom) THEN 0 ELSE 1 END,
                buildings.geom <-> point.geom
            LIMIT 1
            """,
            (longitude, latitude, search_radius_m),
        )
        row = cursor.fetchone()
    if row is None:
        return None
    building_id, area, distance, method = row
    if not isinstance(building_id, str) or not isinstance(method, str):
        raise RuntimeError("PostGIS returned an invalid building match")
    if not isinstance(area, int | float) or not isinstance(distance, int | float):
        raise RuntimeError("PostGIS returned invalid building measurements")
    return BuildingMatch(building_id, float(area), float(distance), method)
