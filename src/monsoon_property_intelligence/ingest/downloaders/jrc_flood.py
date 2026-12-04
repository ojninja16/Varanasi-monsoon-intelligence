from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from monsoon_property_intelligence.config import SourceRegistry
from monsoon_property_intelligence.ingest.manifest import (
    create_manifest,
    load_manifest,
    manifest_path,
    verify_artifact,
)

BASE_URL = "https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/CEMS-GLOFAS/flood_hazard"
VARANASI_TILE_ID = "ID192_N30_E80"
RETURN_PERIODS = (10, 20, 50, 75, 100, 200, 500)


class JrcFloodDownloadSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    artifact_name: str
    url: str
    tile_id: str = VARANASI_TILE_ID
    return_period_years: int | None = None
    layer_type: str


def build_download_specs() -> list[JrcFloodDownloadSpec]:
    depths = [
        JrcFloodDownloadSpec(
            artifact_name=f"jrc_flood_rp{period}.tif",
            url=f"{BASE_URL}/RP{period}/{VARANASI_TILE_ID}_RP{period}_depth.tif",
            return_period_years=period,
            layer_type="raw_depth",
        )
        for period in RETURN_PERIODS
    ]
    masks = [
        JrcFloodDownloadSpec(
            artifact_name="jrc_flood_permanent_water.tif",
            url=f"{BASE_URL}/Permanent_WaterBodies/{VARANASI_TILE_ID}_permanent_water.tif",
            layer_type="permanent_water_mask",
        ),
        JrcFloodDownloadSpec(
            artifact_name="jrc_flood_spurious_depths.tif",
            url=f"{BASE_URL}/Spurious_Depths/{VARANASI_TILE_ID}_spurious_depth_areas.tif",
            layer_type="spurious_depth_mask",
        ),
    ]
    return [*depths, *masks]


def download_all(
    output_dir: Path,
    registry: SourceRegistry,
    progress: Callable[[str], None] | None = None,
) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    downloaded: list[Path] = []
    pending: list[JrcFloodDownloadSpec] = []

    for spec in build_download_specs():
        destination = output_dir / spec.artifact_name
        sidecar = manifest_path(destination)
        if destination.is_file() and sidecar.is_file():
            existing = load_manifest(sidecar)
            if verify_artifact(destination, existing, registry).valid:
                downloaded.append(destination)
                if progress:
                    progress(f"Verified existing {destination}")
                continue
        pending.append(spec)

    if not pending:
        return downloaded

    httpx: Any = import_module("httpx")
    with httpx.Client(follow_redirects=True, timeout=300) as client:
        for spec in pending:
            destination = output_dir / spec.artifact_name
            temporary = destination.with_suffix(f"{destination.suffix}.part")
            temporary.unlink(missing_ok=True)
            try:
                with client.stream("GET", spec.url) as response:
                    response.raise_for_status()
                    with temporary.open("wb") as output:
                        for chunk in response.iter_bytes():
                            output.write(chunk)
                if temporary.stat().st_size == 0:
                    raise RuntimeError(f"JRC returned an empty artifact: {spec.url}")
                temporary.replace(destination)
            except Exception:
                temporary.unlink(missing_ok=True)
                raise

            create_manifest(
                destination,
                "jrc_river_flood_hazard",
                registry,
                spec.model_dump(mode="json"),
            )
            downloaded.append(destination)
            if progress:
                progress(f"Downloaded {destination}")
    return downloaded
