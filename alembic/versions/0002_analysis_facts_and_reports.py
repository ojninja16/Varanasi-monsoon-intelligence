"""Create provenance-aware facts, ratings, and report snapshots."""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE analysis_runs (
            id uuid PRIMARY KEY,
            property_id uuid NOT NULL REFERENCES properties(id),
            policy_version text NOT NULL,
            policy_checksum_sha256 text NOT NULL CHECK (
                policy_checksum_sha256 ~ '^[0-9a-f]{64}$'
            ),
            started_at timestamptz NOT NULL,
            completed_at timestamptz,
            status text NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
            error_message text,
            CHECK (
                (status = 'failed' AND error_message IS NOT NULL)
                OR (status <> 'failed' AND error_message IS NULL)
            )
        );
        CREATE INDEX analysis_runs_property_idx ON analysis_runs (property_id, started_at DESC);

        CREATE TABLE exposure_facts (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            analysis_run_id uuid NOT NULL REFERENCES analysis_runs(id),
            property_id uuid NOT NULL REFERENCES properties(id),
            field_name text NOT NULL,
            value_numeric double precision,
            value_text text,
            value_json jsonb,
            unit text,
            source_dataset_id bigint NOT NULL REFERENCES source_datasets(id),
            source_date date NOT NULL,
            confidence text NOT NULL CHECK (
                confidence IN ('high', 'medium', 'low', 'unavailable')
            ),
            method text NOT NULL,
            resolution_m double precision CHECK (resolution_m > 0),
            source_references jsonb NOT NULL DEFAULT '[]'::jsonb,
            missing_reason text,
            computed_at timestamptz NOT NULL,
            UNIQUE (analysis_run_id, field_name),
            CHECK (num_nonnulls(value_numeric, value_text, value_json) <= 1),
            CHECK (
                (confidence = 'unavailable'
                    AND num_nonnulls(value_numeric, value_text, value_json) = 0
                    AND missing_reason IS NOT NULL)
                OR
                (confidence <> 'unavailable'
                    AND num_nonnulls(value_numeric, value_text, value_json) = 1
                    AND missing_reason IS NULL)
            )
        );
        CREATE INDEX exposure_facts_property_idx
            ON exposure_facts (property_id, field_name, computed_at DESC);

        CREATE TABLE ratings (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            analysis_run_id uuid NOT NULL UNIQUE REFERENCES analysis_runs(id),
            property_id uuid NOT NULL REFERENCES properties(id),
            rating text NOT NULL CHECK (
                rating IN ('LOW', 'MODERATE', 'HIGH', 'UNDETERMINED')
            ),
            evidence_confidence text NOT NULL CHECK (
                evidence_confidence IN ('high', 'medium', 'low', 'unavailable')
            ),
            policy_version text NOT NULL,
            rationale jsonb NOT NULL,
            missing_fields jsonb NOT NULL DEFAULT '[]'::jsonb,
            rated_at timestamptz NOT NULL
        );

        CREATE TABLE reports (
            id uuid PRIMARY KEY,
            analysis_run_id uuid NOT NULL UNIQUE REFERENCES analysis_runs(id),
            property_id uuid NOT NULL REFERENCES properties(id),
            schema_version text NOT NULL,
            report jsonb NOT NULL,
            report_checksum_sha256 text NOT NULL CHECK (
                report_checksum_sha256 ~ '^[0-9a-f]{64}$'
            ),
            generated_at timestamptz NOT NULL
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS reports")
    op.execute("DROP TABLE IF EXISTS ratings")
    op.execute("DROP TABLE IF EXISTS exposure_facts")
    op.execute("DROP TABLE IF EXISTS analysis_runs")
