from datetime import UTC, date, datetime
from pathlib import Path

from test_site_screening import CELL, EAST, NORTH, SOUTH, WEST, layers, plot_at

from monsoon_property_intelligence.config import BoundingBox, get_source_registry
from monsoon_property_intelligence.ingest.downloaders.up_rera import (
    ARTIFACT_TEMPLATE,
    SOURCE_KEY,
    ListingRow,
    ReraSnapshot,
    SummaryFacts,
    build_projects,
    check_location,
    derive_status,
    load_snapshot,
    parse_completed,
    parse_deregistered,
    parse_listing,
    parse_map_payload,
    parse_summary,
)
from monsoon_property_intelligence.site.analysis import analyze_plot
from monsoon_property_intelligence.site.context import LocalPlane, SiteContext

__all__ = ["layers"]

DISTRICT = BoundingBox(west=82.65, south=25.08, east=83.30, north=25.60)


def _grid_row(n: int, name: str, reg: str, district: str, end: str, default: bool) -> str:
    flag = (
        f'<br><span id="grdPojDetail_ctl{n:02d}_Label2" style="color:Red;">(Default on QPR)</span>'
        if default
        else ""
    )
    return f"""
<tr role="row"><td>{n}</td><td>
  <span id="grdPojDetail_ctl{n:02d}_lblPromoter"><ul><li> ACME BUILDERS PVT LTD</li></ul></span>
</td><td><span id="grdPojDetail_ctl{n:02d}_lblProjectName">{name}</span>{flag}</td>
<td><span id="grdPojDetail_ctl{n:02d}_lblRegistrationNo">{reg}</span></td>
<td><span id="grdPojDetail_ctl{n:02d}_lblProjectType">Residential</span></td>
<td><span id="grdPojDetail_ctl{n:02d}_lblDistrict">{district}</span></td>
<td><span id="grdPojDetail_ctl{n:02d}_lblStartDate">01-07-2022</span></td>
<td><span id="grdPojDetail_ctl{n:02d}_lblEndDate">{end}</span></td>
<td><span id="grdPojDetail_ctl{n:02d}_lblRegDate">27-07-2022</span></td>
<td><a href="Projectsummary?A=x+y%3D&amp;B=1" id="anchorViewProject">view</a></td></tr>"""


LISTING = (
    "<table><tr><td>header</td></tr>"
    + _grid_row(2, "KASHI HEIGHTS", "UPRERAPRJ100", "Varanasi", "25-07-2027", False)
    + _grid_row(3, "GANGA VIEW &amp; CO", "UPRERAPRJ200/07/2024", "Varanasi", "30-09-2020", True)
    + _grid_row(4, "NOIDA TOWERS", "UPRERAPRJ300", "Gautam Buddha Nagar", "01-01-2030", False)
    + "</table>"
)

SUMMARY = """
<html><head><script>var x = "Tehsil Wrong";</script></head><body>
<span id="ctl00_ContentPlaceHolder1_lblprojectname">KASHI HEIGHTS</span>
Registration Number UPRERAPRJ100 Project Registration Date 24-09-2022
Proposed Start Date : 18-09-2022 Declared Date Of Completion 25-07-2027
<a href="mapview_project.aspx?form=542708">View On Map</a>
Contact Details Promoter Mobile Number 9999999999 Project Location State Uttar Pradesh
District Varanasi Tehsil Pindra ** Project Address Promoter Detail Name ACME
Mobile 8888888888 Email someone@example.com Promoter's Address 1 Some Lane
Number of the projects of the promoter 2 Total complaints against the promoter 3
(Under Registration - 0 ) Total no. of complaints in respect to this Project 1
</body></html>"""


def test_rera_source_is_registered():
    source = get_source_registry().sources[SOURCE_KEY]
    assert source.expected_artifacts == [ARTIFACT_TEMPLATE.format(district="varanasi")]
    assert source.required is False


