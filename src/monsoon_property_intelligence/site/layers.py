"""Derived raster layers for site screening, all resampled onto the DEM grid.

Everything here is computed from local artifacts only. The layer stack is cached in
``data/derived/site_layers.npz`` and rebuilt when any input file changes.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from numpy.typing import NDArray
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.transform import Affine
from rasterio.warp import reproject
from scipy import ndimage

from monsoon_property_intelligence.rating.policy import RETURN_PERIODS

FloatGrid = NDArray[np.float32]

CACHE_VERSION = 5
MEANINGFUL_DEPTH_M = 0.10
NEIGHBOURHOOD_RADIUS_M = 500.0
GROUND_FILTER_CELLS = 5
GROUND_FILTER_PERCENTILE = 20
PERSISTENT_WATER_OCCURRENCE_PCT = 50
WATERWAY_TYPES = ("river", "stream", "canal", "drain", "ditch")

OPTIONAL_LAYERS = {
    "s1_flood_years": "sentinel1_flood_frequency.tif",
    "built_first_year": "dynamic_world_built_first_year.tif",
}


@dataclass(frozen=True)
class GridSpec:
    """North-up EPSG:4326 grid description."""

    west: float
    north: float
    dx: float
    dy: float
    width: int
    height: int

    @property
    def transform(self) -> Affine:
        return Affine(self.dx, 0.0, self.west, 0.0, -self.dy, self.north)

    @property
    def east(self) -> float:
        return self.west + self.dx * self.width

    @property
    def south(self) -> float:
        return self.north - self.dy * self.height

    @property
    def lat0(self) -> float:
        return (self.north + self.south) / 2

    @property
    def metres_per_deg_lat(self) -> float:
        return 110_574.0

    @property
    def metres_per_deg_lon(self) -> float:
        return 111_320.0 * math.cos(math.radians(self.lat0))

    @property
    def cell_width_m(self) -> float:
        return self.dx * self.metres_per_deg_lon

    @property
    def cell_height_m(self) -> float:
        return self.dy * self.metres_per_deg_lat

    @property
    def cell_area_m2(self) -> float:
        return self.cell_width_m * self.cell_height_m

    def to_json(self) -> dict[str, float | int]:
        return {
            "west": self.west,
            "north": self.north,
            "dx": self.dx,
            "dy": self.dy,
            "width": self.width,
            "height": self.height,
        }


@dataclass(frozen=True)
class SiteLayers:
    grid: GridSpec
    arrays: dict[str, NDArray[Any]]
    meta: dict[str, Any]

    @property
    def flood_grid(self) -> GridSpec:
        """The flood model's own grid, used for plot statistics."""
        return GridSpec(**self.meta["flood_grid"])

    def has(self, key: str) -> bool:
        return key in self.arrays

    def depth(self, return_period: int) -> FloatGrid:
        return self.arrays[f"depth_rp{return_period}"]


@dataclass(frozen=True)
class LayerPaths:
    raw_dir: Path
    processed_dir: Path
    derived_dir: Path

    @property
    def dem(self) -> Path:
        return self.raw_dir / "earth_engine" / "copernicus_dem_glo30.tif"

    @property
    def surface_water(self) -> Path:
        return self.raw_dir / "earth_engine" / "jrc_surface_water_v1_4.tif"

    @property
    def worldcover(self) -> Path:
        return self.raw_dir / "earth_engine" / "esa_worldcover_2021_v200.tif"

    @property
    def buildings(self) -> Path:
        return self.raw_dir / "overture" / "overture_buildings.parquet"

    @property
    def hydrology(self) -> Path:
        return self.processed_dir / "osm" / "osm_hydrology.parquet"

    def jrc_depth(self, return_period: int) -> Path:
        return self.raw_dir / "jrc_flood" / f"jrc_flood_rp{return_period}.tif"

    @property
    def jrc_permanent_water(self) -> Path:
        return self.raw_dir / "jrc_flood" / "jrc_flood_permanent_water.tif"

    def optional(self, key: str) -> Path:
        return self.raw_dir / "earth_engine" / OPTIONAL_LAYERS[key]

    @property
    def cache(self) -> Path:
        return self.derived_dir / "site_layers.npz"

    def required(self) -> list[Path]:
        return [
            self.dem,
            self.surface_water,
            self.worldcover,
            self.jrc_permanent_water,
            *[self.jrc_depth(period) for period in RETURN_PERIODS],
        ]

    def tracked(self) -> list[Path]:
        optional = [self.optional(key) for key in OPTIONAL_LAYERS]
        return [*self.required(), self.buildings, self.hydrology, *optional]


class MissingSourceError(RuntimeError):
    """Raised when a required local artifact has not been acquired."""


