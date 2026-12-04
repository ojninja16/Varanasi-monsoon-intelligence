"""Circle rates (stamp-duty minimum values) from the scanned IGRS UP valuation lists.

IGRS UP publishes one valuation list (मूल्यांकन सूची) per sub-registrar office as a scanned
PDF behind a captcha, so the PDFs are fetched by a person and placed in ``data/raw/igrs``
as ``RateList_<office code>_<DD-MM-YYYY>.pdf``.

Each page is read by Gemini into a fixed JSON shape and cached, so a re-run only reads
pages it has not seen. The page readings are then combined into one record per locality,
keyed by the list's own four-digit V-code, and checked: codes must be four digits, rates
must be plausible, and a locality given two different land rates is reported, not guessed.

Rates are copied as printed. Nothing here estimates a market price. Locations are not in
the list; ``locate_localities`` matches names to OSM places and, optionally, to a
name search limited to the district, and marks each with how it was found.
"""

from __future__ import annotations

import base64
import io
import json
import math
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from importlib import import_module
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from monsoon_property_intelligence.config import BoundingBox, SourceRegistry
from monsoon_property_intelligence.ingest.manifest import create_manifest

SOURCE_KEY = "igrs_circle_rates"
PDF_SOURCE_KEY = "igrs_rate_lists"
ARTIFACT_TEMPLATE = "circle_rates_{district}.json"
PROMPT_VERSION = "v1"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
FALLBACK_MODEL = "gemini-3.5-flash-lite"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "MonsoonPropertyIntelligence/0.1 (research prototype)"

# Sub-registrar offices as IGRS numbers them (district code 197 is Varanasi).
VARANASI_OFFICES = {
    "349": "Sadar I",
    "350": "Sadar II",
    "351": "Sadar III",
    "352": "Sadar IV",
    "353": "Pindra",
    "354": "Ramnagar",
    "355": "Gangapur",
}

PageKind = Literal[
    "instructions",
    "locality_classification",
    "nonagri_land_rate",
    "road_segment_rate",
    "agri_land_rate",
    "commercial_rate",
    "other",
]
AreaClass = Literal["urban", "developing", "rural"]
LocationMethod = Literal["osm_place", "geocoded"]

AMENDMENT_MAX_PAGES = 5
MIN_RATE = 100.0
MAX_RATE = 1_000_000.0
_PDF_NAME = re.compile(r"RateList_(\d+)_(\d{2})-(\d{2})-(\d{4})\.pdf$", re.I)
_V_CODE = re.compile(r"^\d{4}$")

PROMPT = """This is one scanned page of an Uttar Pradesh stamp-duty valuation list
(मूल्यांकन सूची, circle rates). Classify the page and transcribe every table row exactly.

page_kind:
- instructions: numbered rules or notes, no locality table
- locality_classification: columns serial, locality/village name, urban/developing/rural
  class, ward or pargana, and the software V-code (प्रारूप-1)
- nonagri_land_rate: non-agricultural land rate per square metre by V-code (प्रारूप-2)
- road_segment_rate: rates for plots along a named road stretch ("from X to Y")
- agri_land_rate: agricultural land rates, per hectare in lakh rupees, with minimum
  per square metre rates near roads (प्रारूप-4)
- commercial_rate: shop / office / godown / institutional land rates, construction rate
  and commercial building rates
- other: anything else

For each row: v_code is the four-digit software code; name_hi is the locality or village
name in Devanagari exactly as printed; name_en is its Latin transliteration;
ward_or_pargana as printed (for example "001 आदमपुर"); area_class as printed (नगरीय,
अर्द्धनगरीय, विकासशील or ग्रामीण); road_segment is the road stretch text if the row
belongs to one (repeat it on every row it covers); values are the numeric rate cells left
to right, excluding the serial number and the V-code, digit for digit, null for blank
cells. Do not invent rows. Skip rows cut off at the page edge."""

