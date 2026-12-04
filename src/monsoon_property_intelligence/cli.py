import json
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml

from monsoon_property_intelligence.config import (
    PROJECT_ROOT,
    get_city_config,
    get_settings,
    get_source_registry,
)
from monsoon_property_intelligence.database.building_ingest import ingest_overture_buildings
from monsoon_property_intelligence.database.connection import database_connection
from monsoon_property_intelligence.database.earth_engine_rasters import (
    ingest_earth_engine_rasters,
)
from monsoon_property_intelligence.database.hydrology import ingest_hydrology
from monsoon_property_intelligence.database.raster_ingest import ingest_jrc_rasters
from monsoon_property_intelligence.database.sources import database_status, synchronize_sources
from monsoon_property_intelligence.ingest.downloaders.earth_engine import (
    buffered_region,
    build_export_specs,
    export_all,
)
from monsoon_property_intelligence.ingest.downloaders.jrc_flood import (
    build_download_specs as build_jrc_download_specs,
)
from monsoon_property_intelligence.ingest.downloaders.jrc_flood import (
    download_all as download_jrc_flood,
)
from monsoon_property_intelligence.ingest.downloaders.osm import download_osm
from monsoon_property_intelligence.ingest.downloaders.overture import (
    ARTIFACT_NAME as OVERTURE_ARTIFACT_NAME,
)
from monsoon_property_intelligence.ingest.downloaders.overture import (
    build_extract_sql,
    export_buildings,
)
from monsoon_property_intelligence.ingest.downloaders.up_rera import download_rera
from monsoon_property_intelligence.ingest.manifest import (
    create_manifest,
    discover_manifests,
    load_manifest,
    verify_artifact,
)
from monsoon_property_intelligence.ingest.processors.osm_context import export_context
from monsoon_property_intelligence.ingest.processors.osm_hydrology import export_hydrology

app = typer.Typer(no_args_is_help=True)
data_app = typer.Typer(no_args_is_help=True)
db_app = typer.Typer(no_args_is_help=True)
site_app = typer.Typer(no_args_is_help=True)
app.add_typer(data_app, name="data")
app.add_typer(db_app, name="db")
app.add_typer(site_app, name="site")


@site_app.command("build")
def site_build() -> None:
    """Rebuild the derived site-screening layers from local artifacts."""
    from monsoon_property_intelligence.site.layers import (
        LayerPaths,
        MissingSourceError,
        get_layers,
    )

    settings = get_settings()
    paths = LayerPaths(
        settings.raw_data_dir, settings.processed_data_dir, settings.derived_data_dir
    )
    try:
        layers = get_layers(paths, rebuild=True)
    except MissingSourceError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"Built {len(layers.arrays)} layers at {paths.cache}")
    if layers.meta.get("terrain_problem"):
        typer.echo(
            f"Terrain layers skipped: {layers.meta['terrain_problem']}. "
            "Re-export with: mpi data ee-export --only copernicus_dem_glo30.tif"
        )
    for key, artifact in layers.meta["optional"].items():
        typer.echo(f"{key}: {'loaded' if artifact else 'not exported yet'}")


@db_app.command("sync-sources")
def db_sync_sources() -> None:
    """Persist the configured source registry in PostgreSQL."""
    with database_connection(get_settings()) as connection:
        count = synchronize_sources(connection, get_source_registry())
    typer.echo(f"Synchronized {count} source datasets.")


@db_app.command("status")
def db_status() -> None:
    """Report live PostGIS, migration, and source-registry status."""
    with database_connection(get_settings()) as connection:
        status = database_status(connection)
    typer.echo(json.dumps(status, indent=2))


@db_app.command("ingest-jrc")
def db_ingest_jrc(
    input_dir: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path(
        "data/raw/jrc_flood"
    ),
) -> None:
    """Verify, clip, and tile JRC flood rasters into local PostGIS."""
    with database_connection(get_settings()) as connection:
        counts = ingest_jrc_rasters(
            connection,
            input_dir,
            get_city_config(),
            get_source_registry(),
        )
    typer.echo(json.dumps(counts, indent=2))