def input_fingerprint(paths: LayerPaths) -> str:
    digest = hashlib.sha256(f"v{CACHE_VERSION}".encode())
    for path in paths.tracked():
        if path.is_file():
            stat = path.stat()
            digest.update(f"{path.name}:{stat.st_size}:{int(stat.st_mtime)}".encode())
        else:
            digest.update(f"{path.name}:missing".encode())
    return digest.hexdigest()


def _resample(
    path: Path,
    grid: GridSpec,
    band: int,
    resampling: Resampling,
    dtype: str,
    src_nodata: float | None = None,
    fill: float = 0.0,
) -> NDArray[Any]:
    destination = np.full((grid.height, grid.width), fill, dtype=dtype)
    with rasterio.open(path) as dataset:
        reproject(
            source=rasterio.band(dataset, band),
            destination=destination,
            src_nodata=src_nodata if src_nodata is not None else dataset.nodata,
            dst_transform=grid.transform,
            dst_crs="EPSG:4326",
            dst_nodata=fill,
            resampling=resampling,
        )
    return destination


def dem_quality_problem(dem: FloatGrid) -> str | None:
    """Detect elevation rasters that cannot be real terrain.

    A raster interpolated from a much coarser grid is locally planar: its second
    differences vanish. Real 30 m terrain, even on a floodplain, is never that smooth.
    """
    if not np.isfinite(dem).all():
        return "dem_contains_missing_values"
    curvature = max(
        float(np.abs(np.diff(dem.astype(np.float64), 2, axis=0)).mean()),
        float(np.abs(np.diff(dem.astype(np.float64), 2, axis=1)).mean()),
    )
    if curvature < 1e-3:
        return "dem_is_interpolated_from_coarse_grid"
    return None


def _read_native(
    path: Path, extent: GridSpec, nodata: float | None = None
) -> tuple[NDArray[Any], GridSpec]:
    """Read a raster on its own grid, clipped to whole cells covering ``extent``."""
    from rasterio.windows import Window, from_bounds

    with rasterio.open(path) as dataset:
        if dataset.crs is None or dataset.crs.to_epsg() != 4326:
            raise RuntimeError(f"{path.name} must be stored in EPSG:4326")
        raw = from_bounds(extent.west, extent.south, extent.east, extent.north, dataset.transform)
        col0 = max(0, math.floor(raw.col_off))
        row0 = max(0, math.floor(raw.row_off))
        col1 = min(dataset.width, math.ceil(raw.col_off + raw.width))
        row1 = min(dataset.height, math.ceil(raw.row_off + raw.height))
        if col1 <= col0 or row1 <= row0:
            raise RuntimeError(f"{path.name} does not cover the pilot area")
        window = Window(col0, row0, col1 - col0, row1 - row0)
        data = dataset.read(1, window=window)
        transform = dataset.window_transform(window)
        missing = nodata if nodata is not None else dataset.nodata
    if missing is not None:
        data = np.where(data == missing, 0, data)
    grid = GridSpec(
        west=transform.c,
        north=transform.f,
        dx=transform.a,
        dy=-transform.e,
        width=data.shape[1],
        height=data.shape[0],
    )
    return data, grid


def ground_surface(dem: FloatGrid) -> FloatGrid:
    """Approximate bare ground from a surface model.

    Copernicus GLO-30 is a surface model, so roofs and tree canopy raise cell values.
    A low percentile over a 5x5 window (about 150 m) suppresses those without inventing
    detail; it is a proxy, not a survey.
    """
    filtered = ndimage.percentile_filter(
        dem, GROUND_FILTER_PERCENTILE, size=GROUND_FILTER_CELLS, mode="nearest"
    )
    return np.asarray(filtered, dtype=np.float32)


def relative_elevation(ground: FloatGrid, grid: GridSpec, radius_m: float) -> FloatGrid:
    """Ground height minus the mean ground height within ``radius_m`` (box window)."""
    size = (
        max(3, int(round(2 * radius_m / grid.cell_height_m)) | 1),
        max(3, int(round(2 * radius_m / grid.cell_width_m)) | 1),
    )
    mean = ndimage.uniform_filter(ground.astype(np.float64), size=size, mode="nearest")
    return np.asarray(ground - mean, dtype=np.float32)


def slope_degrees(ground: FloatGrid, grid: GridSpec) -> FloatGrid:
    gy, gx = np.gradient(ground.astype(np.float64), grid.cell_height_m, grid.cell_width_m)
    return np.asarray(np.degrees(np.arctan(np.hypot(gx, gy))), dtype=np.float32)


