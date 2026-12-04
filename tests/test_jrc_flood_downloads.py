from pathlib import Path

from monsoon_property_intelligence.config import get_source_registry
from monsoon_property_intelligence.ingest.downloaders.jrc_flood import (
    RETURN_PERIODS,
    VARANASI_TILE_ID,
    build_download_specs,
    download_all,
)
from monsoon_property_intelligence.ingest.manifest import create_manifest


def test_jrc_plan_covers_every_expected_artifact():
    specs = build_download_specs()
    expected = get_source_registry().sources["jrc_river_flood_hazard"].expected_artifacts

    assert len(specs) == 9
    assert {spec.artifact_name for spec in specs} == set(expected)


def test_jrc_plan_uses_raw_depth_for_all_return_periods():
    depth_specs = [spec for spec in build_download_specs() if spec.layer_type == "raw_depth"]

    assert [spec.return_period_years for spec in depth_specs] == list(RETURN_PERIODS)
    assert all("_depth.tif" in spec.url for spec in depth_specs)
    assert all("_depth_reclass.tif" not in spec.url for spec in depth_specs)


def test_jrc_plan_uses_official_varanasi_tile():
    specs = build_download_specs()

    assert VARANASI_TILE_ID == "ID192_N30_E80"
    assert all(VARANASI_TILE_ID in spec.url for spec in specs)


def test_jrc_plan_includes_both_quality_masks():
    mask_types = {
        spec.layer_type for spec in build_download_specs() if spec.return_period_years is None
    }

    assert mask_types == {"permanent_water_mask", "spurious_depth_mask"}


def test_download_skips_already_verified_artifacts(tmp_path: Path, monkeypatch):
    registry = get_source_registry()
    messages: list[str] = []
    for spec in build_download_specs():
        artifact = tmp_path / spec.artifact_name
        artifact.write_bytes(f"synthetic-{spec.artifact_name}".encode())
        create_manifest(artifact, "jrc_river_flood_hazard", registry)

    def reject_import(_name: str):
        raise AssertionError("network dependency should not be imported")

    monkeypatch.setattr(
        "monsoon_property_intelligence.ingest.downloaders.jrc_flood.import_module",
        reject_import,
    )

    paths = download_all(tmp_path, registry, messages.append)

    assert len(paths) == 9
    assert len(messages) == 9
    assert all(message.startswith("Verified existing") for message in messages)
