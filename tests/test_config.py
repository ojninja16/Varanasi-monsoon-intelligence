from monsoon_property_intelligence.config import get_city_config, get_source_registry


def test_varanasi_bbox_is_well_formed():
    bbox = get_city_config().pilot_bbox

    assert bbox.west < bbox.east
    assert bbox.south < bbox.north


def test_all_sources_have_attribution_and_release():
    for source in get_source_registry().sources.values():
        assert source.attribution
        assert source.release
