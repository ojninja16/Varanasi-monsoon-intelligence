"""Registered real-estate projects for one district from the UP-RERA public portal.

The portal has no bulk export. This adapter reads the same public pages a visitor sees:

1. the registered-projects list (one large ASP.NET page reached by a postback from the
   home page), filtered here to one district;
2. each project's summary page, for the declared completion date, tehsil and complaint
   counts, and for the internal id the portal's map uses;
3. the portal's map data call, for the coordinates the promoter registered;
4. the completed-projects and de-registered-projects lists, for status.

Only project-level facts are kept. The summary pages also show promoters' and
co-promoters' phone numbers, e-mail addresses and home addresses; none of that is parsed
or stored.

Coordinates are entered by promoters. Each record carries a ``location_check`` so that
missing, swapped or out-of-area points can be excluded from plot reports.
"""

from __future__ import annotations

import html
import json
import re
import time
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from importlib import import_module
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from monsoon_property_intelligence.config import BoundingBox, SourceRegistry
from monsoon_property_intelligence.ingest.manifest import create_manifest

SOURCE_KEY = "up_rera_projects"
BASE_URL = "https://www.up-rera.in/"
USER_AGENT = "Mozilla/5.0 (compatible; MonsoonPropertyIntelligence research prototype)"
ARTIFACT_TEMPLATE = "up_rera_{district}.json"

LocationCheck = Literal["ok", "swapped", "outside_area", "missing"]
ReraStatus = Literal["ongoing", "past_declared_completion", "completed", "deregistered"]

