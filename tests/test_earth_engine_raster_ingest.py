from monsoon_property_intelligence.database.earth_engine_rasters import LAYER_IDENTITIES
from monsoon_property_intelligence.ingest.downloaders.earth_engine import build_export_specs


def test_earth_engine_ingestion_covers_every_export():
    export_names = {spec.artifact_name for spec in build_export_specs() if not spec.optional}

    assert set(LAYER_IDENTITIES) == export_names
    assert LAYER_IDENTITIES["esa_worldcover_2021_v200.tif"] == (
        "esa_worldcover",
        "worldcover_class",
    )


def test_dem_exports_use_current_asset():
    dem_specs = [spec for spec in build_export_specs() if spec.source_key == "copernicus_dem"]

    assert {spec.asset_id for spec in dem_specs} == {"COPERNICUS/DEM/GLO30_2024_1"}
