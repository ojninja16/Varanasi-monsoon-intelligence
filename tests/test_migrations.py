from pathlib import Path


def migration_sql(name: str) -> str:
    migration = Path("alembic/versions") / name
    return migration.read_text(encoding="utf-8")


def test_initial_migration_enables_required_postgis_extensions():
    sql = migration_sql("0001_initial_spatial_schema.py")

    assert "CREATE EXTENSION IF NOT EXISTS postgis" in sql
    assert "CREATE EXTENSION IF NOT EXISTS postgis_raster" in sql


def test_fact_schema_enforces_one_typed_value():
    sql = migration_sql("0002_analysis_facts_and_reports.py")

    assert "num_nonnulls(value_numeric, value_text, value_json) <= 1" in sql
    assert "confidence = 'unavailable'" in sql
    assert "missing_reason IS NOT NULL" in sql
    assert "confidence <> 'unavailable'" in sql
    assert "missing_reason IS NULL" in sql


def test_rating_schema_supports_undetermined_and_policy_versioning():
    sql = migration_sql("0002_analysis_facts_and_reports.py")

    assert "'LOW', 'MODERATE', 'HIGH', 'UNDETERMINED'" in sql
    assert "policy_checksum_sha256" in sql
    assert "policy_version" in sql


def test_reports_are_linked_to_one_analysis_run_and_checksummed():
    sql = migration_sql("0002_analysis_facts_and_reports.py")

    assert "analysis_run_id uuid NOT NULL UNIQUE REFERENCES analysis_runs(id)" in sql
    assert "report_checksum_sha256" in sql
