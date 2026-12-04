from __future__ import annotations

from collections.abc import Mapping

from monsoon_property_intelligence.domain.models import (
    Confidence,
    ExposureFact,
    ExposureRating,
    RatingResult,
)

RETURN_PERIODS = (10, 20, 50, 75, 100, 200, 500)
MEANINGFUL_DEPTH_M = 0.10
HIGH_RP50_DEPTH_M = 1.0
POLICY_VERSION = "v1"


def flood_depth_field(return_period: int) -> str:
    return f"flood_depth_rp{return_period}_max_m"


def rate_exposure(facts: Mapping[str, ExposureFact]) -> RatingResult:
    required_fields = [flood_depth_field(period) for period in RETURN_PERIODS]
    missing_fields = [
        field
        for field in required_fields
        if field not in facts or facts[field].confidence is Confidence.UNAVAILABLE
    ]
    if missing_fields:
        return RatingResult(
            rating=ExposureRating.UNDETERMINED,
            evidence_confidence=Confidence.UNAVAILABLE,
            policy_version=POLICY_VERSION,
            rationale=["Required JRC river flood hazard evidence is unavailable."],
            missing_fields=missing_fields,
        )

    depths = {period: _numeric_value(facts[flood_depth_field(period)]) for period in RETURN_PERIODS}
    evidence_confidence = min(
        (facts[field].confidence for field in required_fields),
        key=_confidence_rank,
    )

    if depths[10] >= MEANINGFUL_DEPTH_M or depths[20] >= MEANINGFUL_DEPTH_M:
        return RatingResult(
            rating=ExposureRating.HIGH,
            evidence_confidence=evidence_confidence,
            policy_version=POLICY_VERSION,
            rationale=["Modeled inundation is present in the 10- or 20-year return period."],
        )

    if depths[50] >= HIGH_RP50_DEPTH_M:
        return RatingResult(
            rating=ExposureRating.HIGH,
            evidence_confidence=evidence_confidence,
            policy_version=POLICY_VERSION,
            rationale=["Modeled maximum depth is at least 1.0 m in the 50-year return period."],
        )

    if any(depths[period] >= MEANINGFUL_DEPTH_M for period in RETURN_PERIODS[2:]):
        return RatingResult(
            rating=ExposureRating.MODERATE,
            evidence_confidence=evidence_confidence,
            policy_version=POLICY_VERSION,
            rationale=["Modeled inundation is present only in a 50- to 500-year return period."],
        )

    return RatingResult(
        rating=ExposureRating.LOW,
        evidence_confidence=evidence_confidence,
        policy_version=POLICY_VERSION,
        rationale=["No required JRC return period reaches the 0.10 m inundation threshold."],
    )


def _confidence_rank(confidence: Confidence) -> int:
    return {
        Confidence.UNAVAILABLE: 0,
        Confidence.LOW: 1,
        Confidence.MEDIUM: 2,
        Confidence.HIGH: 3,
    }[confidence]


def _numeric_value(fact: ExposureFact) -> float:
    if not isinstance(fact.value, int | float) or isinstance(fact.value, bool):
        raise ValueError(f"{fact.field_name} must contain a numeric value")
    return float(fact.value)
