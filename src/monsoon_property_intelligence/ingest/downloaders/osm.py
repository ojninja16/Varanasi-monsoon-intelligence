from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from typing import Any

from monsoon_property_intelligence.config import SourceRegistry
from monsoon_property_intelligence.ingest.manifest import (
    create_manifest,
    load_manifest,
    manifest_path,
    verify_artifact,
)

ARTIFACT_NAME = "osm_central_zone.osm.pbf"


def download_osm(
    output_dir: Path,
    registry: SourceRegistry,
    progress: Callable[[str], None] | None = None,
) -> Path:
    source = registry.sources["osm_transportation_hydrology"]
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / ARTIFACT_NAME
    sidecar = manifest_path(destination)
    if destination.is_file() and sidecar.is_file():
        existing = load_manifest(sidecar)
        if verify_artifact(destination, existing, registry).valid:
            if progress:
                progress(f"Verified existing {destination}")
            return destination

    temporary = destination.with_suffix(f"{destination.suffix}.part")
    temporary.unlink(missing_ok=True)
    httpx: Any = import_module("httpx")
    try:
        with (
            httpx.Client(follow_redirects=True, timeout=300) as client,
            client.stream("GET", source.uri) as response,
        ):
            response.raise_for_status()
            with temporary.open("wb") as output:
                for chunk in response.iter_bytes():
                    output.write(chunk)
        if temporary.stat().st_size == 0:
            raise RuntimeError("Geofabrik returned an empty OSM artifact")
        temporary.replace(destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    create_manifest(
        destination,
        "osm_transportation_hydrology",
        registry,
        {"format": "OSM PBF", "snapshot_date": source.release},
    )
    if progress:
        progress(f"Downloaded {destination}")
    return destination