def test_listing_parses_every_row_and_the_progress_report_warning():
    rows = parse_listing(LISTING)

    assert [row.registration_no for row in rows] == [
        "UPRERAPRJ100",
        "UPRERAPRJ200/07/2024",
        "UPRERAPRJ300",
    ]
    first, second, _ = rows
    assert first.promoter == "ACME BUILDERS PVT LTD"
    assert first.end_date == date(2027, 7, 25)
    assert first.qpr_default is False
    assert second.name == "GANGA VIEW & CO"
    assert second.qpr_default is True
    assert first.summary_path == "Projectsummary?A=x+y%3D&B=1"


def test_summary_keeps_project_facts_and_no_contact_details():
    facts = parse_summary(SUMMARY)

    assert facts == SummaryFacts(
        map_form_id="542708",
        declared_completion=date(2027, 7, 25),
        tehsil="Pindra",
        promoter_project_count=2,
        promoter_complaints=3,
        project_complaints=1,
    )
    dumped = facts.model_dump_json()
    for personal in ("9999999999", "8888888888", "someone@example.com", "Some Lane"):
        assert personal not in dumped


def test_map_payload_and_location_checks():
    good = {"d": '[{"lat": "25.3860158", "long": "82.9613183"}]'}
    assert parse_map_payload(good) == (82.9613183, 25.3860158)
    assert parse_map_payload({"d": "[]"}) is None
    assert parse_map_payload({"d": '[{"lat": "0", "long": "0"}]'}) is None
    assert parse_map_payload({}) is None

    assert check_location((82.96, 25.38), DISTRICT) == ("ok", 82.96, 25.38)
    assert check_location((25.38, 82.96), DISTRICT) == ("swapped", 82.96, 25.38)
    assert check_location((77.5, 28.5), DISTRICT)[0] == "outside_area"
    assert check_location(None, DISTRICT) == ("missing", None, None)


def test_status_lists_and_derived_status():
    completed_page = (
        '<span id="ctl00_ContentPlaceHolder1_GridComplete_ctl02_lblRegistrationNo">'
        "UPRERAPRJ500</span>"
        "__doPostBack(&#39;ctl00$ContentPlaceHolder1$GridComplete&#39;,&#39;Page$2&#39;)"
    )
    assert parse_completed(completed_page) == ({"UPRERAPRJ500"}, [2])

    defaulters = (
        '<span id="ctl00_ContentPlaceHolder1_grd_black_ctl02_lbl_regno">UPRERAPRJ600</span>'
        '<span id="ctl00_ContentPlaceHolder1_grd_black_ctl02_lbl_prjdistrict">Varanasi</span>'
        '<span id="ctl00_ContentPlaceHolder1_grd_black_ctl03_lbl_regno">UPRERAPRJ700</span>'
        '<span id="ctl00_ContentPlaceHolder1_grd_black_ctl03_lbl_prjdistrict">Lucknow</span>'
    )
    assert parse_deregistered(defaulters, "Varanasi") == {"UPRERAPRJ600"}

    today = date(2026, 12, 1)
    assert derive_status("UPRERAPRJ600", None, set(), {"UPRERAPRJ600"}, today) == "deregistered"
    assert derive_status("UPRERAPRJ500/07/2024", None, {"UPRERAPRJ500"}, set(), today) == (
        "completed"
    )
    assert derive_status("UPRERAPRJ1", date(2025, 1, 1), set(), set(), today) == (
        "past_declared_completion"
    )
    assert derive_status("UPRERAPRJ1", date(2027, 1, 1), set(), set(), today) == "ongoing"


def test_build_projects_combines_sources():
    rows = [row for row in parse_listing(LISTING) if row.district == "Varanasi"]
    summaries = {"UPRERAPRJ100": parse_summary(SUMMARY)}
    points: dict[str, tuple[float, float] | None] = {
        "UPRERAPRJ100": (82.96, 25.38),
        "UPRERAPRJ200/07/2024": (77.5, 28.5),
    }
    projects = build_projects(rows, summaries, points, set(), set(), DISTRICT, date(2026, 12, 1))

    by_reg = {project.registration_no: project for project in projects}
    assert by_reg["UPRERAPRJ100"].status == "ongoing"
    assert by_reg["UPRERAPRJ100"].tehsil == "Pindra"
    assert by_reg["UPRERAPRJ100"].source_url == (
        "https://www.up-rera.in/Projectsummary?A=x+y%3D&B=1"
    )
    assert by_reg["UPRERAPRJ200/07/2024"].status == "past_declared_completion"
    assert by_reg["UPRERAPRJ200/07/2024"].location_check == "outside_area"


