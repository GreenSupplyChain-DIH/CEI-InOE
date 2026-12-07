"""Report the temperature-humidity index for each environmental reading."""
from typing import Sequence, Union

from alembic import op


revision: str = "4d9f6a83c712"
down_revision: Union[str, None] = "c3e764a19b52"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ENV_THI_HOURLY_QUERY = """
    SELECT d.site_id, e.datasource_id, e.timestamp,
           (e.timestamp AT TIME ZONE 'Europe/Nicosia')::date AS local_date,
           date_trunc('hour', e.timestamp, 'UTC') AS hour_start,
           e.temperature, e.humidity,
           CASE WHEN e.temperature > '-Infinity'::numeric AND e.temperature < 'Infinity'::numeric
                     AND e.humidity BETWEEN 0 AND 100
                THEN 0.8 * e.temperature + (e.humidity / 100.0) * (e.temperature - 14.4) + 46.4
           END AS thi
    FROM environmental_metrics AS e
    JOIN datasource AS d ON d.id = e.datasource_id
    WHERE d.data_type IN ('weather', 'environmental') AND e.timestamp <= CURRENT_TIMESTAMP
"""


def upgrade() -> None:
    op.execute(f"CREATE VIEW reporting.v_env_thi_hourly WITH (security_invoker = true) AS {ENV_THI_HOURLY_QUERY}")


def downgrade() -> None:
    op.execute("DROP VIEW reporting.v_env_thi_hourly")