_ROW_SCHEMA = {
    "type": "object",
    "properties": {
        "serial": {"type": "string", "nullable": True},
        "v_code": {"type": "string", "nullable": True},
        "name_hi": {"type": "string"},
        "name_en": {"type": "string"},
        "ward_or_pargana": {"type": "string", "nullable": True},
        "area_class": {"type": "string", "nullable": True},
        "road_segment": {"type": "string", "nullable": True},
        "values": {"type": "array", "items": {"type": "number", "nullable": True}},
    },
    "required": ["name_hi", "name_en", "values"],
}
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "page_kind": {"type": "string", "enum": list(PageKind.__args__)},  # type: ignore[attr-defined]
        "printed_page_no": {"type": "string", "nullable": True},
        "table_title": {"type": "string", "nullable": True},
        "column_headers": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": _ROW_SCHEMA},
        "notes": {"type": "string", "nullable": True},
    },
    "required": ["page_kind", "column_headers", "rows"],
}


class PageRow(BaseModel):
    serial: str | None = None
    v_code: str | None = None
    name_hi: str
    name_en: str
    ward_or_pargana: str | None = None
    area_class: str | None = None
    road_segment: str | None = None
    values: list[float | None]


class PageReading(BaseModel):
    page_index: int
    page_kind: PageKind
    printed_page_no: str | None = None
    table_title: str | None = None
    column_headers: list[str] = []
    rows: list[PageRow] = []
    notes: str | None = None
    model: str
    prompt_version: str


class RoadRate(BaseModel):
    segment: str
    land_rate: float


class CommercialRates(BaseModel):
    """Rupees per square metre, as columns 4 to 11 of the commercial table."""

    shop_land: float | None
    office_land: float | None
    godown_land: float | None
    institutional_land: float | None
    construction: float | None
    shop_building: float | None
    office_building: float | None
    godown_building: float | None


class AgriRates(BaseModel):
    """Farmland: minimum per-m² rates beside a brick/interlocking track or a pucca road,
    and per-hectare rates in lakh rupees (roadside, along a track, general)."""

    min_rate_on_track_per_m2: float | None
    min_rate_on_pucca_road_per_m2: float | None
    roadside_lakh_per_ha: float | None
    track_lakh_per_ha: float | None
    general_lakh_per_ha: float | None


class CircleRateLocality(BaseModel):
    model_config = ConfigDict(extra="forbid")

    office_code: str
    office: str
    v_code: str
    name_hi: str
    name_en: str
    ward_or_pargana: str | None = None
    area_class: AreaClass | None = None
    land_rate: float | None = None
    # Villages cut by the municipal boundary are listed twice; the part outside the ward
    # ("वा0बा0", वार्ड बाहर) has its own, usually lower, rate.
    land_rate_outside_ward: float | None = None
    road_rates: list[RoadRate] = []
    commercial: CommercialRates | None = None
    agri: AgriRates | None = None
    pages: list[int] = []
    lon: float | None = None
    lat: float | None = None
    location_method: LocationMethod | None = None
    location_match: str | None = None
    # Name matches are only candidates: in Varanasi they often land on a same-named village
    # in another tehsil. Reports use a position only once it is confirmed (by hand or from a
    # boundary dataset) and this is set.
    location_verified: bool = False
    amended_by: list[str] = []


class Amendment(BaseModel):
    """A short amending order, summarised by hand in config/circle-rate-amendments.yaml."""

    pdf: str | None = None
    effective_from: date
    order: str
    summary: str
    localities_hi: list[str] = []


class RateListInfo(BaseModel):
    office_code: str
    office: str
    effective_from: date
    pdf: str
    pages: int
    page_kinds: dict[str, int]
    amendments: list[Amendment] = []


class CircleRateSnapshot(BaseModel):
    district: str
    district_notes: list[Amendment] = []
    built_at: datetime
    source: str
    method: str
    model: str
    lists: list[RateListInfo]
    localities: list[CircleRateLocality]
    issues: list[str]


# --------------------------------------------------------------------------- pure helpers


