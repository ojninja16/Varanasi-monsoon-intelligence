from datetime import date
from pathlib import Path

import pytest

from monsoon_property_intelligence.config import BoundingBox
from monsoon_property_intelligence.ingest.processors.igrs_rates import (
    CircleRateLocality,
    PageReading,
    PageRow,
    area_class,
    build_localities,
    match_osm_places,
    name_key,
    parse_pdf_name,
    pick_geocode,
)

DISTRICT = BoundingBox(west=82.65, south=25.08, east=83.30, north=25.60)


def _row(code: str | None, name: str, values: list[float | None], **extra: str) -> PageRow:
    return PageRow(v_code=code, name_hi=name, name_en=extra.pop("en", name), values=values, **extra)


def _page(index: int, kind: str, rows: list[PageRow]) -> PageReading:
    return PageReading(
        page_index=index, page_kind=kind, rows=rows, model="test", prompt_version="v1"
    )


def test_parse_pdf_name_reads_office_and_effective_date():
    assert parse_pdf_name("RateList_349_01-08-2019.pdf") == ("349", date(2019, 8, 1))
    with pytest.raises(ValueError):
        parse_pdf_name("rates.pdf")


def test_area_class_maps_printed_hindi_classes():
    assert area_class("नगरीय") == "urban"
    assert area_class("विकासशील") == "developing"
    assert area_class("अर्द्धनगरीय") == "developing"
    assert area_class("ग्रामीण") == "rural"
    assert area_class(None) is None


def test_build_localities_combines_pages_by_v_code():
    readings = [
        _page(
            9,
            "locality_classification",
            [
                _row(
                    "0001",
                    "आदमपुर",
                    [],
                    en="Adampur",
                    area_class="नगरीय",
                    ward_or_pargana="001 आदमपुर",
                ),
                _row("1195", "चोलापुर", [], en="Cholapur", area_class="ग्रामीण"),
            ],
        ),
        _page(30, "nonagri_land_rate", [_row("0001", "आदमपुर", [18000])]),
        _page(39, "nonagri_land_rate", [_row("1195", "चोलापुर", [8200]), _row("12", "x", [5])]),
        _page(
            51,
            "road_segment_rate",
            [
                _row("1195", "चोलापुर", [23000], road_segment="Varanasi to Azamgarh road"),
                # Continuation row: the segment cell is blank and carries over.
                _row("0001", "आदमपुर", [23000]),
            ],
        ),
        _page(
            88,
            "commercial_rate",
            [_row("1195", "चोलापुर", [15000, 13000, 11000, 9000, 20000, 30000, 28000, 26000])],
        ),
        _page(
            58,
            "commercial_rate",
            [_row(None, "पाण्डेयपुर", [60000] * 8, road_segment="Chauka Ghat to Pandeypur")],
        ),
        _page(70, "agri_land_rate", [_row("1195", "चोलापुर", [6590, 6500, 280, 220, 170])]),
    ]
    records, issues = build_localities(readings, "349", "Sadar I")
    by_code = {r.v_code: r for r in records}

    adampur = by_code["0001"]
    assert (adampur.name_en, adampur.area_class, adampur.land_rate) == ("Adampur", "urban", 18000)
    assert adampur.ward_or_pargana == "001 आदमपुर"
    assert [r.segment for r in adampur.road_rates] == ["Varanasi to Azamgarh road"]

    cholapur = by_code["1195"]
    assert cholapur.area_class == "rural"
    assert cholapur.land_rate == 8200
    assert cholapur.commercial is not None and cholapur.commercial.shop_land == 15000
    assert cholapur.commercial.godown_building == 26000
    assert cholapur.agri is not None and cholapur.agri.general_lakh_per_ha == 170
    assert cholapur.agri.min_rate_on_pucca_road_per_m2 == 6500
    assert cholapur.pages == [9, 39, 51, 70, 88]
    assert any("no valid V-code" in issue for issue in issues)


