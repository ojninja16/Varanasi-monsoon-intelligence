from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class BoundingBox(BaseModel):
    west: float = Field(ge=-180, le=180)
    south: float = Field(ge=-90, le=90)
    east: float = Field(ge=-180, le=180)
    north: float = Field(ge=-90, le=90)


class CityConfig(BaseModel):
    city: str
    country: str
    storage_crs: str
    metric_crs: str
    pilot_bbox: BoundingBox
    district_bbox: BoundingBox | None = None
    data_buffer_m: int = Field(gt=0)
    boundary_status: str


class SourceConfig(BaseModel):
    title: str
    release: str
    access: str
    uri: str
    license: str
    attribution: str
    resolution_m: float | None
    required: bool
    expected_artifacts: list[str] = Field(min_length=1)


class SourceRegistry(BaseModel):
    sources: dict[str, SourceConfig]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://mpi:mpi@localhost:5432/mpi"
    mpi_config_dir: Path = PROJECT_ROOT / "config"
    raw_data_dir: Path = PROJECT_ROOT / "data/raw"
    processed_data_dir: Path = PROJECT_ROOT / "data/processed"
    derived_data_dir: Path = PROJECT_ROOT / "data/derived"
    ee_project: str | None = None
    bhuvan_access_token: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"

    @model_validator(mode="after")
    def resolve_project_paths(self) -> Settings:
        for field_name in (
            "mpi_config_dir",
            "raw_data_dir",
            "processed_data_dir",
            "derived_data_dir",
        ):
            path = getattr(self, field_name)
            if not path.is_absolute():
                setattr(self, field_name, PROJECT_ROOT / path)
        return self


def _load_yaml(path: Path) -> object:
    with path.open(encoding="utf-8") as config_file:
        return yaml.safe_load(config_file)


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_city_config() -> CityConfig:
    path = get_settings().mpi_config_dir / "varanasi.yaml"
    return CityConfig.model_validate(_load_yaml(path))


@lru_cache
def get_source_registry() -> SourceRegistry:
    path = get_settings().mpi_config_dir / "sources.yaml"
    return SourceRegistry.model_validate(_load_yaml(path))