def parse_pdf_name(name: str) -> tuple[str, date]:
    """``RateList_349_01-08-2019.pdf`` -> ("349", 2019-08-01)."""
    match = _PDF_NAME.search(name)
    if match is None:
        raise ValueError(f"not an IGRS rate-list file name: {name}")
    office, day, month, year = match.groups()
    return office, date(int(year), int(month), int(day))


def area_class(printed: str | None) -> AreaClass | None:
    if not printed:
        return None
    text = printed.replace(" ", "")
    if "ग्रामीण" in text:
        return "rural"
    if "विकास" in text or "अर्द्ध" in text or "अर्ध" in text:
        return "developing"
    if "नगर" in text:
        return "urban"
    return None


def _rate(value: float | None) -> float | None:
    if value is None or not (MIN_RATE <= value <= MAX_RATE):
        return None
    return float(value)


def _lakh(value: float | None) -> float | None:
    if value is None or not (0 < value < 10_000):
        return None
    return float(value)


def _pad(values: list[float | None], size: int) -> list[float | None]:
    """Exactly ``size`` cells: the last ``size`` if there are more, padded with None if fewer."""
    if len(values) >= size:
        return values[-size:]
    return values + [None] * (size - len(values))


def effective_kind(reading: PageReading) -> PageKind:
    """The page kind, corrected from the column headers where they are unambiguous.

    Per-hectare columns only appear in farmland tables and shop columns only in commercial
    tables, so those headers override the model; otherwise headers are used only when the
    model said "other".
    """
    if not reading.rows:
        return reading.page_kind
    headers = " ".join(reading.column_headers)
    if "हेक्टेयर" in headers:
        return "agri_land_rate"
    if "दुकान" in headers:
        return "commercial_rate"
    if reading.page_kind == "nonagri_land_rate" and "न्यूनतम" in headers:
        # Form-4 "minimum rate beside a track / on a pucca road" tables; urban versions
        # omit the per-hectare columns. The basic land-rate tables never say "minimum".
        return "agri_land_rate"
    if reading.page_kind != "other":
        return reading.page_kind
    if "सेगमेन्ट" in headers or "कहाँ तक" in headers or "कहां तक" in headers:
        return "road_segment_rate"
    if "अकृषिक भूमि की दर" in headers:
        return "nonagri_land_rate"
    if "सीमा निर्धारण" in headers:
        return "locality_classification"
    return "other"


_OUTSIDE_WARD = re.compile(r"वा[0०o]\s*\.?\s*बा[0०o]|वार्ड\s*(से\s*)?बाहर")


def outside_ward(name_hi: str) -> bool:
    """True for the "outside the municipal ward" part of a village split by the boundary."""
    return bool(_OUTSIDE_WARD.search(name_hi))


def _hindi_key(name: str) -> str:
    """Devanagari name without spaces, punctuation, nukta or bracketed notes."""
    text = re.sub(r"\(.*?\)", "", unicodedata.normalize("NFC", name))
    text = text.replace("़", "")  # nukta
    return re.sub(r"[^ऀ-ॿ]|[।॥]", "", text)  # keep Devanagari, drop dandas