def test_conflicting_land_rates_are_reported_not_guessed():
    readings = [
        _page(30, "nonagri_land_rate", [_row("0005", "कोयला बाजार", [18000])]),
        _page(31, "nonagri_land_rate", [_row("0005", "कोयला बाजार", [81000])]),
        _page(32, "nonagri_land_rate", [_row("0006", "कोनिया", [12])]),
    ]
    records, issues = build_localities(readings, "349", "Sadar I")
    by_code = {r.v_code: r for r in records}
    assert by_code["0005"].land_rate is None
    assert any("different land rates" in issue for issue in issues)
    # 12 rupees per m² is outside the plausible range and is not kept.
    assert by_code["0006"].land_rate is None
    assert any("no readable land rate" in issue for issue in issues)


def test_name_key_tolerates_transliteration_variants():
    assert name_key("Chhitampur") == name_key("Chitampur")
    assert name_key("Shivpurwa") == name_key("Shivpurva")
    assert name_key("Lahartara") == name_key("Lahartaara")
    assert name_key("Sigra Colony") == name_key("Sigra")
    assert name_key("Adampur") != name_key("Alampur")


def _locality(code: str, name: str, rate: float | None = None) -> CircleRateLocality:
    return CircleRateLocality(
        office_code="349",
        office="Sadar I",
        v_code=code,
        name_hi=name,
        name_en=name,
        land_rate=rate,
    )


def test_match_osm_places_needs_a_single_unambiguous_name():
    items = [_locality("0001", "Lahartara"), _locality("0002", "Chandpur"), _locality("0003", "X")]
    places = [
        {"name": "Lahartara", "lon": 82.97, "lat": 25.30},
        {"name": "Chandpur", "lon": 82.90, "lat": 25.30},
        {"name": "Chandpur", "lon": 82.91, "lat": 25.31},
        {"name": "Chaandpur", "lon": 83.00, "lat": 25.40},
    ]
    assert match_osm_places(items, places) == 1
    assert items[0].location_method == "osm_place" and items[0].lon == 82.97
    # "Chandpur" and "Chaandpur" share a key but are spelled differently: left unplaced.
    assert items[1].location_method is None


def test_pick_geocode_rejects_results_outside_the_district():
    results = [
        {"lon": "80.0", "lat": "26.0", "addresstype": "village"},
        {"lon": "82.95", "lat": "25.30", "addresstype": "road"},
        {"lon": "82.96", "lat": "25.31", "addresstype": "village"},
    ]
    assert pick_geocode(results, DISTRICT) == results[2]
    assert pick_geocode(results[:2], DISTRICT) is None


def test_drop_ward_outliers_removes_a_same_named_place_far_away():
    from monsoon_property_intelligence.ingest.processors.igrs_rates import drop_ward_outliers

    items = []
    for code, lon in (("0001", 83.000), ("0002", 83.005), ("0003", 83.010), ("0004", 83.200)):
        item = _locality(code, f"L{code}", 18000)
        item.lon, item.lat, item.area_class = lon, 25.30, "urban"
        item.ward_or_pargana, item.location_method = "001 आदमपुर", "geocoded"
        items.append(item)
    dropped = drop_ward_outliers(items)
    assert len(dropped) == 1 and dropped[0].startswith("0004")
    assert items[3].lon is None and items[3].location_method is None
    assert items[0].lon == 83.0


def test_effective_kind_reads_headers_when_the_model_says_other():
    from monsoon_property_intelligence.ingest.processors.igrs_rates import effective_kind

    reading = _page(64, "other", [_row("0035", "चन्दूपुरा", [21000, 24000])])
    reading.column_headers = ["वी-कोड", "कृषिक भूमि की दरें (प्रति हेक्टेयर लाख रु० में)"]
    assert effective_kind(reading) == "agri_land_rate"
    reading.column_headers = ["something else"]
    assert effective_kind(reading) == "other"


def test_catch_all_rows_are_never_placed():
    items = [_locality("0046", "अन्य सभी मोहल्ले")]
    items[0].name_en = "All other mohallas"
    places = [{"name": "All other mohallas", "lon": 83.0, "lat": 25.3}]
    assert match_osm_places(items, places) == 0
    assert items[0].lon is None


