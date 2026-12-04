from datetime import UTC, date, datetime

import pytest

from monsoon_property_intelligence.domain.models import (
    Confidence,
    ExposureFact,
    ExposureRating,
)
from monsoon_property_intelligence.rating.policy import (
    RETURN_PERIODS,
    flood_depth_field,
    rate_exposure,
)


def make_facts(depths: dict[int, float], confidence: Confidence = Confidence.LOW):
    return {
        flood_depth_field(period): ExposureFact(
            field_name=flood_depth_field(period),
            value=depths.get(period, 0.0),
            unit="m",
            source_dataset="jrc_global_river_flood_hazard_v2_1_2",
            source_date=date(2026, 1, 12),
            confidence=confidence,
            method="building_footprint_max",
            resolution_m=90,
            computed_at=datetime.now(UTC),
        )
        for period in RETURN_PERIODS
    }


@pytest.mark.parametrize(
    ("depths", "expected"),
    [
        ({}, ExposureRating.LOW),
        ({500: 0.10}, ExposureRating.MODERATE),
        ({50: 1.0}, ExposureRating.HIGH),
        ({20: 0.10}, ExposureRating.HIGH),
    ],
)
def test_rating_boundaries(depths, expected):
    assert rate_exposure(make_facts(depths)).rating is expected


def test_missing_required_hazard_is_undetermined():
    facts = make_facts({})
    del facts[flood_depth_field(75)]

    result = rate_exposure(facts)

    assert result.rating is ExposureRating.UNDETERMINED
    assert result.evidence_confidence is Confidence.UNAVAILABLE
    assert result.missing_fields == [flood_depth_field(75)]


def test_unavailable_fact_requires_reason():
    with pytest.raises(ValueError, match="missing_reason"):
        ExposureFact(
            field_name="elevation_m",
            source_dataset="copernicus_dem_glo30",
            source_date=date(2024, 1, 1),
            confidence=Confidence.UNAVAILABLE,
            method="point_sample",
            computed_at=datetime.now(UTC),
        )


def test_non_numeric_hazard_depth_is_rejected():
    facts = make_facts({})
    field = flood_depth_field(100)
    facts[field] = facts[field].model_copy(update={"value": "not-a-depth"})

    with pytest.raises(ValueError, match="numeric value"):
        rate_exposure(facts)