def build_localities(
    readings: Iterable[PageReading], office_code: str, office: str
) -> tuple[list[CircleRateLocality], list[str]]:
    """Combine page readings for one office into one record per V-code."""
    records: dict[str, CircleRateLocality] = {}
    land_seen: dict[str, set[float]] = {}
    named_roads: list[tuple[int, str, str, float]] = []
    issues: list[str] = []

    def record(row: PageRow, page: int) -> CircleRateLocality | None:
        code = (row.v_code or "").strip()
        if not _V_CODE.match(code):
            if code or row.name_hi.strip():
                issues.append(
                    f"page {page + 1}: row '{row.name_hi}' has no valid V-code ({code!r})"
                )
            return None
        item = records.get(code)
        if item is None:
            item = CircleRateLocality(
                office_code=office_code,
                office=office,
                v_code=code,
                name_hi=row.name_hi.strip(),
                name_en=row.name_en.strip(),
            )
            records[code] = item
        if page not in item.pages:
            item.pages.append(page)
        item.ward_or_pargana = item.ward_or_pargana or (row.ward_or_pargana or None)
        item.area_class = item.area_class or area_class(row.area_class)
        return item

    for reading in sorted(readings, key=lambda r: r.page_index):
        page = reading.page_index
        kind = effective_kind(reading)
        segment: str | None = None
        keyed = any(_V_CODE.match((row.v_code or "").strip()) for row in reading.rows)
        if reading.rows and not keyed:
            if kind == "road_segment_rate":
                # Some lists name the localities on a road stretch instead of giving V-codes.
                for row in reading.rows:
                    segment = row.road_segment or segment
                    value = _rate(row.values[-1] if row.values else None)
                    if segment and value is not None:
                        named_roads.append((page, segment.strip(), row.name_hi, value))
            elif kind != "commercial_rate":
                issues.append(f"page {page + 1}: table without V-codes ({kind}); not used")
            continue
        for row in reading.rows:
            segment = row.road_segment or segment
            if kind == "locality_classification":
                item = record(row, page)
                if item is not None:
                    # Classification pages carry the cleanest names; prefer them.
                    item.name_hi, item.name_en = row.name_hi.strip(), row.name_en.strip()
            elif kind == "nonagri_land_rate":
                item = record(row, page)
                value = _rate(row.values[-1] if row.values else None)
                if item is None:
                    continue
                if value is None:
                    issues.append(f"page {page + 1}: {item.v_code} has no readable land rate")
                    continue
                if outside_ward(row.name_hi):
                    item.land_rate_outside_ward = value
                    continue
                land_seen.setdefault(item.v_code, set()).add(value)
                item.land_rate = value
            elif kind == "road_segment_rate":
                item = record(row, page)
                value = _rate(row.values[-1] if row.values else None)
                if item is None or value is None or not segment:
                    continue
                if all(r.segment != segment for r in item.road_rates):
                    item.road_rates.append(RoadRate(segment=segment.strip(), land_rate=value))
            elif kind == "commercial_rate":
                if segment:
                    # Commercial rates by road stretch carry no V-code; not used yet.
                    continue
                item = record(row, page)
                if item is None or outside_ward(row.name_hi):
                    continue
                values = [_rate(v) for v in _pad(row.values, 8)]
                if any(v is not None for v in values):
                    item.commercial = CommercialRates(
                        shop_land=values[0],
                        office_land=values[1],
                        godown_land=values[2],
                        institutional_land=values[3],
                        construction=values[4],
                        shop_building=values[5],
                        office_building=values[6],
                        godown_building=values[7],
                    )
            elif kind == "agri_land_rate":
                item = record(row, page)
                if item is None or outside_ward(row.name_hi):
                    continue
                v = _pad(row.values, 5)
                item.agri = AgriRates(
                    min_rate_on_track_per_m2=_rate(v[0]),
                    min_rate_on_pucca_road_per_m2=_rate(v[1]),
                    roadside_lakh_per_ha=_lakh(v[2]),
                    track_lakh_per_ha=_lakh(v[3]),
                    general_lakh_per_ha=_lakh(v[4]),
                )

    by_name: dict[str, list[CircleRateLocality]] = {}
    for item in records.values():
        by_name.setdefault(_hindi_key(item.name_hi), []).append(item)
    unmatched = 0
    for page, segment, names, value in named_roads:
        for name in re.split(r"[,،/\n]| व | एवं ", names):
            if not _hindi_key(name):
                continue
            matches = by_name.get(_hindi_key(name), [])
            if len(matches) != 1:
                unmatched += 1
                continue
            item = matches[0]
            if all(r.segment != segment for r in item.road_rates):
                item.road_rates.append(RoadRate(segment=segment, land_rate=value))
                if page not in item.pages:
                    item.pages.append(page)
    if unmatched:
        issues.append(
            f"{unmatched} locality names on road-stretch pages matched no single listed "
            "locality; those road rates are not attached"
        )

    for code, rates in sorted(land_seen.items()):
        if len(rates) > 1:
            issues.append(
                f"{code} ({records[code].name_hi}) is listed with different land rates "
                f"{sorted(rates)}; the record keeps none of them"
            )
            records[code].land_rate = None
    return sorted(records.values(), key=lambda r: r.v_code), issues


