from pathlib import Path

from monsoon_property_intelligence.config import get_city_config
from monsoon_property_intelligence.ingest.processors.osm_hydrology import build_hydrology_sql


def test_hydrology_sql_preserves_way_order_and_filters_tags():
    sql = build_hydrology_sql(Path("input.osm.pbf"), Path("output.parquet"), get_city_config())

    assert "generate_subscripts(refs, 1)" in sql
    assert "ORDER BY node_order" in sql
    assert "'river', 'stream', 'canal', 'drain', 'ditch'" in sql
    assert "ST_Intersects" in sql
    assert "FORMAT PARQUET" in sql