_HIDDEN_INPUT = re.compile(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"')
_GRID_FIELD = re.compile(r'id="grdPojDetail_ctl\d+_(\w+)"[^>]*>(.*?)</span>', re.S)
_SUMMARY_LINK = re.compile(r'href="(Projectsummary\?[^"]+)"')
_MAP_FORM_ID = re.compile(r"mapview_project\.aspx\?form=(\d+)")
_COMPLETED_REG = re.compile(
    r'id="ctl00_ContentPlaceHolder1_GridComplete_ctl\d+_lblRegistrationNo"[^>]*>(.*?)</span>', re.S
)
_COMPLETED_PAGES = re.compile(r"GridComplete&#39;,&#39;Page\$(\d+)&#39;")
_DEFAULTER_ROW = re.compile(
    r'id="ctl00_ContentPlaceHolder1_grd_black_ctl\d+_lbl_regno"[^>]*>(.*?)</span>.*?'
    r'id="ctl00_ContentPlaceHolder1_grd_black_ctl\d+_lbl_prjdistrict"[^>]*>(.*?)</span>',
    re.S,
)
_REGISTRATION = re.compile(r"UPRERA[A-Z]{3}\d+")


class ListingRow(BaseModel):
    """One row of the public registered-projects list."""

    model_config = ConfigDict(frozen=True)

    registration_no: str
    name: str
    promoter: str
    project_type: str
    district: str
    start_date: date | None
    end_date: date | None
    registered_on: date | None
    qpr_default: bool
    summary_path: str | None


class SummaryFacts(BaseModel):
    """Project-level facts from a summary page. Personal contact details are not parsed."""

    model_config = ConfigDict(frozen=True)

    map_form_id: str | None = None
    declared_completion: date | None = None
    tehsil: str | None = None
    promoter_project_count: int | None = None
    promoter_complaints: int | None = None
    project_complaints: int | None = None


class ReraProject(BaseModel):
    model_config = ConfigDict(frozen=True)

    registration_no: str
    name: str
    promoter: str
    project_type: str
    district: str
    tehsil: str | None
    start_date: date | None
    declared_completion: date | None
    registered_on: date | None
    status: ReraStatus
    qpr_default: bool
    promoter_project_count: int | None
    promoter_complaints: int | None
    project_complaints: int | None
    lon: float | None
    lat: float | None
    location_check: LocationCheck
    source_url: str | None


class ReraSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    district: str
    retrieved_at: datetime
    source: str
    method: str
    projects: list[ReraProject]


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _date(value: str | None) -> date | None:
    if not value:
        return None
    match = re.search(r"(\d{2})-(\d{2})-(\d{4})", value)
    if not match:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def hidden_fields(page: str) -> dict[str, str]:
    return {name: html.unescape(value) for name, value in _HIDDEN_INPUT.findall(page)}


def parse_listing(page: str) -> list[ListingRow]:
    """Parse every row of the registered-projects grid."""
    rows: list[ListingRow] = []
    for chunk in page.split("<tr"):
        if "lblRegistrationNo" not in chunk:
            continue
        fields: dict[str, str] = {}
        flags: list[str] = []
        for key, value in _GRID_FIELD.findall(chunk):
            text = _text(value)
            if key.startswith("Label"):
                flags.append(text)
            else:
                fields[key] = text
        link = _SUMMARY_LINK.search(chunk)
        registration = fields.get("lblRegistrationNo", "")
        if not registration:
            continue
        rows.append(
            ListingRow(
                registration_no=registration,
                name=fields.get("lblProjectName", ""),
                promoter=fields.get("lblPromoter", ""),
                project_type=fields.get("lblProjectType", ""),
                district=fields.get("lblDistrict", ""),
                start_date=_date(fields.get("lblStartDate")),
                end_date=_date(fields.get("lblEndDate")),
                registered_on=_date(fields.get("lblRegDate")),
                qpr_default=any("default on qpr" in flag.lower() for flag in flags),
                summary_path=html.unescape(link.group(1)) if link else None,
            )
        )
    return rows


def _labelled(text: str, label: str, pattern: str) -> str | None:
    match = re.search(re.escape(label) + r"\s*:?\s*" + pattern, text, re.I)
    return match.group(1) if match else None


def parse_summary(page: str) -> SummaryFacts:
    """Extract the few project-level facts the reports use.

    Works on visible text, so it reads only labelled values and never the contact block.
    """
    form = _MAP_FORM_ID.search(page)
    body = re.sub(r"(?s)<script.*?</script>|<style.*?</style>", " ", page)
    text = _text(body)

    def number(label: str) -> int | None:
        value = _labelled(text, label, r"(\d+)")
        return int(value) if value is not None else None

    tehsil = _labelled(text, "Tehsil", r"([A-Za-z][A-Za-z .()*-]{1,40}?)\s+(?:Project Address|$)")
    return SummaryFacts(
        map_form_id=form.group(1) if form else None,
        declared_completion=_date(
            _labelled(text, "Declared Date Of Completion", r"(\d{2}-\d{2}-\d{4})")
        ),
        tehsil=tehsil.replace("*", "").strip() if tehsil else None,
        promoter_project_count=number("Number of the projects of the promoter"),
        promoter_complaints=number("Total complaints against the promoter"),
        project_complaints=number("Total no. of complaints in respect to this Project"),
    )


def parse_map_payload(payload: dict[str, Any]) -> tuple[float, float] | None:
    """Return (lon, lat) from the portal's map data call, if the promoter supplied one."""
    try:
        rows = json.loads(payload["d"])
        lat = float(rows[0]["lat"])
        lon = float(rows[0]["long"])
    except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError):
        return None
    if lat == 0 and lon == 0:
        return None
    return lon, lat


def check_location(
    point: tuple[float, float] | None, area: BoundingBox
) -> tuple[LocationCheck, float | None, float | None]:
    """Classify a promoter-entered point against the area of interest.

    A point whose latitude and longitude are swapped is corrected and marked ``swapped``.
    """
    if point is None:
        return "missing", None, None
    lon, lat = point

    def inside(x: float, y: float) -> bool:
        return area.west <= x <= area.east and area.south <= y <= area.north

    if inside(lon, lat):
        return "ok", lon, lat
    if inside(lat, lon):
        return "swapped", lat, lon
    return "outside_area", lon, lat


def parse_completed(page: str) -> tuple[set[str], list[int]]:
    regs = {_text(value) for value in _COMPLETED_REG.findall(page)}
    pages = sorted({int(number) for number in _COMPLETED_PAGES.findall(page)})
    return regs, pages