_TRANSLIT = [
    ("aa", "a"),
    ("ee", "i"),
    ("oo", "u"),
    ("w", "v"),
    ("ph", "f"),
    ("sh", "s"),
    ("kh", "k"),
    ("gh", "g"),
    ("chh", "c"),
    ("ch", "c"),
    ("th", "t"),
    ("dh", "d"),
    ("bh", "b"),
    ("z", "j"),
    ("q", "k"),
    ("y", "i"),
    ("ou", "au"),
]


def name_key(name: str) -> str:
    """Loose key for matching transliterated place names ("Chhitampur" ~ "Chitampur")."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\(.*?\)", " ", text)
    text = re.sub(r"\b(colony|mohalla|mohal|gram|village|nagar colony)\b", " ", text)
    text = re.sub(r"[^a-z]", "", text)
    for old, new in _TRANSLIT:
        text = text.replace(old, new)
    text = re.sub(r"(.)\1+", r"\1", text)
    return text.rstrip("a") or text


def is_catch_all(item: CircleRateLocality) -> bool:
    """Rows such as "अन्य सभी मोहल्ले" (all other mohallas) are a ward default, not a place."""
    return "अन्य" in item.name_hi or "other" in item.name_en.lower()


def match_osm_places(localities: list[CircleRateLocality], places: list[dict[str, Any]]) -> int:
    """Place localities whose name key matches exactly one OSM place name. Returns count."""
    by_key: dict[str, list[dict[str, Any]]] = {}
    for place in places:
        if place.get("name"):
            by_key.setdefault(name_key(place["name"]), []).append(place)
    placed = 0
    for item in localities:
        if item.location_method == "osm_place":
            placed += 1
            continue
        if is_catch_all(item):
            continue
        candidates = by_key.get(name_key(item.name_en), [])
        names = {c["name"].strip().lower() for c in candidates}
        if candidates and len(names) == 1:
            # Several nodes with one name are usually one place mapped twice; take the first.
            item.lon, item.lat = candidates[0]["lon"], candidates[0]["lat"]
            item.location_method, item.location_match = "osm_place", candidates[0]["name"]
            placed += 1
    return placed


def search_localities(
    localities: list[CircleRateLocality], query: str, limit: int = 10
) -> list[CircleRateLocality]:
    """Find listed localities by Hindi name, Latin spelling or V-code, best match first."""
    text = query.strip()
    if len(text) < 2:
        return []
    key = name_key(text)
    ranked: list[tuple[int, str, CircleRateLocality]] = []
    for item in localities:
        own = name_key(item.name_en)
        if text == item.v_code or text == item.name_hi or (key and key == own):
            rank = 0
        elif item.name_hi.startswith(text) or (key and own.startswith(key)):
            rank = 1
        elif text in item.name_hi or (len(key) >= 3 and key in own):
            rank = 2
        else:
            continue
        ranked.append((rank, item.name_en, item))
    ranked.sort(key=lambda entry: (entry[0], entry[1]))
    return [item for _, _, item in ranked[:limit]]


def inside(lon: float, lat: float, area: BoundingBox) -> bool:
    return area.west <= lon <= area.east and area.south <= lat <= area.north


def pick_geocode(results: list[dict[str, Any]], area: BoundingBox) -> dict[str, Any] | None:
    """First Nominatim result that is a named settlement inside the district envelope."""
    wanted = {
        "village",
        "hamlet",
        "suburb",
        "neighbourhood",
        "quarter",
        "locality",
        "isolated_dwelling",
        "town",
        "residential",
        "administrative",
    }
    for result in results:
        lon, lat = float(result["lon"]), float(result["lat"])
        kind = result.get("addresstype") or result.get("type")
        if inside(lon, lat, area) and kind in wanted:
            return result
    return None


WARD_SPREAD_KM = {"urban": 3.0, "developing": 8.0, "rural": 12.0}


def drop_ward_outliers(localities: list[CircleRateLocality]) -> list[str]:
    """Remove positions far from the other placed localities of the same ward or pargana.

    A name match can land on a same-named place elsewhere in the district. Localities in
    one ward or pargana lie together, so a point far from its group's median is dropped.
    Groups with fewer than three placed members are left as they are.
    """
    groups: dict[str, list[CircleRateLocality]] = {}
    for item in localities:
        if item.lon is not None and item.lat is not None and item.ward_or_pargana:
            groups.setdefault(item.ward_or_pargana, []).append(item)
    dropped: list[str] = []
    for ward, members in groups.items():
        if len(members) < 3:
            continue
        lons = sorted(m.lon for m in members if m.lon is not None)
        lats = sorted(m.lat for m in members if m.lat is not None)
        lon0, lat0 = lons[len(lons) // 2], lats[len(lats) // 2]
        for item in members:
            assert item.lon is not None and item.lat is not None
            dx = (item.lon - lon0) * 111.32 * math.cos(math.radians(lat0))
            dy = (item.lat - lat0) * 110.57
            limit = WARD_SPREAD_KM.get(item.area_class or "rural", 12.0)
            if math.hypot(dx, dy) > limit:
                dropped.append(
                    f"{item.v_code} {item.name_en}: placed {math.hypot(dx, dy):.1f} km from the "
                    f"rest of {ward}; position removed"
                )
                item.lon = item.lat = None
                item.location_method = item.location_match = None
    return dropped


def choose_lists(
    files: list[tuple[Path, str, date, int]],
) -> tuple[dict[str, tuple[date, Path]], dict[str, list[Path]]]:
    """Per office: the latest full list, and the short amending orders dated after it.

    ``files`` holds (path, office code, effective date, page count).
    """
    full: dict[str, tuple[date, Path]] = {}
    for path, office, effective, pages in files:
        if pages > AMENDMENT_MAX_PAGES and (office not in full or effective > full[office][0]):
            full[office] = (effective, path)
    short: dict[str, list[Path]] = {}
    for path, office, effective, pages in sorted(files, key=lambda f: f[2]):
        if pages <= AMENDMENT_MAX_PAGES and office in full and effective > full[office][0]:
            short.setdefault(office, []).append(path)
    return full, short


def mark_amended(localities: list[CircleRateLocality], amendments: list[Amendment]) -> None:
    """Record which amending orders name each locality (exact Hindi name match)."""
    for amendment in amendments:
        keys = {_hindi_key(name) for name in amendment.localities_hi}
        for item in localities:
            if _hindi_key(item.name_hi) in keys and amendment.pdf not in item.amended_by:
                item.amended_by.append(amendment.pdf or amendment.order)


def page_count(pdf_path: Path) -> int:
    pypdf = _require("pypdf")
    return len(pypdf.PdfReader(str(pdf_path)).pages)


def load_snapshot(path: Path) -> CircleRateSnapshot | None:
    if not path.is_file():
        return None
    return CircleRateSnapshot.model_validate_json(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- I/O


def _require(module: str, extra: str = "data") -> Any:
    try:
        return import_module(module)
    except ImportError as error:  # pragma: no cover - depends on installed extras
        raise ImportError(f"{module} is needed; run `uv sync --extra {extra}`") from error


def page_images(pdf_path: Path) -> list[bytes]:
    """PNG bytes for each page's scanned image."""
    pypdf = _require("pypdf")
    reader = pypdf.PdfReader(str(pdf_path))
    images: list[bytes] = []
    for page in reader.pages:
        scans = list(page.images)
        if not scans:
            images.append(b"")
            continue
        buffer = io.BytesIO()
        scans[0].image.convert("L").save(buffer, "PNG")
        images.append(buffer.getvalue())
    return images


