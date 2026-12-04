from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from monsoon_property_intelligence.config import SourceRegistry

MANIFEST_SUFFIX = ".manifest.json"


class ArtifactManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_key: str
    source_release: str
    artifact_path: str
    acquired_at: datetime
    source_uri: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    byte_size: int = Field(gt=0)
    parameters: dict[str, Any] = Field(default_factory=dict)


class VerificationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    valid: bool
    errors: list[str] = Field(default_factory=list)


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as artifact:
        while chunk := artifact.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_path(artifact_path: Path) -> Path:
    return artifact_path.with_name(f"{artifact_path.name}{MANIFEST_SUFFIX}")


def create_manifest(
    artifact_path: Path,
    source_key: str,
    registry: SourceRegistry,
    parameters: dict[str, Any] | None = None,
) -> ArtifactManifest:
    if not artifact_path.is_file():
        raise FileNotFoundError(artifact_path)
    source = registry.sources.get(source_key)
    if source is None:
        raise ValueError(f"unknown source key: {source_key}")

    manifest = ArtifactManifest(
        source_key=source_key,
        source_release=source.release,
        artifact_path=artifact_path.name,
        acquired_at=datetime.now(UTC),
        source_uri=source.uri,
        sha256=sha256_file(artifact_path),
        byte_size=artifact_path.stat().st_size,
        parameters=parameters or {},
    )
    manifest_path(artifact_path).write_text(
        manifest.model_dump_json(indent=2),
        encoding="utf-8",
    )
    return manifest


def load_manifest(path: Path) -> ArtifactManifest:
    return ArtifactManifest.model_validate_json(path.read_text(encoding="utf-8"))


def verify_artifact(
    artifact_path: Path,
    manifest: ArtifactManifest,
    registry: SourceRegistry,
) -> VerificationResult:
    errors: list[str] = []
    source = registry.sources.get(manifest.source_key)
    if source is None:
        errors.append(f"unknown source key: {manifest.source_key}")
    elif source.release != manifest.source_release:
        mismatch = (
            f"source release mismatch: manifest={manifest.source_release}, "
            f"configured={source.release}"
        )
        errors.append(mismatch)

    if artifact_path.name != manifest.artifact_path:
        errors.append("artifact filename does not match manifest")
    if not artifact_path.is_file():
        errors.append("artifact file is missing")
        return VerificationResult(valid=False, errors=errors)
    if artifact_path.stat().st_size != manifest.byte_size:
        errors.append("artifact byte size does not match manifest")
    if artifact_path.stat().st_size == 0:
        errors.append("artifact file is empty")
    if sha256_file(artifact_path) != manifest.sha256:
        errors.append("artifact checksum does not match manifest")
    return VerificationResult(valid=not errors, errors=errors)


def discover_manifests(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(root.rglob(f"*{MANIFEST_SUFFIX}"))