def parse_deregistered(page: str, district: str) -> set[str]:
    found: set[str] = set()
    for registration, row_district in _DEFAULTER_ROW.findall(page):
        if _text(row_district).lower() == district.lower():
            match = _REGISTRATION.search(_text(registration))
            if match:
                found.add(match.group(0))
    return found


def derive_status(
    registration_no: str,
    declared_completion: date | None,
    completed: set[str],
    deregistered: set[str],
    today: date,
) -> ReraStatus:
    base = _REGISTRATION.search(registration_no)
    key = base.group(0) if base else registration_no
    if key in deregistered or registration_no in deregistered:
        return "deregistered"
    if key in completed or registration_no in completed:
        return "completed"
    if declared_completion is not None and declared_completion < today:
        return "past_declared_completion"
    return "ongoing"


class _Portal:
    def __init__(self, delay_s: float) -> None:
        httpx: Any = import_module("httpx")
        self.client = httpx.Client(
            base_url=BASE_URL,
            follow_redirects=True,
            timeout=300,
            headers={"User-Agent": USER_AGENT},
        )
        self.delay_s = delay_s

    def _pause(self) -> None:
        if self.delay_s:
            time.sleep(self.delay_s)

    def postback(self, target: str, page: str | None = None, path: str = "") -> str:
        if page is None:
            page = self.client.get(path).text
            self._pause()
        form = hidden_fields(page)
        target_name, _, argument = target.partition("|")
        form.update({"__EVENTTARGET": target_name, "__EVENTARGUMENT": argument})
        response = self.client.post(path, data=form)
        response.raise_for_status()
        self._pause()
        return str(response.text)

    def get(self, path: str) -> str:
        response = self.client.get(path)
        response.raise_for_status()
        self._pause()
        return str(response.text)

    def coordinates(self, form_id: str) -> tuple[float, float] | None:
        response = self.client.post(
            "WebService1.asmx/ProjectOnMAp_distinct",
            content=f"{{prjid: '{form_id}'}}",
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        self._pause()
        if response.status_code != 200:
            return None
        return parse_map_payload(response.json())

    def close(self) -> None:
        self.client.close()


def _previous(path: Path) -> dict[str, ReraProject]:
    if not path.is_file():
        return {}
    try:
        snapshot = ReraSnapshot.model_validate_json(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return {project.registration_no: project for project in snapshot.projects}


def build_projects(
    rows: Iterable[ListingRow],
    summaries: dict[str, SummaryFacts],
    points: dict[str, tuple[float, float] | None],
    completed: set[str],
    deregistered: set[str],
    area: BoundingBox,
    today: date,
) -> list[ReraProject]:
    projects: list[ReraProject] = []
    for row in rows:
        facts = summaries.get(row.registration_no, SummaryFacts())
        check, lon, lat = check_location(points.get(row.registration_no), area)
        completion = facts.declared_completion or row.end_date
        projects.append(
            ReraProject(
                registration_no=row.registration_no,
                name=row.name,
                promoter=row.promoter,
                project_type=row.project_type,
                district=row.district,
                tehsil=facts.tehsil,
                start_date=row.start_date,
                declared_completion=completion,
                registered_on=row.registered_on,
                status=derive_status(
                    row.registration_no, completion, completed, deregistered, today
                ),
                qpr_default=row.qpr_default,
                promoter_project_count=facts.promoter_project_count,
                promoter_complaints=facts.promoter_complaints,
                project_complaints=facts.project_complaints,
                lon=lon,
                lat=lat,
                location_check=check,
                source_url=BASE_URL + row.summary_path if row.summary_path else None,
            )
        )
    projects.sort(key=lambda project: project.registration_no)
    return projects


def download_rera(
    output_dir: Path,
    registry: SourceRegistry,
    district: str,
    area: BoundingBox,
    delay_s: float = 1.5,
    refresh_details: bool = False,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Fetch the district's registered projects and write a JSON snapshot with a manifest.

    Summary pages and coordinates are reused from the previous snapshot for projects that
    were already located, unless ``refresh_details`` is set. Status lists are always
    re-read because statuses change.
    """
    say = progress or (lambda message: None)
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / ARTIFACT_TEMPLATE.format(district=district.lower())
    previous = {} if refresh_details else _previous(destination)
    portal = _Portal(delay_s)
    try:
        say("Reading the registered-projects list (a large page; this takes about a minute)")
        listing = portal.postback("ctl00$ContentPlaceHolder1$lnkRegisteredProjects")
        all_rows = parse_listing(listing)
        if not all_rows:
            raise RuntimeError("UP-RERA returned no project rows; the page layout may have changed")
        rows = [row for row in all_rows if row.district.lower() == district.lower()]
        say(f"{len(all_rows)} projects statewide, {len(rows)} in {district}")

        say("Reading the completed and de-registered lists")
        completed_page = portal.postback("ctl00$ContentPlaceHolder1$lnkCompletedProjects")
        # Only the first page is readable: as of 2026-12-01 the portal's own pager returns a
        # server error for page 2 onwards, in a browser too. So "completed" is incomplete,
        # and a project past its declared date may well be finished.
        completed, _ = parse_completed(completed_page)
        deregistered = parse_deregistered(
            portal.postback("ctl00$ContentPlaceHolder1$lnkDefaulter"), district
        )
        say(
            f"{len(completed)} completed statewide, {len(deregistered)} de-registered in {district}"
        )

        summaries: dict[str, SummaryFacts] = {}
        points: dict[str, tuple[float, float] | None] = {}
        for index, row in enumerate(rows, start=1):
            old = previous.get(row.registration_no)
            if old is not None and old.lon is not None and old.lat is not None:
                summaries[row.registration_no] = SummaryFacts(
                    declared_completion=old.declared_completion,
                    tehsil=old.tehsil,
                    promoter_project_count=old.promoter_project_count,
                    promoter_complaints=old.promoter_complaints,
                    project_complaints=old.project_complaints,
                )
                points[row.registration_no] = (old.lon, old.lat)
                continue
            if row.summary_path is None:
                continue
            try:
                facts = parse_summary(portal.get(row.summary_path))
                summaries[row.registration_no] = facts
                points[row.registration_no] = (
                    portal.coordinates(facts.map_form_id) if facts.map_form_id else None
                )
            except Exception as error:  # one bad page should not lose the whole run
                say(f"  {row.registration_no}: skipped ({type(error).__name__})")
            if index % 10 == 0:
                say(f"  {index}/{len(rows)} project pages read")
    finally:
        portal.close()

    projects = build_projects(
        rows, summaries, points, completed, deregistered, area, datetime.now(UTC).date()
    )
    snapshot = ReraSnapshot(
        district=district,
        retrieved_at=datetime.now(UTC),
        source="UP-RERA public portal (www.up-rera.in)",
        method=(
            "Registered-projects list filtered to the district; declared completion, tehsil "
            "and complaint counts from each project summary page; coordinates from the "
            "portal's project map, as entered by the promoter; status from the portal's "
            "completed and de-registered lists. Personal contact details are not stored."
        ),
        projects=projects,
    )
    temporary = destination.with_suffix(".json.part")
    temporary.write_text(snapshot.model_dump_json(indent=2), encoding="utf-8")
    temporary.replace(destination)
    located = sum(1 for project in projects if project.location_check in ("ok", "swapped"))
    create_manifest(
        destination,
        SOURCE_KEY,
        registry,
        {
            "district": district,
            "projects": len(projects),
            "located_in_area": located,
            "snapshot_date": snapshot.retrieved_at.date().isoformat(),
        },
    )
    say(f"Wrote {destination}: {len(projects)} projects, {located} located in the area")
    return destination


def load_snapshot(path: Path) -> ReraSnapshot | None:
    if not path.is_file():
        return None
    return ReraSnapshot.model_validate_json(path.read_text(encoding="utf-8"))