def nearest_feature(
    mask: NDArray[np.bool_], ground: FloatGrid, grid: GridSpec
) -> tuple[FloatGrid, FloatGrid]:
    """Distance (m) to the nearest True cell and ground height above that cell."""
    if not mask.any():
        empty = np.full(ground.shape, np.nan, dtype=np.float32)
        return empty, empty
    distance, indices = ndimage.distance_transform_edt(
        ~mask, sampling=(grid.cell_height_m, grid.cell_width_m), return_indices=True
    )
    nearest_ground = ground[indices[0], indices[1]]
    return (
        np.asarray(distance, dtype=np.float32),
        np.asarray(ground - nearest_ground, dtype=np.float32),
    )


def _read_geometries(path: Path) -> tuple[NDArray[Any], dict[str, list[Any]]]:
    import pyarrow.parquet as pq
    import shapely

    table = pq.read_table(path)
    columns = {name: table.column(name).to_pylist() for name in table.column_names}
    wkb = columns.pop("geometry")
    geometries = shapely.from_wkb(np.array(wkb, dtype=object))
    return geometries, columns


def building_cover(path: Path, grid: GridSpec) -> tuple[FloatGrid, NDArray[np.float32]]:
    """Fraction of each cell covered by building footprints, plus centroid table.

    Footprint area is attributed to the cell containing the centroid, which is accurate
    enough at 30 m for neighbourhood statistics. The centroid table (lon, lat, area_m2)
    supports exact counts inside a drawn plot.
    """
    import pyarrow.parquet as pq
    import shapely

    cover = np.zeros((grid.height, grid.width), dtype=np.float64)
    tables: list[NDArray[np.float32]] = []
    parquet = pq.ParquetFile(path)
    scale = grid.metres_per_deg_lon * grid.metres_per_deg_lat
    for batch in parquet.iter_batches(batch_size=100_000, columns=["geometry"]):
        geometries = shapely.from_wkb(np.array(batch.column(0).to_pylist(), dtype=object))
        valid = ~shapely.is_missing(geometries)
        geometries = geometries[valid]
        centroids = shapely.centroid(geometries)
        lon = shapely.get_x(centroids)
        lat = shapely.get_y(centroids)
        area = shapely.area(geometries) * scale
        tables.append(np.column_stack([lon, lat, area]).astype(np.float32))
        col = np.floor((lon - grid.west) / grid.dx).astype(np.int64)
        row = np.floor((grid.north - lat) / grid.dy).astype(np.int64)
        inside = (col >= 0) & (col < grid.width) & (row >= 0) & (row < grid.height)
        np.add.at(cover, (row[inside], col[inside]), area[inside])
    fraction = np.clip(cover / grid.cell_area_m2, 0.0, 1.0).astype(np.float32)
    table = np.concatenate(tables) if tables else np.zeros((0, 3), dtype=np.float32)
    return fraction, table


def waterway_mask(path: Path, grid: GridSpec) -> NDArray[np.bool_]:
    geometries, columns = _read_geometries(path)
    shapes = [
        (geometry, 1)
        for geometry, feature_type in zip(geometries, columns["feature_type"], strict=True)
        if geometry is not None and feature_type in WATERWAY_TYPES
    ]
    if not shapes:
        return np.zeros((grid.height, grid.width), dtype=bool)
    burned = rasterize(
        shapes,
        out_shape=(grid.height, grid.width),
        transform=grid.transform,
        fill=0,
        all_touched=True,
        dtype="uint8",
    )
    return np.asarray(burned, dtype=bool)


