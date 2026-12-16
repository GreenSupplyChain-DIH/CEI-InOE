"""PostgreSQL coverage for estimated herd output on daily dairy records."""

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import app


def test_daily_herd_estimate_distinguishes_missing_from_zero(client, auth_headers):
    url = os.environ.get("API_TEST_DATABASE_URL")
    if not url:
        pytest.skip("API_TEST_DATABASE_URL is required for PostgreSQL query tests")
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TEMP TABLE dairy_production (
                id integer PRIMARY KEY, production_date date, datasource_id integer, source_type text DEFAULT 'csv',
                day_production_per_cow_kg numeric(10,2), number_of_animals integer, average_lactation_days integer,
                fed_per_cow_total_kg numeric, fed_per_cow_water_kg numeric, feed_efficiency numeric, rumination_minutes integer,
                source_batch_id uuid, source_api_endpoint text, source_device_id text, ingested_at timestamptz
            ) ON COMMIT DROP
        """))
        conn.execute(text("""
            INSERT INTO dairy_production (id, production_date, datasource_id, day_production_per_cow_kg, number_of_animals)
            SELECT n, date '2026-10-01' + n - 1, 73, milk, animals FROM (VALUES
                (1, 13.37, 3), (2, 0, 3), (3, 13.37, 0), (4, 0, 0),
                (5, NULL, 3), (6, 13.37, NULL), (7, NULL, 0), (8, 0, NULL), (9, NULL, NULL),
                (10, -1, 3), (11, 13.37, -1), (12, 'NaN'::numeric, 3)
            ) AS inputs(n, milk, animals)
        """))
        with Session(bind=conn) as session:
            app.dependency_overrides[get_db] = lambda: session
            response = client.get("/api/v1/dairy/daily", headers=auth_headers, params={
                "datasource_id": 73, "start_date": "2026-10-01", "end_date": "2026-10-12",
            })
            assert response.status_code == 200
            body = response.json()
            assert body["total"] == 12
            assert {r["id"]: r["estimated_herd_kg"] for r in body["data"]} == {
                1: 40.11, 2: 0, 3: 0, 4: 0, 5: None, 6: None,
                7: None, 8: None, 9: None, 10: None, 11: None, 12: None,
            }
        conn.rollback()
    engine.dispose()
