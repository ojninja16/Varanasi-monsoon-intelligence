"""Create source, property, and spatial layer tables."""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis_raster")
    op.execute(
        """
        CREATE TABLE source_datasets (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source_key text NOT NULL,
            release text NOT NULL,
            uri text NOT NULL,
            license text NOT NULL,
            attribution text NOT NULL,
            publication_date date,
            accessed_at timestamptz NOT NULL,
            metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
            UNIQUE (source_key, release)
        );

        CREATE TABLE ingest_runs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source_dataset_id bigint NOT NULL REFERENCES source_datasets(id),
            checksum_sha256 text NOT NULL,
            parameters jsonb NOT NULL,
            started_at timestamptz NOT NULL,
            completed_at timestamptz,
            status text NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
            UNIQUE (source_dataset_id, checksum_sha256, parameters)
        );

        CREATE TABLE properties (
            id uuid PRIMARY KEY,
            input_address text,
            geom geometry(Point, 4326) NOT NULL,
            geocode_source text NOT NULL,
            geocode_confidence text NOT NULL CHECK (
                geocode_confidence IN ('high', 'medium', 'low', 'unavailable')
            ),
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX properties_geom_gix ON properties USING gist (geom);

        CREATE TABLE buildings (
            id text PRIMARY KEY,
            source_dataset_id bigint NOT NULL REFERENCES source_datasets(id),
            geom geometry(Geometry, 4326) NOT NULL,
            footprint_area_m2 double precision NOT NULL CHECK (footprint_area_m2 >= 0),
            source_properties jsonb NOT NULL DEFAULT '{}'::jsonb
        );
        CREATE INDEX buildings_geom_gix ON buildings USING gist (geom);

        CREATE TABLE hydrology_features (
            id text PRIMARY KEY,
            source_dataset_id bigint NOT NULL REFERENCES source_datasets(id),
            feature_type text NOT NULL,
            name text,
            geom geometry(Geometry, 4326) NOT NULL,
            source_properties jsonb NOT NULL DEFAULT '{}'::jsonb
        );
        CREATE INDEX hydrology_features_geom_gix ON hydrology_features USING gist (geom);

        CREATE TABLE raster_tiles (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source_dataset_id bigint NOT NULL REFERENCES source_datasets(id),
            layer_key text NOT NULL,
            return_period_years integer,
            rast raster NOT NULL,
            metadata jsonb NOT NULL DEFAULT '{}'::jsonb
        );
        CREATE INDEX raster_tiles_hull_gix ON raster_tiles USING gist (ST_ConvexHull(rast));
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS raster_tiles")
    op.execute("DROP TABLE IF EXISTS hydrology_features")
    op.execute("DROP TABLE IF EXISTS buildings")
    op.execute("DROP TABLE IF EXISTS properties")
    op.execute("DROP TABLE IF EXISTS ingest_runs")
    op.execute("DROP TABLE IF EXISTS source_datasets")
