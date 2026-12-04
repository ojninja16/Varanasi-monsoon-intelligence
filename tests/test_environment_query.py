from monsoon_property_intelligence.database.environment_query import (
    EnvironmentSample,
    _bounded_numeric,
)


def test_environment_sample_preserves_distinct_measurements():
    sample = EnvironmentSample(
        worldcover_class=50,
        surface_water_occurrence_pct=12.0,
        surface_water_seasonality_months=3.0,
        elevation_m=78.4,
        slope_degrees=1.2,
    )

    assert sample.worldcover_class == 50
    assert sample.elevation_m == 78.4


def test_surface_water_nodata_sentinel_is_rejected():
    assert _bounded_numeric(-128, 0, 100) is None
    assert _bounded_numeric(42, 0, 100) == 42.0