@db_app.command("ingest-buildings")
def db_ingest_buildings(
    artifact: Annotated[Path, typer.Option(exists=True, file_okay=True, dir_okay=False)] = Path(
        "data/raw/overture/overture_buildings.parquet"
    ),
) -> None:
    """Verify and stream Overture building footprints into PostGIS."""
    with database_connection(get_settings()) as connection:
        count = ingest_overture_buildings(connection, artifact, get_source_registry())
    typer.echo(f"Ingested {count} Overture buildings.")


@db_app.command("ingest-hydrology")
def db_ingest_hydrology(
    artifact: Annotated[Path, typer.Option(exists=True, file_okay=True, dir_okay=False)] = Path(
        "data/processed/osm/osm_hydrology.parquet"
    ),
) -> None:
    """Stream processed OSM hydrology into PostGIS."""
    with database_connection(get_settings()) as connection:
        count = ingest_hydrology(connection, artifact, get_source_registry())
    typer.echo(f"Ingested {count} OSM hydrology features.")


@db_app.command("ingest-ee")
def db_ingest_earth_engine(
    input_dir: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path(
        "data/raw/earth_engine"
    ),
) -> None:
    """Verify and tile Earth Engine raster exports into PostGIS."""
    with database_connection(get_settings()) as connection:
        counts = ingest_earth_engine_rasters(connection, input_dir, get_source_registry())
    typer.echo(json.dumps(counts, indent=2))


@data_app.command("status")
def data_status() -> None:
    """Print configured source readiness before acquisition begins."""
    city = get_city_config()
    registry = get_source_registry()
    manifests = {
        load_manifest(path).source_key: path for path in discover_manifests(Path("data/raw"))
    }
    payload = {
        "city": city.city,
        "boundary_status": city.boundary_status,
        "sources": {
            key: {
                "release": source.release,
                "access": source.access,
                "required": source.required,
                "status": "manifest_found" if key in manifests else "configured_not_acquired",
            }
            for key, source in registry.sources.items()
        },
    }
    typer.echo(json.dumps(payload, indent=2))


@data_app.command("manifest")
def write_manifest(
    artifact: Annotated[Path, typer.Argument(exists=True, file_okay=True, dir_okay=False)],
    source: Annotated[str, typer.Option("--source")],
) -> None:
    """Create an immutable sidecar manifest for a downloaded or exported artifact."""
    manifest = create_manifest(artifact, source, get_source_registry())
    typer.echo(manifest.model_dump_json(indent=2))


@data_app.command("verify")
def verify_data(
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("data/raw"),
) -> None:
    """Verify all discovered artifacts against their sidecar manifests."""
    paths = discover_manifests(root)
    if not paths:
        typer.echo("No artifact manifests found.")
        raise typer.Exit(code=1)

    failed = False
    for path in paths:
        manifest = load_manifest(path)
        artifact = path.with_name(manifest.artifact_path)
        result = verify_artifact(artifact, manifest, get_source_registry())
        typer.echo(f"{'OK' if result.valid else 'INVALID'} {artifact}")
        for error in result.errors:
            typer.echo(f"  - {error}")
        failed = failed or not result.valid
    if failed:
        raise typer.Exit(code=1)


@data_app.command("ee-plan")
def earth_engine_plan() -> None:
    """Print deterministic Earth Engine exports without contacting Earth Engine."""
    payload = {
        "project_configured": bool(get_settings().ee_project),
        "region": buffered_region(get_city_config()),
        "exports": [spec.model_dump(mode="json") for spec in build_export_specs()],
    }
    typer.echo(json.dumps(payload, indent=2))


