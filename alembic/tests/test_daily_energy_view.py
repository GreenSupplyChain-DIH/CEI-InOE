"""PostgreSQL regression tests for the meter-day reporting query."""
import os
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text


@pytest.fixture
def db():
    url = os.environ.get("API_TEST_DATABASE_URL")
    if not url:
        pytest.skip("API_TEST_DATABASE_URL is required for PostgreSQL view tests")
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.execute(text("SET LOCAL TIME ZONE 'America/New_York'"))
        conn.execute(text("""CREATE TEMP TABLE datasource
            (id int PRIMARY KEY, site_id int, data_type text, status text)"""))
        conn.execute(text("""CREATE TEMP TABLE fact_energy_hourly
            (datasource_id int, ts timestamp, energy_kwh double precision, UNIQUE (datasource_id, ts))"""))
        conn.execute(text("""INSERT INTO datasource VALUES
            (1, 1, 'energy', 'online'), (2, 2, 'energy', 'online'), (3, 1, 'weather', 'online'),
            (4, 1, 'energy', 'offline'), (5, NULL, 'energy', 'online')"""))
        scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1]))
        migration = scripts.get_revision("c3e764a19b52").module
        conn.execute(text(f"CREATE TEMP VIEW v_energy_daily AS {migration.DAILY_ENERGY_QUERY}"))
        yield conn
    engine.dispose()


@pytest.mark.parametrize("day,start,hours", [
    ("2025-03-30", "2025-03-29 22:00", 23),
    ("2025-10-26", "2025-10-25 21:00", 25),
])
def test_full_cyprus_day_and_unambiguous_peak_times(db, day, start, hours):
    db.execute(text("""
        INSERT INTO fact_energy_hourly
        SELECT 1, CAST(:start AS timestamp) + n * interval '1 hour',
               CASE WHEN n IN (3, 4) THEN 5 ELSE 0 END
        FROM generate_series(-1, :hours) AS n
    """), {"start": start, "hours": hours})
    row = db.execute(text("SELECT * FROM v_energy_daily WHERE local_date = :day"),
                     {"day": date.fromisoformat(day)}).mappings().one()
    assert (row["site_id"], row["datasource_id"], row["energy_kwh"]) == (1, 1, 10)
    assert row["observed_hours"] == row["expected_hours"] == hours
    assert row["peak_hourly_kwh"] == 5 and row["peak_hour_count"] == 2
    from_start = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    assert (row["first_peak_ts"] - from_start).total_seconds() == 3 * 3600
    assert (row["latest_hour_ts"] - from_start).total_seconds() == (hours - 1) * 3600
    assert row["latest_hourly_kwh"] == 0


def test_partial_zero_missing_and_source_eligibility(db):
    db.execute(text("""
        INSERT INTO fact_energy_hourly VALUES
            (1, '2025-01-03 00:00', 0), (1, '2025-01-03 00:30', 50),
            (1, '2025-01-04 10:00', 'NaN'), (1, '2025-01-04 12:00', 'Infinity'),
            (1, '2025-01-04 13:00', '-Infinity'), (1, '2025-01-04 14:15', 40),
            (1, date_trunc('hour', CURRENT_TIMESTAMP AT TIME ZONE 'UTC') + interval '1 day', 7),
            (2, '2025-01-03 00:00', 5), (3, '2025-01-03 00:00', 10),
            (4, '2025-01-03 00:00', 15), (5, '2025-01-03 00:00', 20),
            (NULL, '2025-01-03 00:00', 30)
    """))
    assert db.execute(text("""
        SELECT site_id, datasource_id, local_date, energy_kwh, observed_hours, expected_hours,
               peak_hourly_kwh, latest_hourly_kwh
        FROM v_energy_daily ORDER BY site_id
    """)).all() == [
        (1, 1, date(2025, 1, 3), 0, 1, 24, 0, 0),
        (2, 2, date(2025, 1, 3), 5, 1, 24, 5, 5),
    ]
