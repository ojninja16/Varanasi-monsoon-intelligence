from pathlib import Path

import pytest

from monsoon_property_intelligence.database.raster_ingest import jrc_layer_identity


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("jrc_flood_rp10.tif", ("jrc_flood_depth_rp10", 10)),
        ("jrc_flood_rp500.tif", ("jrc_flood_depth_rp500", 500)),
        ("jrc_flood_permanent_water.tif", ("jrc_flood_permanent_water", None)),
        ("jrc_flood_spurious_depths.tif", ("jrc_flood_spurious_depths", None)),
    ],
)
def test_jrc_layer_identity(filename: str, expected: tuple[str, int | None]):
    assert jrc_layer_identity(Path(filename)) == expected


def test_jrc_layer_identity_rejects_unknown_file():
    with pytest.raises(ValueError, match="unsupported JRC raster"):
        jrc_layer_identity(Path("unknown.tif"))