def _row(reg: str, name: str, end: date, default: bool = False) -> ListingRow:
    return ListingRow(
        registration_no=reg,
        name=name,
        promoter="ACME",
        project_type="Residential",
        district="Varanasi",
        start_date=date(2022, 1, 1),
        end_date=end,
        registered_on=date(2022, 1, 1),
        qpr_default=default,
        summary_path=None,
    )


def _snapshot(lon: float, lat: float) -> ReraSnapshot:
    rows = [
        _row("UPRERAPRJ1", "NEXT DOOR", date(2025, 3, 1), default=True),
        _row("UPRERAPRJ2", "SOON", date(2027, 6, 1)),
        _row("UPRERAPRJ3", "FAR AWAY", date(2027, 6, 1)),
        _row("UPRERAPRJ4", "NO POINT", date(2027, 6, 1)),
    ]
    points: dict[str, tuple[float, float] | None] = {
        "UPRERAPRJ1": (lon + 0.0005, lat),  # about 50 m east
        "UPRERAPRJ2": (lon + 0.01, lat),  # about 1 km east
        "UPRERAPRJ3": (lon + 0.05, lat),  # about 5 km east
        "UPRERAPRJ4": None,
    }
    projects = build_projects(rows, {}, points, set(), set(), DISTRICT, date(2026, 12, 1))
    return ReraSnapshot(
        district="Varanasi",
        retrieved_at=datetime(2026, 12, 1, tzinfo=UTC),
        source="test",
        method="test",
        projects=projects,
    )


def test_plot_report_counts_nearby_rera_projects_and_warns_next_door(layers):
    lon, lat = WEST + 180 * CELL, NORTH - 100 * CELL
    context = SiteContext(
        LocalPlane((WEST + EAST) / 2, (NORTH + SOUTH) / 2), None, None, None, _snapshot(lon, lat)
    )
    report = analyze_plot(plot_at(180, 100, 1.0), layers, context, "test", 20)

    section = next(s for s in report.sections if s.key == "rera")
    evidence = {item.key: item for item in section.items}
    assert evidence["rera_nearby"].data["count"] == 2
    assert evidence["rera_nearby"].data["by_status"]["past_declared_completion"] == 1
    assert "1 of the district's 4" in (evidence["rera_nearby"].detail or "")
    assert evidence["rera_pipeline"].data["count"] == 1
    assert evidence["rera_warnings"].data["count"] == 1
    assert [p.name for p in report.rera_projects] == ["NEXT DOOR", "SOON"]
    assert any(flag.severity == "caution" and "NEXT DOOR" in flag.title for flag in report.flags)


def test_plot_report_marks_rera_as_missing_without_a_snapshot(layers):
    context = SiteContext(LocalPlane((WEST + EAST) / 2, (NORTH + SOUTH) / 2), None, None, None)
    report = analyze_plot(plot_at(180, 100), layers, context, "test", 20)

    section = next(s for s in report.sections if s.key == "rera")
    assert section.items[0].missing_reason == "rera_snapshot_missing"
    assert report.rera_projects == []
    assert any("UP-RERA" in gap for gap in report.gaps)


def test_snapshot_round_trip(tmp_path: Path):
    snapshot = _snapshot(82.97, 25.32)
    path = tmp_path / "up_rera_varanasi.json"
    path.write_text(snapshot.model_dump_json(), encoding="utf-8")
    assert load_snapshot(path) == snapshot
    assert load_snapshot(tmp_path / "missing.json") is None
