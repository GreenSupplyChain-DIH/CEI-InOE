"""Report hourly meter readings by Cyprus calendar day."""
from typing import Sequence, Union

from alembic import op


revision: str = "c3e764a19b52"
down_revision: Union[str, None] = "b9c0d1e2f3a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


DAILY_ENERGY_QUERY = """
    WITH readings AS (
        SELECT d.site_id, d.id AS datasource_id,
               (h.ts AT TIME ZONE 'UTC' AT TIME ZONE 'Europe/Nicosia')::date AS local_date,
               h.ts, h.energy_kwh
        FROM datasource AS d
        JOIN fact_energy_hourly AS h ON h.datasource_id = d.id
        WHERE d.data_type = 'energy' AND d.status = 'online' AND d.site_id IS NOT NULL
          AND h.ts = date_trunc('hour', h.ts)
          AND h.ts <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
          AND h.energy_kwh > '-Infinity'::double precision AND h.energy_kwh < 'Infinity'::double precision
    ), ranked AS (
        SELECT *, max(energy_kwh) OVER meter_day AS peak_kwh, max(ts) OVER meter_day AS latest_ts
        FROM readings
        WINDOW meter_day AS (PARTITION BY site_id, datasource_id, local_date)
    )
    SELECT site_id, datasource_id, local_date, sum(energy_kwh) AS energy_kwh,
           count(*)::integer AS observed_hours,
           (extract(epoch FROM (
               ((local_date + 1)::timestamp AT TIME ZONE 'Europe/Nicosia') -
               (local_date::timestamp AT TIME ZONE 'Europe/Nicosia')
           )) / 3600)::integer AS expected_hours,
           max(peak_kwh) AS peak_hourly_kwh,
           (min(ts) FILTER (WHERE energy_kwh = peak_kwh)) AT TIME ZONE 'UTC' AS first_peak_ts,
           (count(*) FILTER (WHERE energy_kwh = peak_kwh))::integer AS peak_hour_count,
           max(energy_kwh) FILTER (WHERE ts = latest_ts) AS latest_hourly_kwh,
           max(latest_ts) AT TIME ZONE 'UTC' AS latest_hour_ts
    FROM ranked
    GROUP BY site_id, datasource_id, local_date
"""


def upgrade() -> None:
    op.execute("CREATE SCHEMA reporting")
    op.execute(f"CREATE VIEW reporting.v_energy_daily WITH (security_invoker = true) AS {DAILY_ENERGY_QUERY}")


def downgrade() -> None:
    op.execute("DROP VIEW reporting.v_energy_daily")
    op.execute("DROP SCHEMA reporting")
