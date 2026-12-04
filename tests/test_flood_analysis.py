from monsoon_property_intelligence.database.building_query import BuildingMatch
from monsoon_property_intelligence.database.environment_query import EnvironmentSample
from monsoon_property_intelligence.database.flood_query import FloodPointSample
from monsoon_property_intelligence.database.hydrology import HydrologyMatch
from monsoon_property_intelligence.domain.models import Confidence, ExposureRating
from monsoon_property_intelligence.rating.policy import RETURN_PERIODS
from monsoon_property_intelligence.services.flood_analysis import analyze_flood_sample


def sample(depths: dict[int, float | None]) -> FloodPointSample:
    return FloodPointSample(
        depths_m=depths,
        covered_periods=frozenset(RETURN_PERIODS),
        permanent_water=False,
        spurious_depth=False,
    )


def test_nodata_in_covered_raster_means_no_modeled_inundation():
    report = analyze_flood_sample(sample({period: None for period in RETURN_PERIODS}), 25.3, 83.0)
    flood_facts = [fact for fact in report.facts if fact.field_name.startswith("flood_depth")]

    assert report.rating.rating is ExposureRating.LOW
    assert all(fact.value == 0.0 for fact in flood_facts)
    assert all(fact.confidence is Confidence.LOW for fact in flood_facts)


def test_frequent_inundation_produces_high_exposure():
    depths = {period: None for period in RETURN_PERIODS}
    depths[20] = 0.5

    report = analyze_flood_sample(sample(depths), 25.3, 83.0)

    assert report.rating.rating is ExposureRating.HIGH
    assert report.rating.evidence_confidence is Confidence.LOW


def test_spurious_depth_mask_makes_rating_undetermined():
    flood_sample = FloodPointSample(
        depths_m={period: 2.0 for period in RETURN_PERIODS},
        covered_periods=frozenset(RETURN_PERIODS),
        permanent_water=False,
        spurious_depth=True,
    )

    report = analyze_flood_sample(flood_sample, 25.3, 83.0)
    flood_facts = [fact for fact in report.facts if fact.field_name.startswith("flood_depth")]

    assert report.rating.rating is ExposureRating.UNDETERMINED
    assert all(fact.confidence is Confidence.UNAVAILABLE for fact in flood_facts)
    assert all(
        fact.missing_reason == "point_intersects_spurious_depth_mask" for fact in flood_facts
    )


def test_missing_raster_coverage_is_unavailable():
    flood_sample = FloodPointSample(
        depths_m={},
        covered_periods=frozenset(),
        permanent_water=False,
        spurious_depth=False,
    )

    report = analyze_flood_sample(flood_sample, 25.3, 83.0)

    assert report.rating.rating is ExposureRating.UNDETERMINED
    flood_facts = [fact for fact in report.facts if fact.field_name.startswith("flood_depth")]
    assert all(fact.missing_reason == "outside_ingested_raster_coverage" for fact in flood_facts)


def test_nearby_building_is_reported_without_affecting_rating():
    building = BuildingMatch("building-1", 150.25, 3.2, "nearest_within_50m")

    report = analyze_flood_sample(
        sample({period: None for period in RETURN_PERIODS}),
        25.3,
        83.0,
        building,
    )

    building_fact = next(fact for fact in report.facts if fact.field_name == "building_footprint")
    assert building_fact.value == {
        "building_id": "building-1",
        "area_m2": 150.2,
        "distance_m": 3.2,
        "match_method": "nearest_within_50m",
    }
    assert building_fact.confidence is Confidence.MEDIUM
    assert report.rating.rating is ExposureRating.LOW


def test_nearest_mapped_hydrology_is_context_only():
    hydrology = HydrologyMatch("way/1", "drain", "Assi Nala", 84.25)

    report = analyze_flood_sample(
        sample({period: None for period in RETURN_PERIODS}),
        25.3,
        83.0,
        hydrology=hydrology,
    )

    fact = next(fact for fact in report.facts if fact.field_name == "nearest_mapped_hydrology")
    assert fact.value == {
        "feature_id": "way/1",
        "feature_type": "drain",
        "name": "Assi Nala",
        "distance_m": 84.2,
    }
    assert fact.confidence is Confidence.MEDIUM
    assert report.rating.rating is ExposureRating.LOW


def test_environmental_facts_are_compiled_without_changing_rating():
    environment = EnvironmentSample(50, 0.0, 0.0, 78.44, 1.234)
    observed_water = HydrologyMatch("jrc-gsw/1", "observed_surface_water", None, 120.55)

    report = analyze_flood_sample(
        sample({period: None for period in RETURN_PERIODS}),
        25.3,
        83.0,
        environment=environment,
        observed_water=observed_water,
    )

    facts = {fact.field_name: fact for fact in report.facts}
    assert facts["land_use_class"].value == {"class_id": 50, "class_name": "Built-up"}
    assert facts["nearest_observed_water"].value == {
        "distance_m": 120.5,
        "occurrence_pct_at_point": 0.0,
        "seasonality_months_at_point": 0.0,
    }
    assert facts["elevation_and_slope"].value == {
        "elevation_m": 78.4,
        "slope_degrees": 1.23,
    }
    assert report.rating.rating is ExposureRating.LOW