def build_layers(paths: LayerPaths) -> SiteLayers:
    missing = [str(path) for path in paths.required() if not path.is_file()]
    if missing:
        raise MissingSourceError("required artifacts are missing: " + ", ".join(missing))

    with rasterio.open(paths.dem) as dataset:
        if dataset.crs is None or dataset.crs.to_epsg() != 4326:
            raise RuntimeError("the DEM must be stored in EPSG:4326")
        grid = GridSpec(
            west=dataset.transform.c,
            north=dataset.transform.f,
            dx=dataset.transform.a,
            dy=-dataset.transform.e,
            width=dataset.width,
            height=dataset.height,
        )
        dem = dataset.read(1).astype(np.float32)

    arrays: dict[str, NDArray[Any]] = {}
    meta: dict[str, Any] = {"optional": {}, "buildings": False, "waterways": False}
    terrain_problem = dem_quality_problem(dem)
    meta["terrain_problem"] = terrain_problem
    ground: FloatGrid | None = None
    if terrain_problem is None:
        ground = ground_surface(dem)
        arrays["dem"] = dem
        arrays["ground"] = ground
        arrays["relative_elevation"] = relative_elevation(ground, grid, NEIGHBOURHOOD_RADIUS_M)
        arrays["slope"] = slope_degrees(ground, grid)

    for period in RETURN_PERIODS:
        depth = _resample(paths.jrc_depth(period), grid, 1, Resampling.nearest, "float32")
        arrays[f"depth_rp{period}"] = np.clip(depth, 0.0, None)
        # Plot statistics use the model's own 90 m cells, so no resampling error enters.
        native, native_grid = _read_native(paths.jrc_depth(period), grid)
        arrays[f"native_depth_rp{period}"] = np.clip(native, 0.0, None).astype(np.float32)
        meta["flood_grid"] = native_grid.to_json()
    native_permanent, _ = _read_native(paths.jrc_permanent_water, grid, nodata=255)
    arrays["native_permanent_water"] = native_permanent > 0
    permanent = _resample(
        paths.jrc_permanent_water, grid, 1, Resampling.nearest, "uint8", src_nodata=255
    )
    arrays["permanent_water"] = permanent > 0

    occurrence = _resample(
        paths.surface_water, grid, 1, Resampling.nearest, "float32", src_nodata=-128
    )
    seasonality = _resample(
        paths.surface_water, grid, 2, Resampling.nearest, "float32", src_nodata=-128
    )
    arrays["water_occurrence"] = np.clip(occurrence, 0, 100).astype(np.float32)
    arrays["water_seasonality"] = np.clip(seasonality, 0, 12).astype(np.float32)

    arrays["land_cover"] = _resample(paths.worldcover, grid, 1, Resampling.mode, "uint8")
    with rasterio.open(paths.worldcover) as dataset:
        built_source = (dataset.read(1) == 50).astype(np.float32)
        built = np.zeros((grid.height, grid.width), dtype=np.float32)
        reproject(
            source=built_source,
            destination=built,
            src_transform=dataset.transform,
            src_crs=dataset.crs,
            dst_transform=grid.transform,
            dst_crs="EPSG:4326",
            resampling=Resampling.average,
        )
    arrays["built_share"] = built

    if paths.buildings.is_file():
        cover, table = building_cover(paths.buildings, grid)
        arrays["building_cover"] = cover
        arrays["building_table"] = table
        meta["buildings"] = True

    persistent_water = arrays["water_occurrence"] >= PERSISTENT_WATER_OCCURRENCE_PCT
    water_mask = persistent_water | arrays["permanent_water"]
    if paths.hydrology.is_file():
        water_mask = water_mask | waterway_mask(paths.hydrology, grid)
        meta["waterways"] = True
    reference = ground if ground is not None else np.zeros(dem.shape, dtype=np.float32)
    distance, height = nearest_feature(water_mask, reference, grid)
    arrays["water_distance"] = distance
    if ground is not None:
        arrays["height_above_water"] = height

    for key in OPTIONAL_LAYERS:
        path = paths.optional(key)
        if not path.is_file():
            meta["optional"][key] = None
            continue
        with rasterio.open(path) as dataset:
            band_count = dataset.count
        arrays[key] = _resample(path, grid, 1, Resampling.nearest, "float32", fill=np.nan)
        if key == "s1_flood_years" and band_count >= 2:
            arrays["s1_observed_years"] = _resample(
                path, grid, 2, Resampling.nearest, "float32", fill=np.nan
            )
        meta["optional"][key] = path.name

    meta["grid"] = grid.to_json()
    return SiteLayers(grid=grid, arrays=arrays, meta=meta)


def save_layers(layers: SiteLayers, paths: LayerPaths) -> None:
    paths.derived_dir.mkdir(parents=True, exist_ok=True)
    meta = {**layers.meta, "fingerprint": input_fingerprint(paths)}
    temporary = paths.cache.with_suffix(".part.npz")
    payload: dict[str, Any] = {"__meta__": np.array(json.dumps(meta)), **layers.arrays}
    np.savez_compressed(temporary, **payload)
    temporary.replace(paths.cache)


def load_cached(paths: LayerPaths) -> SiteLayers | None:
    if not paths.cache.is_file():
        return None
    with np.load(paths.cache, allow_pickle=False) as archive:
        meta = json.loads(str(archive["__meta__"]))
        if meta.get("fingerprint") != input_fingerprint(paths):
            return None
        arrays = {key: archive[key] for key in archive.files if key != "__meta__"}
    grid = GridSpec(**meta["grid"])
    return SiteLayers(grid=grid, arrays=arrays, meta=meta)


_LOCK = threading.Lock()
_CACHE: dict[str, SiteLayers] = {}


def get_layers(paths: LayerPaths, rebuild: bool = False) -> SiteLayers:
    """Return the layer stack, building and caching it on first use."""
    key = str(paths.cache.resolve())
    with _LOCK:
        if not rebuild and key in _CACHE:
            return _CACHE[key]
        layers = None if rebuild else load_cached(paths)
        if layers is None:
            layers = build_layers(paths)
            save_layers(layers, paths)
        _CACHE[key] = layers
        return layers