def test_search_localities_by_hindi_latin_or_code():
    from monsoon_property_intelligence.ingest.processors.igrs_rates import search_localities

    items = [_locality("0001", "आदमपुर", 18000), _locality("1195", "चोलापुर", 8200)]
    items[0].name_en, items[1].name_en = "Adampur", "Cholapur"
    assert [i.v_code for i in search_localities(items, "Aadampur")] == ["0001"]
    assert [i.v_code for i in search_localities(items, "चोला")] == ["1195"]
    assert [i.v_code for i in search_localities(items, "1195")] == ["1195"]
    assert [i.v_code for i in search_localities(items, "pur")] == ["0001", "1195"]
    assert search_localities(items, "x") == []


def test_per_hectare_headers_override_a_land_rate_label():
    from monsoon_property_intelligence.ingest.processors.igrs_rates import effective_kind

    reading = _page(48, "nonagri_land_rate", [_row("0123", "अवधगर्बी", [22000, 28000])])
    reading.column_headers = ["वी-कोड", "राजस्व ग्रामों में कृषक भूमि की दरें प्रति हेक्टेयर"]
    assert effective_kind(reading) == "agri_land_rate"


def test_road_stretches_that_name_localities_are_matched_by_name():
    readings = [
        _page(
            30,
            "nonagri_land_rate",
            [_row("0110", "तुलसीपुर", [15000]), _row("0111", "विरदोपुर", [15000])],
        ),
        _page(
            36,
            "road_segment_rate",
            [
                _row(
                    None,
                    "तुलसीपुर, विरदोपुर व अज्ञातपुर",
                    [55000],
                    road_segment="रथयात्रा चौराहा से महमूरगंज",
                )
            ],
        ),
    ]
    records, issues = build_localities(readings, "350", "Sadar II")
    by_code = {r.v_code: r for r in records}
    assert [r.land_rate for r in by_code["0110"].road_rates] == [55000]
    assert by_code["0111"].road_rates[0].segment == "रथयात्रा चौराहा से महमूरगंज"
    assert by_code["0110"].land_rate == 15000
    assert any("matched no single listed locality" in issue for issue in issues)


def test_short_later_files_are_amendments_not_replacement_lists():
    from monsoon_property_intelligence.ingest.processors.igrs_rates import choose_lists

    files = [
        (Path("RateList_352_01-08-2019.pdf"), "352", date(2019, 8, 1), 70),
        (Path("RateList_352_01-08-2021.pdf"), "352", date(2021, 8, 1), 2),
        (Path("RateList_352_01-08-2018.pdf"), "352", date(2018, 8, 1), 2),
        (Path("RateList_349_01-08-2019.pdf"), "349", date(2019, 8, 1), 96),
    ]
    full, short = choose_lists(files)
    assert full["352"][1].name == "RateList_352_01-08-2019.pdf"
    assert [p.name for p in short["352"]] == ["RateList_352_01-08-2021.pdf"]
    assert "349" not in short


def test_mark_amended_flags_localities_named_in_an_order():
    from monsoon_property_intelligence.ingest.processors.igrs_rates import Amendment, mark_amended

    items = [_locality("0201", "गणेशपुर", 9000), _locality("0202", "लहरतारा", 15000)]
    order = Amendment(
        pdf="RateList_352_01-08-2021.pdf",
        effective_from=date(2021, 8, 1),
        order="test",
        summary="test",
        localities_hi=["गणेशपुर"],
    )
    mark_amended(items, [order])
    assert items[0].amended_by == ["RateList_352_01-08-2021.pdf"]
    assert items[1].amended_by == []


def test_outside_ward_rows_are_kept_apart_not_treated_as_a_conflict():
    from monsoon_property_intelligence.ingest.processors.igrs_rates import outside_ward

    assert outside_ward("गणेशपुर (वा0बा0)") and outside_ward("गणेशपुर वार्ड बाहर")
    assert not outside_ward("गणेशपुर")
    readings = [
        _page(14, "nonagri_land_rate", [_row("1028", "गणेशपुर", [16000])]),
        _page(16, "nonagri_land_rate", [_row("1028", "गणेशपुर (वा0बा0)", [13500])]),
    ]
    records, issues = build_localities(readings, "352", "Sadar IV")
    assert (records[0].land_rate, records[0].land_rate_outside_ward) == (16000, 13500)
    assert records[0].name_hi == "गणेशपुर"
    assert not any("different land rates" in issue for issue in issues)
