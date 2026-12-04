from pathlib import Path

from fastapi.testclient import TestClient

from monsoon_property_intelligence.api.app import app
from monsoon_property_intelligence.config import Settings

client = TestClient(app)


def test_health_identifies_pilot_and_boundary_status():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["city"] == "Varanasi"
    assert response.json()["boundary_status"].startswith("provisional")


def test_sources_expose_required_provenance():
    response = client.get("/sources")

    assert response.status_code == 200
    sources = response.json()["sources"]
    assert sources["esa_worldcover"]["resolution_m"] == 10
    assert sources["bhuvan_lulc_aoi"]["required"] is False
    assert sources["jrc_river_flood_hazard"]["release"] == "2.1.2"


def test_readiness_reports_unacquired_required_sources(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "monsoon_property_intelligence.api.app.get_settings",
        lambda: Settings(raw_data_dir=tmp_path),
    )
    response = client.get("/readiness")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ready"] is False
    assert payload["required_ready"] == 0
    assert payload["required_total"] == 6
    assert payload["sources"]["bhuvan_lulc_aoi"]["required"] is False