@data_app.command("ee-export")
def earth_engine_export(
    output_dir: Annotated[Path, typer.Option(file_okay=False)] = Path("data/raw/earth_engine"),
    only: Annotated[
        list[str] | None, typer.Option("--only", help="Export only these artifact names.")
    ] = None,
    history: Annotated[
        bool,
        typer.Option("--history", help="Export only the 2016-2025 radar and built-up layers."),
    ] = False,
) -> None:
    """Export configured Earth Engine rasters locally and create sidecar manifests."""
    if not output_dir.is_absolute():
        output_dir = PROJECT_ROOT / output_dir
    specs = build_export_specs()
    if only:
        selected = set(only)
    elif history:
        selected = {spec.artifact_name for spec in specs if spec.optional}
    else:
        selected = {spec.artifact_name for spec in specs if not spec.optional}
    try:
        exported = export_all(
            output_dir,
            get_city_config(),
            get_settings(),
            get_source_registry(),
            selected,
        )
    except (ImportError, RuntimeError) as error:
        typer.echo(f"Earth Engine export unavailable: {error}", err=True)
        raise typer.Exit(code=1) from error
    for path in exported:
        typer.echo(f"Exported {path}")


@data_app.command("jrc-plan")
def jrc_flood_plan() -> None:
    """Print exact JRC v2.1.2 Varanasi tile downloads without network access."""
    typer.echo(
        json.dumps(
            {"downloads": [spec.model_dump(mode="json") for spec in build_jrc_download_specs()]},
            indent=2,
        )
    )


