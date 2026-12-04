from pathlib import Path

from monsoon_property_intelligence.config import get_source_registry
from monsoon_property_intelligence.ingest.manifest import create_manifest
from monsoon_property_intelligence.services.readiness import assess_data_readiness


def test_readiness_counts_only_verified_required_sources(tmp_path: Path):
    artifact = tmp_path / "esa_worldcover_2021_v200.tif"
    artifact.write_bytes(b"synthetic-worldcover")
    create_manifest(artifact, "esa_worldcover", get_source_registry())

    result = assess_data_readiness(tmp_path, get_source_registry())

    assert not result.ready
    assert result.required_ready == 1
    assert result.required_total == 6
    assert result.sources["esa_worldcover"].status == "verified"
    assert result.sources["bhuvan_lulc_aoi"].status == "not_acquired"


def test_readiness_rejects_tampered_source(tmp_path: Path):
    artifact = tmp_path / "esa_worldcover_2021_v200.tif"
    artifact.write_bytes(b"original")
    create_manifest(artifact, "esa_worldcover", get_source_registry())
    artifact.write_bytes(b"tampered")

    result = assess_data_readiness(tmp_path, get_source_registry())

    source = result.sources["esa_worldcover"]
    assert source.status == "invalid"
    assert "artifact checksum does not match manifest" in source.errors


def test_readiness_requires_all_artifacts_for_multi_artifact_source(tmp_path: Path):
    artifact = tmp_path / "copernicus_dem_glo30.tif"
    artifact.write_bytes(b"synthetic-dem")
    create_manifest(artifact, "copernicus_dem", get_source_registry())

    result = assess_data_readiness(tmp_path, get_source_registry())

    source = result.sources["copernicus_dem"]
    assert source.status == "invalid"
    assert source.errors == ["expected artifact is missing: copernicus_dem_slope.tif"]
