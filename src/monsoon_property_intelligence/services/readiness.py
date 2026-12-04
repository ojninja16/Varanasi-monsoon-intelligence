from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from monsoon_property_intelligence.config import SourceRegistry
from monsoon_property_intelligence.ingest.manifest import (
    discover_manifests,
    load_manifest,
    verify_artifact,
)


class SourceReadiness(BaseModel):
    model_config = ConfigDict(frozen=True)

    required: bool
    status: str
    errors: list[str]


class DataReadiness(BaseModel):
    model_config = ConfigDict(frozen=True)

    ready: bool
    required_ready: int
    required_total: int
    sources: dict[str, SourceReadiness]


def assess_data_readiness(root: Path, registry: SourceRegistry) -> DataReadiness:
    source_manifests: dict[str, list[Path]] = {}
    for path in discover_manifests(root):
        manifest = load_manifest(path)
        source_manifests.setdefault(manifest.source_key, []).append(path)

    readiness: dict[str, SourceReadiness] = {}
    for source_key, source in registry.sources.items():
        paths = source_manifests.get(source_key, [])
        if not paths:
            readiness[source_key] = SourceReadiness(
                required=source.required,
                status="not_acquired",
                errors=[],
            )
            continue

        errors: list[str] = []
        artifact_names: set[str] = set()
        for path in paths:
            manifest = load_manifest(path)
            artifact_names.add(manifest.artifact_path)
            artifact = path.with_name(manifest.artifact_path)
            errors.extend(verify_artifact(artifact, manifest, registry).errors)
        missing_artifacts = sorted(set(source.expected_artifacts) - artifact_names)
        errors.extend(f"expected artifact is missing: {name}" for name in missing_artifacts)
        readiness[source_key] = SourceReadiness(
            required=source.required,
            status="invalid" if errors else "verified",
            errors=errors,
        )

    required_sources = [item for item in readiness.values() if item.required]
    required_ready = sum(item.status == "verified" for item in required_sources)
    return DataReadiness(
        ready=required_ready == len(required_sources),
        required_ready=required_ready,
        required_total=len(required_sources),
        sources=readiness,
    )