@data_app.command("jrc-download")
def jrc_flood_download(
    output_dir: Annotated[Path, typer.Option(file_okay=False)] = Path("data/raw/jrc_flood"),
) -> None:
    """Download JRC v2.1.2 depth and quality-mask tiles for Varanasi."""
    try:
        downloaded = download_jrc_flood(output_dir, get_source_registry(), typer.echo)
    except (ImportError, RuntimeError) as error:
        typer.echo(f"JRC download unavailable: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"JRC dataset complete: {len(downloaded)} artifacts.")


@data_app.command("overture-plan")
def overture_plan(
    output_dir: Annotated[Path, typer.Option(file_okay=False)] = Path("data/raw/overture"),
) -> None:
    """Print the pinned Overture DuckDB extraction SQL without running it."""
    destination = output_dir / OVERTURE_ARTIFACT_NAME
    typer.echo(build_extract_sql(get_city_config(), get_source_registry(), destination))


@data_app.command("overture-export")
def overture_export(
    output_dir: Annotated[Path, typer.Option(file_okay=False)] = Path("data/raw/overture"),
) -> None:
    """Extract buffered Varanasi Overture buildings to local GeoParquet."""
    try:
        destination = export_buildings(output_dir, get_city_config(), get_source_registry())
    except (ImportError, RuntimeError) as error:
        typer.echo(f"Overture export unavailable: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"Exported {destination}")


@data_app.command("osm-download")
def osm_download(
    output_dir: Annotated[Path, typer.Option(file_okay=False)] = Path("data/raw/osm"),
) -> None:
    """Download the pinned Geofabrik Central Zone OSM snapshot."""
    try:
        destination = download_osm(output_dir, get_source_registry(), typer.echo)
    except (ImportError, RuntimeError) as error:
        typer.echo(f"OSM download unavailable: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"OSM dataset ready: {destination}")


@data_app.command("osm-process")
def osm_process(
    input_path: Annotated[Path, typer.Option(exists=True, file_okay=True, dir_okay=False)] = Path(
        "data/raw/osm/osm_central_zone.osm.pbf"
    ),
    output_dir: Annotated[Path, typer.Option(file_okay=False)] = Path("data/processed/osm"),
) -> None:
    """Reconstruct and clip mapped OSM hydrology ways for Varanasi."""
    destination = export_hydrology(input_path, output_dir, get_city_config())
    typer.echo(f"Processed {destination}")


@data_app.command("osm-context")
def osm_context(
    input_path: Annotated[Path, typer.Option(exists=True, file_okay=True, dir_okay=False)] = Path(
        "data/raw/osm/osm_central_zone.osm.pbf"
    ),
    output_dir: Annotated[Path, typer.Option(file_okay=False)] = Path("data/processed/osm"),
) -> None:
    """Extract roads, localities and amenities for site screening."""
    try:
        destination = export_context(input_path, output_dir, get_city_config())
    except ImportError as error:
        typer.echo(f"OSM context unavailable: install the data extra ({error})", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"Processed {destination}")


@data_app.command("rera-download")
def rera_download(
    output_dir: Annotated[Path, typer.Option(file_okay=False)] = Path("data/raw/up_rera"),
    district: Annotated[str, typer.Option(help="District name as UP-RERA spells it.")] = "Varanasi",
    delay: Annotated[float, typer.Option(help="Seconds to wait between portal requests.")] = 1.5,
    refresh_details: Annotated[
        bool,
        typer.Option(
            "--refresh-details",
            help="Re-read every project page, not only projects new since the last snapshot.",
        ),
    ] = False,
) -> None:
    """Snapshot the district's UP-RERA registered projects with coordinates and status."""
    city = get_city_config()
    try:
        destination = download_rera(
            output_dir,
            get_source_registry(),
            district,
            city.district_bbox or city.pilot_bbox,
            delay_s=delay,
            refresh_details=refresh_details,
            progress=typer.echo,
        )
    except (ImportError, RuntimeError) as error:
        typer.echo(f"UP-RERA download unavailable: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"UP-RERA snapshot ready: {destination}")


@data_app.command("circle-rates")
def circle_rates(
    raw_dir: Annotated[Path, typer.Option(file_okay=False)] = Path("data/raw/igrs"),
    district: Annotated[str, typer.Option()] = "Varanasi",
    model: Annotated[
        list[str] | None,
        typer.Option(
            help="Gemini model(s) to try in order. Default: GEMINI_MODEL, then a lite model."
        ),
    ] = None,
    geocode: Annotated[
        bool,
        typer.Option(
            "--geocode",
            help="Also look up unmatched localities by name on OSM Nominatim (1 per second).",
        ),
    ] = False,
) -> None:
    """Read the IGRS rate-list PDFs in RAW_DIR into a circle-rate table by locality."""
    from monsoon_property_intelligence.ingest.processors.igrs_rates import (
        FALLBACK_MODEL,
        build_circle_rates,
    )

    settings = get_settings()
    if not settings.gemini_api_key:
        typer.echo("GEMINI_API_KEY is not set in .env", err=True)
        raise typer.Exit(code=1)
    models = model or list(dict.fromkeys([settings.gemini_model, FALLBACK_MODEL]))
    osm_path = settings.processed_data_dir / "osm" / "osm_context.json"
    places = (
        json.loads(osm_path.read_text(encoding="utf-8")).get("places", [])
        if osm_path.is_file()
        else []
    )
    city = get_city_config()
    notes_path = settings.mpi_config_dir / "circle-rate-amendments.yaml"
    notes: dict[str, Any] = {}
    if notes_path.is_file():
        notes = yaml.safe_load(notes_path.read_text(encoding="utf-8")) or {}
    try:
        destination = build_circle_rates(
            raw_dir,
            settings.processed_data_dir,
            get_source_registry(),
            district,
            city.district_bbox or city.pilot_bbox,
            settings.gemini_api_key,
            models,
            places,
            geocode=geocode,
            progress=typer.echo,
            amendment_notes=notes.get("amendments") or {},
            district_notes=notes.get("district_notes") or [],
        )
    except (ImportError, RuntimeError, ValueError) as error:
        typer.echo(f"Circle rates unavailable: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"Circle-rate table ready: {destination}")


if __name__ == "__main__":
    app()
