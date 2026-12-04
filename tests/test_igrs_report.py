from datetime import UTC, date, datetime
from pathlib import Path

from test_site_screening import CELL, EAST, NORTH, SOUTH, WEST, layers, plot_at

from monsoon_property_intelligence.ingest.processors.igrs_rates import (
    CircleRateLocality,
    CircleRateSnapshot,
    RateListInfo,
    load_snapshot,
)
from monsoon_property_intelligence.site.analysis import analyze_plot, format_inr
from monsoon_property_intelligence.site.context import LocalPlane, SiteContext

__all__ = ["layers"]


def _locality(code: str, name: str, rate: float | None = None) -> CircleRateLocality:
    return CircleRateLocality(
        office_code="349", office="Sadar I", v_code=code, name_hi=name, name_en=name, land_rate=rate
    )


def test_format_inr_uses_indian_units():
    assert format_inr(45_000) == "₹45,000"
    assert format_inr(1_850_000) == "₹18.50 lakh"
    assert format_inr(42_000_000) == "₹4.20 crore"


def _snapshot(lon: float, lat: float) -> CircleRateSnapshot:
    near = _locality("0001", "Near", 18000)
    near.lon, near.lat, near.location_method, near.location_match = lon, lat, "osm_place", "Near"
    near.area_class = "urban"
    farther = _locality("0002", "Farther", 30000)
    farther.lon, farther.lat = lon + 600 * 1e-5, lat
    farther.location_method = "geocoded"
    near.location_verified = farther.location_verified = True
    unplaced = _locality("0003", "Unplaced", 9000)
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
            )
        ],
        localities=[near, farther, unplaced],
        issues=[],
    )


def test_plot_report_gives_nearest_rate_and_minimum_land_value(layers):
    lon, lat = WEST + 180 * CELL, NORTH - 100 * CELL
    plane = LocalPlane((WEST + EAST) / 2, (NORTH + SOUTH) / 2)
    context = SiteContext(plane, None, None, None, None, _snapshot(lon, lat))
    report = analyze_plot(plot_at(180, 100), layers, context, "test", 20)

    section = next(s for s in report.sections if s.key == "circle_rates")
    evidence = {item.key: item for item in section.items}
    assert evidence["circle_nearest"].data["land_rate"] == 18000
    assert evidence["circle_nearest"].source_date == date(2019, 8, 1)
    assert evidence["circle_land_value"].data["value_inr"] == round(18000 * report.area_m2)
    assert evidence["circle_range"].data == {"min": 18000.0, "max": 30000.0, "count": 2}
    assert [r.v_code for r in report.circle_rates] == ["0001", "0002"]
    flag = next(f for f in report.flags if f.title.startswith("Circle rate"))
    assert "not been revised for 7 years" in flag.detail


def test_plot_report_marks_circle_rate_missing_without_a_list(layers):
    context = SiteContext(LocalPlane((WEST + EAST) / 2, (NORTH + SOUTH) / 2), None, None, None)
    report = analyze_plot(plot_at(180, 100), layers, context, "test", 20)
    section = next(s for s in report.sections if s.key == "circle_rates")
    assert section.items[0].missing_reason == "circle_rates_missing"
    assert any("Circle rate" in gap for gap in report.gaps)


def test_circle_snapshot_round_trip(tmp_path: Path):
    snapshot = _snapshot(82.97, 25.32)
    path = tmp_path / "circle_rates_varanasi.json"
    path.write_text(snapshot.model_dump_json(), encoding="utf-8")
    assert load_snapshot(path) == snapshot
    assert load_snapshot(tmp_path / "missing.json") is None


def test_unverified_name_matches_are_not_used_for_the_plot(layers):
    lon, lat = WEST + 180 * CELL, NORTH - 100 * CELL
    snapshot = _snapshot(lon, lat)
    for item in snapshot.localities:
        item.location_verified = False
    plane = LocalPlane((WEST + EAST) / 2, (NORTH + SOUTH) / 2)
    context = SiteContext(plane, None, None, None, None, snapshot)
    report = analyze_plot(plot_at(180, 100), layers, context, "test", 20)

    section = next(s for s in report.sections if s.key == "circle_rates")
    assert [item.key for item in section.items] == ["circle_nearest"]
    assert section.items[0].value == "Enter the deed's locality under Check a deal"
    assert report.circle_rates == []
    assert not any(flag.title.startswith("Circle rate") for flag in report.flags)
