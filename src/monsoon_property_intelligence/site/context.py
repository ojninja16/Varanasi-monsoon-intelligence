"""Vector context for site screening: roads, localities, amenities, projects, RERA, circle rates."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
import shapely
import yaml
from pydantic import BaseModel, ConfigDict
from shapely.geometry import LineString, MultiLineString, Point
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

from monsoon_property_intelligence.ingest.downloaders.up_rera import (
    ARTIFACT_TEMPLATE as RERA_ARTIFACT_TEMPLATE,
)
from monsoon_property_intelligence.ingest.downloaders.up_rera import ReraSnapshot, load_snapshot
from monsoon_property_intelligence.ingest.processors.igrs_rates import (
    ARTIFACT_TEMPLATE as CIRCLE_RATE_ARTIFACT_TEMPLATE,
)
from monsoon_property_intelligence.ingest.processors.igrs_rates import (
    CircleRateSnapshot,
)
from monsoon_property_intelligence.ingest.processors.igrs_rates import (
    load_snapshot as load_circle_rates,
)

MAJOR_ROAD_KINDS = ("motorway", "trunk", "primary")
ProjectStatus = Literal["operational", "partly_open", "under_construction", "approved", "proposed"]
Precision = Literal["mapped", "published_coordinates", "indicative", "none"]


@dataclass(frozen=True)
class LocalPlane:
    """Equirectangular metric plane centred on the pilot area.

    Error is below 0.1% over a 40 km city extent, which is well inside the precision of
    every dataset used here.
    """

    lon0: float
    lat0: float

    @property
    def mx(self) -> float:
        return 111_320.0 * math.cos(math.radians(self.lat0))

    @property
    def my(self) -> float:
        return 110_574.0

    def forward(self, geometry: BaseGeometry) -> BaseGeometry:
        return shapely.transform(geometry, self._forward)

    def inverse(self, geometry: BaseGeometry) -> BaseGeometry:
        return shapely.transform(geometry, self._inverse)

    def _forward(self, coords: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
        out = np.empty_like(coords, dtype=np.float64)
        out[:, 0] = (coords[:, 0] - self.lon0) * self.mx
        out[:, 1] = (coords[:, 1] - self.lat0) * self.my
        return out

    def _inverse(self, coords: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
        out = np.empty_like(coords, dtype=np.float64)
        out[:, 0] = coords[:, 0] / self.mx + self.lon0
        out[:, 1] = coords[:, 1] / self.my + self.lat0
        return out


class ProjectGeometry(BaseModel):
    model_config = ConfigDict(frozen=True)

    type: Literal["point", "line", "osm_road", "osm_water", "none"]
    lon: float | None = None
    lat: float | None = None
    name: str | None = None
    coords: list[tuple[float, float]] | None = None


class Project(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    category: str
    status: ProjectStatus
    status_note: str
    status_as_of: str
    summary: str
    agency: str | None = None
    cost_crore: float | None = None
    geometry: ProjectGeometry
    precision: Precision
    precision_note: str
    source_title: str
    source_url: str


class ProjectRegister(BaseModel):
    model_config = ConfigDict(frozen=True)

    compiled_on: str
    method: str
    projects: list[Project]


def load_projects(path: Path) -> ProjectRegister:
    with path.open(encoding="utf-8") as handle:
        return ProjectRegister.model_validate(yaml.safe_load(handle))


@dataclass
class _Layer:
    geometries: list[BaseGeometry]
    records: list[dict[str, Any]]
    tree: STRtree | None = field(default=None)

    def __post_init__(self) -> None:
        self.tree = STRtree(self.geometries) if self.geometries else None

    def nearest(self, geometry: BaseGeometry) -> tuple[dict[str, Any], float] | None:
        if self.tree is None:
            return None
        index = int(self.tree.nearest(geometry))
        return self.records[index], float(self.geometries[index].distance(geometry))

    def within(self, geometry: BaseGeometry, distance_m: float) -> list[dict[str, Any]]:
        if self.tree is None:
            return []
        indices = self.tree.query(geometry, predicate="dwithin", distance=distance_m)
        return [self.records[int(index)] for index in indices]

    def within_with_distance(
        self, geometry: BaseGeometry, distance_m: float
    ) -> list[tuple[dict[str, Any], float]]:
        """Records within ``distance_m``, nearest first, with their distance in metres."""
        if self.tree is None:
            return []
        indices = self.tree.query(geometry, predicate="dwithin", distance=distance_m)
        found = [
            (self.records[int(index)], float(self.geometries[int(index)].distance(geometry)))
            for index in indices
        ]
        return sorted(found, key=lambda item: item[1])


class SiteContext:
    """Spatial lookups against OSM context, mapped water and the project register."""

    def __init__(
        self,
        plane: LocalPlane,
        osm: dict[str, Any] | None,
        hydrology: list[tuple[BaseGeometry, dict[str, Any]]] | None,
        register: ProjectRegister | None,
        rera: ReraSnapshot | None = None,
        circle_rates: CircleRateSnapshot | None = None,
    ) -> None:
        self.plane = plane
        self.has_osm = osm is not None
        self.has_hydrology = hydrology is not None
        self.register = register
        self.rera = rera
        osm = osm or {}

        roads = [r for r in osm.get("roads", []) if len(r.get("coords", [])) >= 2]
        self._all_roads = roads
        major = [r for r in roads if r["kind"] in MAJOR_ROAD_KINDS]
        self.major_roads = _Layer(
            [plane.forward(LineString(r["coords"])) for r in major],
            [{k: r.get(k) for k in ("id", "kind", "name", "ref")} for r in major],
        )
        self.places = self._points(osm.get("places", []))
        self.amenities = self._points(osm.get("amenities", []))
        anchors = osm.get("anchors", [])
        self.stations = self._points([a for a in anchors if a["kind"] == "railway_station"])
        self.airports = self._points(
            [a for a in anchors if a["kind"] == "airport" and "International" in (a["name"] or "")]
        )
        self._place_records = [p for p in osm.get("places", []) if p.get("name")]

        hydrology = hydrology or []
        self._hydrology = hydrology
        self.water = _Layer(
            [plane.forward(geometry) for geometry, _ in hydrology],
            [record for _, record in hydrology],
        )
        self._project_geometries: dict[str, BaseGeometry] = {}
        for project in register.projects if register else []:
            geometry = self._resolve_project(project)
            if geometry is not None:
                self._project_geometries[project.id] = geometry

        located = [
            p
            for p in (rera.projects if rera else [])
            if p.lon is not None and p.lat is not None and p.location_check in ("ok", "swapped")
        ]
        self.rera_unlocated = len(rera.projects) - len(located) if rera else 0
        self.rera_layer = _Layer(
            [plane.forward(Point(p.lon, p.lat)) for p in located],
            [p.model_dump(mode="json") for p in located],
        )

        self.circle_rates = circle_rates
        placed = [
            item
            for item in (circle_rates.localities if circle_rates else [])
            if item.location_verified and item.lon is not None and item.lat is not None
        ]
        self.circle_unlocated = len(circle_rates.localities) - len(placed) if circle_rates else 0
        self.circle_layer = _Layer(
            [plane.forward(Point(item.lon, item.lat)) for item in placed],
            [item.model_dump(mode="json") for item in placed],
        )

    def _points(self, records: list[dict[str, Any]]) -> _Layer:
        return _Layer(
            [self.plane.forward(Point(r["lon"], r["lat"])) for r in records],
            [{k: r.get(k) for k in ("id", "kind", "name", "lon", "lat")} for r in records],
        )

    def _resolve_project(self, project: Project) -> BaseGeometry | None:
        geometry = project.geometry
        if geometry.type == "point" and geometry.lon is not None and geometry.lat is not None:
            return self.plane.forward(Point(geometry.lon, geometry.lat))
        if geometry.type == "line" and geometry.coords and len(geometry.coords) >= 2:
            return self.plane.forward(LineString(geometry.coords))
        if geometry.type == "osm_road" and geometry.name:
            lines = [
                LineString(r["coords"]) for r in self._all_roads if r.get("name") == geometry.name
            ]
            return self.plane.forward(MultiLineString(lines)) if lines else None
        if geometry.type == "osm_water" and geometry.name:
            lines = [
                g
                for g, record in self._hydrology
                if record.get("name") == geometry.name and g.geom_type == "LineString"
            ]
            return self.plane.forward(MultiLineString(lines)) if lines else None
        return None

    def project_geometry_lonlat(self, project_id: str) -> BaseGeometry | None:
        geometry = self._project_geometries.get(project_id)
        return self.plane.inverse(geometry) if geometry is not None else None

    def project_distances(self, geometry_m: BaseGeometry) -> list[tuple[Project, float | None]]:
        results: list[tuple[Project, float | None]] = []
        for project in self.register.projects if self.register else []:
            target = self._project_geometries.get(project.id)
            results.append(
                (project, float(target.distance(geometry_m)) if target is not None else None)
            )
        return results

    def search_places(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        needle = query.strip().lower()
        if len(needle) < 2:
            return []
        starts = [p for p in self._place_records if p["name"].lower().startswith(needle)]
        contains = [
            p for p in self._place_records if needle in p["name"].lower() and p not in starts
        ]
        return [
            {"name": p["name"], "kind": p["kind"], "lon": p["lon"], "lat": p["lat"]}
            for p in (starts + contains)[:limit]
        ]


def load_context(
    processed_dir: Path,
    config_dir: Path,
    lon0: float,
    lat0: float,
    raw_dir: Path | None = None,
    district: str = "Varanasi",
) -> SiteContext:
    plane = LocalPlane(lon0, lat0)
    osm_path = processed_dir / "osm" / "osm_context.json"
    osm = json.loads(osm_path.read_text(encoding="utf-8")) if osm_path.is_file() else None

    hydrology: list[tuple[BaseGeometry, dict[str, Any]]] | None = None
    hydrology_path = processed_dir / "osm" / "osm_hydrology.parquet"
    if hydrology_path.is_file():
        import pyarrow.parquet as pq

        table = pq.read_table(hydrology_path)
        geometries = shapely.from_wkb(np.array(table.column("geometry").to_pylist(), dtype=object))
        types = table.column("feature_type").to_pylist()
        names = table.column("name").to_pylist()
        ids = table.column("id").to_pylist()
        hydrology = [
            (geometry, {"id": i, "feature_type": t, "name": n})
            for geometry, i, t, n in zip(geometries, ids, types, names, strict=True)
            if geometry is not None and not geometry.is_empty
        ]

    register_path = config_dir / "projects-varanasi.yaml"
    register = load_projects(register_path) if register_path.is_file() else None
    rera = None
    circle_rates = None
    if raw_dir is not None:
        rera = load_snapshot(
            raw_dir / "up_rera" / RERA_ARTIFACT_TEMPLATE.format(district=district.lower())
        )
        circle_rates = load_circle_rates(
            raw_dir / "igrs" / CIRCLE_RATE_ARTIFACT_TEMPLATE.format(district=district.lower())
        )
    return SiteContext(plane, osm, hydrology, register, rera, circle_rates)
