from monsoon_property_intelligence.config import get_source_registry
from monsoon_property_intelligence.ingest.downloaders.osm import ARTIFACT_NAME


def test_osm_source_is_pinned_to_dated_snapshot():
    source = get_source_registry().sources["osm_transportation_hydrology"]

    assert source.release == "2026-09-23"
    assert source.uri.endswith("central-zone-260923.osm.pbf")
    assert "latest" not in source.uri
    assert source.expected_artifacts == [ARTIFACT_NAME]
