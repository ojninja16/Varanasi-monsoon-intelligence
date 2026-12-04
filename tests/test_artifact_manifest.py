from pathlib import Path

from monsoon_property_intelligence.config import get_source_registry
from monsoon_property_intelligence.ingest.manifest import (
    create_manifest,
    load_manifest,
    manifest_path,
    verify_artifact,
)


def test_manifest_round_trip_and_verification(tmp_path: Path):
    artifact = tmp_path / "worldcover.tif"
    artifact.write_bytes(b"synthetic-worldcover-fixture")

    created = create_manifest(
        artifact,
        "esa_worldcover",
        get_source_registry(),
        {"crs": "EPSG:4326", "scale_m": 10, "resampling": "nearest"},
    )
    loaded = load_manifest(manifest_path(artifact))
    result = verify_artifact(artifact, loaded, get_source_registry())

    assert loaded == created
    assert loaded.parameters["resampling"] == "nearest"
    assert result.valid
    assert result.errors == []


def test_verification_detects_modified_artifact(tmp_path: Path):
    artifact = tmp_path / "dem.tif"
    artifact.write_bytes(b"original-dem")
    manifest = create_manifest(artifact, "copernicus_dem", get_source_registry())

    artifact.write_bytes(b"modified-dem-data")
    result = verify_artifact(artifact, manifest, get_source_registry())

    assert not result.valid
    assert "artifact byte size does not match manifest" in result.errors
    assert "artifact checksum does not match manifest" in result.errors


def test_verification_detects_configured_release_change(tmp_path: Path):
    artifact = tmp_path / "flood.tif"
    artifact.write_bytes(b"synthetic-flood")
    manifest = create_manifest(artifact, "jrc_river_flood_hazard", get_source_registry())
    changed_registry = get_source_registry().model_copy(deep=True)
    changed_registry.sources["jrc_river_flood_hazard"] = changed_registry.sources[
        "jrc_river_flood_hazard"
    ].model_copy(update={"release": "future-release"})

    result = verify_artifact(artifact, manifest, changed_registry)

    assert not result.valid
    assert result.errors == ["source release mismatch: manifest=2.1.2, configured=future-release"]
