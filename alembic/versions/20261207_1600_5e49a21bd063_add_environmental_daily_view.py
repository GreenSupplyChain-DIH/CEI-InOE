"""Summarize environmental sensor readings by Cyprus calendar day."""
from typing import Sequence, Union

from alembic import op


revision: str = "5e49a21bd063"
down_revision: Union[str, None] = "4d9f6a83c712"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ENV_DAILY_QUERY = """
    WITH readings AS (
        SELECT site_id, datasource_id, local_date, timestamp, hour_start, thi,
               CASE WHEN temperature > '-Infinity'::numeric AND temperature < 'Infinity'::numeric
                    THEN temperature END AS temperature,
               CASE WHEN humidity > '-Infinity'::numeric AND humidity < 'Infinity'::numeric
                    THEN humidity END AS humidity
        FROM reporting.v_env_thi_hourly
    )
    SELECT site_id, datasource_id, local_date,
           sum(temperature) AS temperature_sum, count(temperature) AS temperature_count,
           avg(temperature) AS avg_temperature, min(temperature) AS min_temperature,
           max(temperature) AS max_temperature,
           (array_agg(temperature ORDER BY timestamp DESC)
               FILTER (WHERE temperature IS NOT NULL))[1] AS latest_temperature,
           max(timestamp) FILTER (WHERE temperature IS NOT NULL) AS latest_temperature_ts,
           count(DISTINCT hour_start) FILTER (WHERE temperature IS NOT NULL) AS temperature_observed_hours,
           sum(humidity) AS humidity_sum, count(humidity) AS humidity_count,
           avg(humidity) AS avg_humidity, min(humidity) AS min_humidity, max(humidity) AS max_humidity,
           (array_agg(humidity ORDER BY timestamp DESC)
               FILTER (WHERE humidity IS NOT NULL))[1] AS latest_humidity,
           max(timestamp) FILTER (WHERE humidity IS NOT NULL) AS latest_humidity_ts,
           count(DISTINCT hour_start) FILTER (WHERE humidity IS NOT NULL) AS humidity_observed_hours,
           sum(thi) AS thi_sum, count(thi) AS thi_count, avg(thi) AS avg_thi,
           count(DISTINCT hour_start) FILTER (WHERE thi IS NOT NULL) AS thi_observed_hours,
           (extract(epoch FROM (
               ((local_date + 1)::timestamp AT TIME ZONE 'Europe/Nicosia') -
               (local_date::timestamp AT TIME ZONE 'Europe/Nicosia')
           )) / 3600)::integer AS expected_hours
    FROM readings
    GROUP BY site_id, datasource_id, local_date
"""


def upgrade() -> None:
    op.execute(f"CREATE VIEW reporting.v_env_daily WITH (security_invoker = true) AS {ENV_DAILY_QUERY}")


def downgrade() -> None:
    op.execute("DROP VIEW reporting.v_env_daily")
