from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from test_site_screening import EAST, NORTH, SOUTH, WEST, layers, plot_at

from monsoon_property_intelligence.ingest.downloaders.up_rera import ReraProject
from monsoon_property_intelligence.ingest.processors.igrs_rates import (
    Amendment,
    CircleRateLocality,
    CircleRateSnapshot,
    RateListInfo,
    RoadRate,
)
from monsoon_property_intelligence.site.analysis import analyze_plot
from monsoon_property_intelligence.site.context import LocalPlane, SiteContext
from monsoon_property_intelligence.site.deal import (
    DealError,
    DealTerms,
    check_deal,
    load_deal_rules,
    stamp_duty,
    value_deal,
)

__all__ = ["layers"]

RULES = load_deal_rules(Path(__file__).parents[1] / "config" / "deal-rules.yaml")
TODAY = date(2026, 12, 2)


def _locality(**changes: object) -> CircleRateLocality:
    base = CircleRateLocality(
        office_code="349",
        office="Sadar I",
        v_code="0001",
        name_hi="पाण्डेयपुर",
        name_en="Pandeypur",
        land_rate=20000,
        area_class="urban",
        road_rates=[RoadRate(segment="NH31 frontage", land_rate=35000)],
    )
    return base.model_copy(update=changes)


def _snapshot(locality: CircleRateLocality, amendments: list[Amendment] | None = None):
    return CircleRateSnapshot(
        district="Varanasi",
        built_at=datetime(2026, 12, 2, tzinfo=UTC),
        source="test",
        method="test",
        model="test",
        lists=[
            RateListInfo(
                office_code="349",
                office="Sadar I",
                effective_from=date(2019, 8, 1),
                pdf="RateList_349_01-08-2019.pdf",
                pages=96,
                page_kinds={},
                amendments=amendments or [],
            )
        ],
        localities=[locality],
        issues=[],
    )


def _terms(**changes: object) -> DealTerms:
    return DealTerms(office_code="349", v_code="0001", asking_price_inr=5_000_000).model_copy(
        update=changes
    )


def _report(layers):
    context = SiteContext(LocalPlane((WEST + EAST) / 2, (NORTH + SOUTH) / 2), None, None, None)
    return analyze_plot(plot_at(180, 100), layers, context, "test", 20)


def test_stamp_duty_applies_womens_concession_only_up_to_the_ceiling():
    assert stamp_duty(5_000_000, "man", RULES)[0] == 350_000
    assert stamp_duty(5_000_000, "woman", RULES)[0] == 300_000
    assert stamp_duty(5_000_000, "joint", RULES)[0] == 325_000
    # Above the ceiling only the first Rs 1 crore gets the 1% concession.
    assert stamp_duty(30_000_000, "woman", RULES)[0] == 2_100_000 - 100_000


def test_duty_is_charged_on_circle_value_when_price_is_lower():
    valuation = value_deal(_locality(), _terms(area_m2=200, asking_price_inr=3_000_000), 0, RULES)
    assert valuation.circle_value_inr == 4_000_000
    assert valuation.duty_base_inr == 4_000_000
    assert valuation.stamp_duty_inr == 280_000
    assert valuation.registration_fee_inr == 40_000
    assert valuation.total_cash_inr == 3_000_000 + 280_000 + 40_000
    assert valuation.premium_pct == -25.0


def test_road_and_outside_ward_rates_are_used_when_chosen():
    locality = _locality(land_rate_outside_ward=12000)
    road = value_deal(locality, _terms(area_m2=100, road_segment="NH31 frontage"), 0, RULES)
    assert road.rate_per_m2 == 35000
    outside = value_deal(locality, _terms(area_m2=100, outside_ward=True), 0, RULES)
    assert outside.rate_per_m2 == 12000
    with pytest.raises(DealError):
        value_deal(_locality(), _terms(outside_ward=True), 100, RULES)
    with pytest.raises(DealError):
        value_deal(locality, _terms(road_segment="Unknown road"), 100, RULES)


def test_price_far_below_circle_value_stops_the_deal(layers):
    report = _report(layers)
    terms = _terms(area_m2=250, asking_price_inr=2_000_000)  # circle value Rs 50 lakh
    result = check_deal(report, _snapshot(_locality()), terms, RULES, None, False, TODAY)
    assert result.verdict == "stop"
    assert result.issues[0].title == "Asking price is 60% below the official minimum value"
    assert any(issue.title.startswith("The rate list in use dates from") for issue in result.issues)


def test_deregistered_project_and_amended_locality_are_raised(layers):
    report = _report(layers)
    amendment = Amendment(
        pdf="RateList_349_01-08-2021.pdf",
        effective_from=date(2021, 8, 1),
        order="test order",
        summary="Valued at the inside-ward rate.",
    )
    locality = _locality(amended_by=["RateList_349_01-08-2021.pdf"])
    project = ReraProject(
        registration_no="UPRERAPRJ1",
        name="Test Towers",
        promoter="Test Builders",
        project_type="Residential",
        district="Varanasi",
        tehsil=None,
        start_date=None,
        declared_completion=date(2020, 1, 1),
        registered_on=None,
        status="deregistered",
        qpr_default=True,
        promoter_project_count=None,
        promoter_complaints=None,
        project_complaints=None,
        lon=None,
        lat=None,
        location_check="missing",
        source_url=None,
    )
    terms = _terms(area_m2=200, asking_price_inr=9_000_000, rera_registration_no="UPRERAPRJ1")
    result = check_deal(
        report, _snapshot(locality, [amendment]), terms, RULES, project, False, TODAY
    )
    titles = [issue.title for issue in result.issues]
    assert result.verdict == "stop"
    assert titles[0] == "Test Towers has been de-registered by UP-RERA"
    assert "A later order changes this locality's rate" in titles
    assert any(item.title.startswith("RERA registration") for item in result.checklist)


def test_rural_locality_adds_land_use_change_check(layers):
    report = _report(layers)
    locality = _locality(area_class="rural")
    result = check_deal(report, _snapshot(locality), _terms(area_m2=200), RULES, None, False, TODAY)
    item = next(item for item in result.checklist if "Section 80" in item.title)
    assert item.triggered


def test_unknown_locality_is_rejected(layers):
    with pytest.raises(DealError):
        check_deal(
            _report(layers),
            _snapshot(_locality()),
            _terms(v_code="9999"),
            RULES,
            None,
            False,
            TODAY,
        )
