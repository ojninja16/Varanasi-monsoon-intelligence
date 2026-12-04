from __future__ import annotations

from dataclasses import dataclass

from psycopg import Connection


@dataclass(frozen=True)
class EnvironmentSample:
    worldcover_class: int | None
    surface_water_occurrence_pct: float | None
    surface_water_seasonality_months: float | None
    elevation_m: float | None
    slope_degrees: float | None


def sample_environment(
    connection: Connection[tuple[object, ...]],
    longitude: float,
    latitude: float,
) -> EnvironmentSample:
    values: dict[str, tuple[object, object]] = {}
    with connection.cursor() as cursor:
        cursor.execute(
            """
            WITH point AS (SELECT ST_SetSRID(ST_Point(%s, %s), 4326) AS geom)
            SELECT
                layer_key,
                ST_Value(rast, 1, point.geom) AS band_1,
                CASE WHEN ST_NumBands(rast) >= 2
                     THEN ST_Value(rast, 2, point.geom)
                     ELSE NULL END AS band_2
            FROM raster_tiles
            CROSS JOIN point
            WHERE layer_key IN (
                'worldcover_class', 'surface_water', 'elevation_m', 'slope_degrees'
            )
              AND ST_Intersects(rast, point.geom)
            """,
            (longitude, latitude),
        )
        for layer_key, band_1, band_2 in cursor.fetchall():
            if isinstance(layer_key, str):
                values[layer_key] = (band_1, band_2)

    worldcover_value = _numeric(values.get("worldcover_class", (None, None))[0])
    surface = values.get("surface_water", (None, None))
    return EnvironmentSample(
        worldcover_class=round(worldcover_value) if worldcover_value is not None else None,
        surface_water_occurrence_pct=_bounded_numeric(surface[0], 0, 100),
        surface_water_seasonality_months=_bounded_numeric(surface[1], 0, 12),
        elevation_m=_numeric(values.get("elevation_m", (None, None))[0]),
        slope_degrees=_bounded_numeric(values.get("slope_degrees", (None, None))[0], 0, 90),
    )


def _numeric(value: object) -> float | None:
    if value is None:
        return None
    if not isinstance(value, int | float):
        raise RuntimeError("PostGIS returned a non-numeric environmental raster value")
    return float(value)


def _bounded_numeric(value: object, minimum: float, maximum: float) -> float | None:
    numeric = _numeric(value)
    if numeric is None or not minimum <= numeric <= maximum:
        return None
    return numeric
