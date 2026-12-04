from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from monsoon_property_intelligence import __version__
from monsoon_property_intelligence.api.site import router as site_router
from monsoon_property_intelligence.config import (
    get_city_config,
    get_settings,
    get_source_registry,
)
from monsoon_property_intelligence.database.building_query import match_building
from monsoon_property_intelligence.database.connection import database_connection
from monsoon_property_intelligence.database.environment_query import sample_environment
from monsoon_property_intelligence.database.flood_query import sample_flood_point
from monsoon_property_intelligence.database.hydrology import nearest_hydrology
from monsoon_property_intelligence.services.flood_analysis import (
    FloodPointReport,
    analyze_flood_sample,
)
from monsoon_property_intelligence.services.readiness import assess_data_readiness

app = FastAPI(
    title="Monsoon Property Intelligence",
    version=__version__,
    description="Evidence-backed river flood exposure reports for the Varanasi pilot.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
app.include_router(site_router)


class PointAnalysisRequest(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


@app.get("/health")
def health() -> dict[str, str]:
    city = get_city_config()
    return {
        "status": "ok",
        "version": __version__,
        "city": city.city,
        "boundary_status": city.boundary_status,
    }


@app.get("/sources")
def sources() -> dict[str, object]:
    registry = get_source_registry()
    return {
        "sources": {key: source.model_dump(mode="json") for key, source in registry.sources.items()}
    }


@app.get("/readiness")
def readiness() -> dict[str, object]:
    result = assess_data_readiness(get_settings().raw_data_dir, get_source_registry())
    return result.model_dump(mode="json")


@app.post("/analysis/point", response_model=FloodPointReport)
def analyze_point(request: PointAnalysisRequest) -> FloodPointReport:
    bbox = get_city_config().pilot_bbox
    if not (
        bbox.west <= request.longitude <= bbox.east and bbox.south <= request.latitude <= bbox.north
    ):
        raise HTTPException(status_code=422, detail="Point is outside the Varanasi pilot bounds")
    with database_connection(get_settings()) as connection:
        sample = sample_flood_point(connection, request.longitude, request.latitude)
        building = match_building(connection, request.longitude, request.latitude)
        hydrology = nearest_hydrology(
            connection,
            request.longitude,
            request.latitude,
            "osm_transportation_hydrology",
        )
        environment = sample_environment(connection, request.longitude, request.latitude)
        observed_water = nearest_hydrology(
            connection,
            request.longitude,
            request.latitude,
            "jrc_global_surface_water",
        )
    return analyze_flood_sample(
        sample,
        request.latitude,
        request.longitude,
        building,
        hydrology,
        environment,
        observed_water,
    )