def read_page(
    image: bytes, api_key: str, models: list[str], retries: int = 4
) -> tuple[dict[str, Any], str]:
    """Ask Gemini for one page; returns (parsed JSON, model used)."""
    httpx = _require("httpx")
    body = {
        "contents": [
            {
                "parts": [
                    {"text": PROMPT},
                    {
                        "inline_data": {
                            "mime_type": "image/png",
                            "data": base64.b64encode(image).decode(),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
            "temperature": 0,
        },
    }
    last_error = "no model tried"
    for model in models:
        for attempt in range(retries):
            response = httpx.post(
                GEMINI_URL.format(model=model),
                headers={"x-goog-api-key": api_key},
                json=body,
                timeout=240,
            )
            if response.status_code == 200:
                payload = response.json()
                text = payload["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(text), model
            last_error = f"{model}: HTTP {response.status_code}"
            if response.status_code not in (429, 500, 503):
                break
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"Gemini could not read the page ({last_error})")


def extract_rate_list(
    pdf_path: Path,
    cache_dir: Path,
    api_key: str,
    models: list[str],
    progress: Callable[[str], None] = lambda _: None,
) -> list[PageReading]:
    """Read every page of one PDF, reusing cached readings from the same prompt version."""
    cache = cache_dir / pdf_path.stem
    cache.mkdir(parents=True, exist_ok=True)
    readings: list[PageReading] = []
    images = page_images(pdf_path)
    for index, image in enumerate(images):
        cached = cache / f"page_{index + 1:03d}.json"
        if cached.is_file():
            reading = PageReading.model_validate_json(cached.read_text(encoding="utf-8"))
            if reading.prompt_version == PROMPT_VERSION:
                readings.append(reading)
                continue
        if not image:
            reading = PageReading(
                page_index=index, page_kind="other", model="none", prompt_version=PROMPT_VERSION
            )
        else:
            data, model = read_page(image, api_key, models)
            reading = PageReading.model_validate(
                {**data, "page_index": index, "model": model, "prompt_version": PROMPT_VERSION}
            )
        cached.write_text(reading.model_dump_json(indent=1), encoding="utf-8")
        readings.append(reading)
        progress(f"  page {index + 1}/{len(images)}: {reading.page_kind}, {len(reading.rows)} rows")
    return readings


def locate_localities(
    localities: list[CircleRateLocality],
    places: list[dict[str, Any]],
    area: BoundingBox,
    district: str,
    geocode_cache: Path | None,
    geocode: bool,
    delay_s: float = 1.1,
    progress: Callable[[str], None] = lambda _: None,
) -> tuple[dict[str, int], list[str]]:
    """Match localities to OSM places, then optionally to a district-limited name search."""
    placed = match_osm_places(localities, places)
    counts = {"osm_place": placed, "geocoded": 0}
    cache: dict[str, list[dict[str, Any]]] = {}
    if geocode_cache is not None and geocode_cache.is_file():
        cache = json.loads(geocode_cache.read_text(encoding="utf-8"))
    client = (
        _require("httpx").Client(headers={"User-Agent": USER_AGENT}, timeout=30)
        if geocode
        else None
    )
    try:
        for item in localities:
            if item.location_method == "osm_place":
                continue
            item.lon = item.lat = None
            item.location_method = item.location_match = None
            if is_catch_all(item):
                continue
            for query in (f"{item.name_en}, {district}", f"{item.name_hi}, {district}"):
                if query not in cache:
                    if client is None:
                        continue
                    params = {
                        "q": query,
                        "format": "jsonv2",
                        "limit": 5,
                        "countrycodes": "in",
                        "viewbox": f"{area.west},{area.north},{area.east},{area.south}",
                        "bounded": 1,
                    }
                    response = client.get(NOMINATIM_URL, params=params)
                    response.raise_for_status()
                    cache[query] = [
                        {k: r.get(k) for k in ("lon", "lat", "type", "addresstype", "display_name")}
                        for r in response.json()
                    ]
                    time.sleep(delay_s)
                hit = pick_geocode(cache[query], area)
                if hit is not None:
                    item.lon, item.lat = float(hit["lon"]), float(hit["lat"])
                    item.location_method = "geocoded"
                    item.location_match = str(hit.get("display_name") or "")[:160]
                    counts["geocoded"] += 1
                    break
    finally:
        if client is not None:
            client.close()
        if geocode_cache is not None:
            geocode_cache.parent.mkdir(parents=True, exist_ok=True)
            geocode_cache.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    dropped = drop_ward_outliers(localities)
    counts["dropped_outliers"] = len(dropped)
    progress(
        f"Located {counts['osm_place']} by OSM place name, {counts['geocoded']} by search; "
        f"{len(dropped)} removed as far from their ward"
    )
    return counts, dropped


def build_circle_rates(
    raw_dir: Path,
    processed_dir: Path,
    registry: SourceRegistry,
    district: str,
    area: BoundingBox,
    api_key: str,
    models: list[str],
    places: list[dict[str, Any]],
    geocode: bool = False,
    progress: Callable[[str], None] = lambda _: None,
    amendment_notes: dict[str, dict[str, Any]] | None = None,
    district_notes: list[dict[str, Any]] | None = None,
) -> Path:
    """Read every rate-list PDF in ``raw_dir`` and write the district snapshot beside them.

    Per office, the latest full list is read; shorter later files are amending orders and
    are attached from their hand-written summaries in ``amendment_notes``.
    """
    pdfs = sorted(raw_dir.glob("RateList_*.pdf"))
    if not pdfs:
        raise RuntimeError(f"no RateList_*.pdf files in {raw_dir}")
    latest, short = choose_lists(
        [(pdf, *parse_pdf_name(pdf.name), page_count(pdf)) for pdf in pdfs]
    )
    notes = amendment_notes or {}

    lists: list[RateListInfo] = []
    localities: list[CircleRateLocality] = []
    issues: list[str] = []
    used_models: set[str] = set()
    for office, (effective, pdf) in sorted(latest.items()):
        name = VARANASI_OFFICES.get(office, office)
        progress(f"Reading {pdf.name} ({name})")
        readings = extract_rate_list(pdf, processed_dir / "igrs", api_key, models, progress)
        used_models.update(r.model for r in readings if r.model != "none")
        found, problems = build_localities(readings, office, name)
        amendments: list[Amendment] = []
        for later in short.get(office, []):
            if later.name in notes:
                amendments.append(
                    Amendment.model_validate({**notes[later.name], "pdf": later.name})
                )
            else:
                problems.append(
                    f"{later.name} looks like an amending order and has no summary in "
                    "config/circle-rate-amendments.yaml; check it by hand"
                )
        mark_amended(found, amendments)
        localities.extend(found)
        issues.extend(f"{name}: {p}" for p in problems)
        lists.append(
            RateListInfo(
                office_code=office,
                office=name,
                effective_from=effective,
                pdf=pdf.name,
                pages=len(readings),
                page_kinds=dict(Counter(r.page_kind for r in readings)),
                amendments=amendments,
            )
        )

    _, dropped = locate_localities(
        localities,
        places,
        area,
        district,
        processed_dir / "igrs" / "geocode_cache.json",
        geocode,
        progress=progress,
    )
    snapshot = CircleRateSnapshot(
        district=district,
        district_notes=[Amendment.model_validate(note) for note in district_notes or []],
        built_at=datetime.now(UTC),
        source="IGRS UP valuation lists (मूल्यांकन सूची), igrsup.gov.in",
        method=(
            "Scanned PDFs read page by page with Gemini into a fixed schema, combined by "
            "V-code and range-checked; locations matched by name, not surveyed."
        ),
        model=", ".join(sorted(used_models)) or "cached",
        lists=lists,
        localities=localities,
        issues=[*issues, *dropped],
    )
    destination = raw_dir / ARTIFACT_TEMPLATE.format(district=district.lower())
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(snapshot.model_dump_json(indent=1), encoding="utf-8")
    temporary.replace(destination)
    create_manifest(
        destination,
        SOURCE_KEY,
        registry,
        {"lists": [item.pdf for item in lists], "geocode": geocode, "models": sorted(used_models)},
    )
    return destination
