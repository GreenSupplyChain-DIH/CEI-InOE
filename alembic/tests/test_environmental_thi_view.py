"""PostgreSQL regression tests for per-reading THI and elapsed-hour coverage."""
import os
from datetime import date
from decimal import Decimal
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
        conn.execute(text("SET LOCAL TIME ZONE 'Asia/Kathmandu'"))
        conn.execute(text("CREATE TEMP TABLE datasource (id int PRIMARY KEY, site_id int, data_type text, status text)"))
        conn.execute(text("""CREATE TEMP TABLE environmental_metrics
            (datasource_id int, timestamp timestamptz, temperature numeric(6,2), humidity numeric(6,2))"""))
        conn.execute(text("""INSERT INTO datasource VALUES
            (1, 1, 'weather', 'offline'), (2, 2, 'environmental', 'online'), (3, 1, 'energy', 'online')"""))
        scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1]))
        migration = scripts.get_revision("4d9f6a83c712").module
        conn.execute(text(f"CREATE TEMP VIEW v_env_thi_hourly AS {migration.ENV_THI_HOURLY_QUERY}"))
        yield conn
    engine.dispose()


def test_per_reading_pairs_zeros_and_invalid_inputs(db):
    db.execute(text("""INSERT INTO environmental_metrics VALUES
        (1, '2025-01-10 12:00Z', 20, NULL), (2, '2025-01-10 12:00Z', NULL, 60),
        (1, '2025-01-10 12:10Z', NULL, 55), (1, '2025-01-10 12:20Z', 0, 0),
        (1, '2025-01-10 12:30Z', 20, 100), (1, '2025-01-10 12:40Z', 20, 101),
        (1, '2025-01-10 12:50Z', 20, -1), (1, '2025-01-10 13:00Z', 'NaN', 60),
        (1, '2025-01-10 13:10Z', 20, 'NaN'), (2, '2025-01-10 13:00Z', 20, 50),
        (3, '2025-01-10 12:00Z', 30, 70), (NULL, '2025-01-10 12:00Z', 30, 70),
        (1, CURRENT_TIMESTAMP + interval '1 day', 30, 70)
    """))
    rows = db.execute(text("SELECT site_id, datasource_id, thi FROM v_env_thi_hourly ORDER BY datasource_id, timestamp"))
    assert rows.all() == [
        (1, 1, None), (1, 1, None), (1, 1, Decimal("46.4")), (1, 1, 68),
        (1, 1, None), (1, 1, None), (1, 1, None), (1, 1, None),
        (2, 2, None), (2, 2, Decimal("65.2")),
    ]
    assert db.execute(text("SELECT temperature, humidity FROM v_env_thi_hourly WHERE humidity = 101")).one() == (20, 101)


def test_sample_weighted_thi_and_distinct_hours_on_cyprus_clock_change(db):
    db.execute(text("""INSERT INTO environmental_metrics VALUES
        (1, '2025-10-25 20:59Z', 20, 50), (1, '2025-10-26 00:10Z', 10, 20),
        (1, '2025-10-26 01:10Z', 30, 80), (1, '2025-10-26 01:50Z', 30, 80),
        (1, '2025-10-26 02:05Z', NULL, 80), (1, '2025-10-26 22:00Z', 20, 50)
    """))
    rows = db.execute(text("""
        SELECT local_date, count(thi), count(DISTINCT hour_start) FILTER (WHERE thi IS NOT NULL),
               round(avg(thi), 2)
        FROM v_env_thi_hourly GROUP BY local_date ORDER BY local_date
    """)).all()
    assert rows == [
        (date(2025, 10, 25), 1, 1, Decimal("65.20")),
        (date(2025, 10, 26), 3, 2, Decimal("73.09")),
        (date(2025, 10, 27), 1, 1, Decimal("65.20")),
    ]
