from monsoon_property_intelligence.config import Settings
from monsoon_property_intelligence.database.connection import psycopg_dsn


def test_psycopg_dsn_removes_sqlalchemy_driver_name():
    settings = Settings(database_url="postgresql+psycopg://user:pass@db:5432/name")

    assert psycopg_dsn(settings) == "postgresql://user:pass@db:5432/name"


def test_psycopg_dsn_preserves_native_postgresql_url():
    settings = Settings(database_url="postgresql://user:pass@db:5432/name")

    assert psycopg_dsn(settings) == "postgresql://user:pass@db:5432/name"
