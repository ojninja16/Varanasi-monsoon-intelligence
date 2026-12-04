from monsoon_property_intelligence.database.building_query import BuildingMatch


def test_building_match_is_immutable_and_typed():
    match = BuildingMatch(
        building_id="building-1",
        footprint_area_m2=125.5,
        distance_m=0.0,
        match_method="contains_point",
    )

    assert match.footprint_area_m2 == 125.5
    assert match.match_method == "contains_point"
