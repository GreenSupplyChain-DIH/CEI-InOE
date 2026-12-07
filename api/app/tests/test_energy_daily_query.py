"""PostgreSQL tests for daily aggregation of hourly energy."""

import csv
import io
import os
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.auth import AuthenticatedPrincipal, verify_api_key
from app.db.session import get_db
from app.db.queries.energy import DailyEnergyAggregate, get_daily
from app.main import app


EMPTY_HOURLY_METRICS = {
    "peak_hourly_kwh": None, "first_peak_ts": None, "peak_hour_count": 0,
    "latest_hourly_kwh": None, "latest_hour_ts": None,
}


def missing_day(meter, day):
    return DailyEnergyAggregate(meter, day, None, 0, 24, **EMPTY_HOURLY_METRICS)


@pytest.fixture
def energy_db():
    url = os.environ.get("API_TEST_DATABASE_URL")
    if not url:
        pytest.skip("API_TEST_DATABASE_URL is required for PostgreSQL query tests")
    engine = create_engine(url)
    with engine.connect() as connection:
        connection.execute(text("""
            CREATE TEMPORARY TABLE datasource (
                id integer PRIMARY KEY, data_type text NOT NULL, status text NOT NULL, site_id integer DEFAULT 1
            ) ON COMMIT DROP
        """))
        connection.execute(text("""
            CREATE TEMPORARY TABLE fact_energy_hourly (
                datasource_id integer, ts timestamp NOT NULL, energy_kwh double precision NOT NULL
            ) ON COMMIT DROP
        """))
        connection.execute(text("""
            INSERT INTO datasource VALUES
                (1, 'energy', 'online'), (2, 'energy', 'online'),
                (3, 'energy', 'offline'), (4, 'weather', 'online')
        """))
        connection.execute(text("""
            INSERT INTO fact_energy_hourly
            SELECT 1, timestamp '2026-01-01' + n * interval '1 hour', 1.0
            FROM generate_series(0, 23) AS n
        """))
        connection.execute(text("""
            INSERT INTO fact_energy_hourly VALUES
                (1, '2026-01-01 00:30', 2),
                (1, '2026-01-02 12:00', 3),
                (1, '2026-01-02 12:30', 4),
                (1, '2025-12-31 23:00', 99),
                (1, '2026-01-03 00:00', 99),
                (3, '2026-01-01 00:00', 99),
                (4, '2026-01-01 00:00', 99),
                (NULL, '2026-01-01 00:00', 99)
        """))
        with Session(bind=connection) as session:
            yield session
        connection.rollback()
    engine.dispose()


def test_daily_query_sums_hours_generates_missing_days_and_paginates(energy_db):
    kwargs = dict(db=energy_db, start_date=date(2026, 1, 1), end_date=date(2026, 1, 2))
    records, total = get_daily(**kwargs, page_size=2)
    assert total == 4
    noon = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
    assert records == [
        DailyEnergyAggregate(
            1, date(2026, 1, 2), 7.0, 1, 24, peak_hourly_kwh=3.0, first_peak_ts=noon,
            peak_hour_count=1, latest_hourly_kwh=3.0, latest_hour_ts=noon,
        ),
        missing_day(2, date(2026, 1, 2)),
    ]
    records, total = get_daily(**kwargs, page=2, page_size=2)
    assert total == 4
    midnight = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert records == [
        DailyEnergyAggregate(
            1, date(2026, 1, 1), 26.0, 24, 24, peak_hourly_kwh=1.0, first_peak_ts=midnight,
            peak_hour_count=24, latest_hourly_kwh=1.0, latest_hour_ts=midnight.replace(hour=23),
        ),
        missing_day(2, date(2026, 1, 1)),
    ]
    assert get_daily(**kwargs, page=3, page_size=2) == ([], 4)


def test_daily_query_filters_access_and_online_energy_datasources(energy_db):
    kwargs = dict(db=energy_db, start_date=date(2026, 1, 1), end_date=date(2026, 1, 1))
    assert get_daily(**kwargs, datasource_ids=[]) == ([], 0)
    assert get_daily(**kwargs, datasource_ids=[2]) == (
        [missing_day(2, date(2026, 1, 1))], 1
    )
    assert get_daily(**kwargs, datasource_id=1, datasource_ids=[2]) == ([], 0)
    assert get_daily(**kwargs, datasource_id=3) == ([], 0)
    assert get_daily(**kwargs, datasource_id=4) == ([], 0)
    assert get_daily(**kwargs, datasource_id=999) == ([], 0)
    records, total = get_daily(**kwargs, datasource_id=1)
    assert total == 1
    assert [row.datasource_id for row in records] == [1]


@pytest.fixture
def reporting_db(energy_db):
    # Give the view an explicit result independent of the raw facts to exercise the API routing.
    energy_db.execute(text("CREATE SCHEMA IF NOT EXISTS reporting"))
    energy_db.execute(text("""
        CREATE OR REPLACE VIEW reporting.v_energy_daily AS
        SELECT site_id, datasource_id, date '2026-10-25' AS local_date, kwh AS energy_kwh,
               2 AS observed_hours, 25 AS expected_hours, kwh AS peak_hourly_kwh,
               timestamptz '2026-10-25 00:00Z' AS first_peak_ts, 2 AS peak_hour_count,
               kwh AS latest_hourly_kwh, timestamptz '2026-10-25 01:00Z' AS latest_hour_ts
        FROM (VALUES (1, 1, 0::double precision), (1, 2, 50), (9, 1, 100)) AS v(site_id, datasource_id, kwh)
    """))
    return energy_db


def test_cyprus_hourly_slots_read_permitted_view_rows_and_fill_gaps(client, reporting_db):
    app.dependency_overrides[get_db] = lambda: reporting_db
    app.dependency_overrides[verify_api_key] = lambda: AuthenticatedPrincipal(
        id=1, name="meter user", is_superuser=False, allowed_datasource_ids=frozenset({1}),
    )
    params = {"start_date": "2026-10-24", "end_date": "2026-10-26", "timezone": "Europe/Nicosia",
              "hourly_slots_only": True, "page_size": 2}
    path = "/api/v1/energy/daily"
    first = client.get(path, params=params)
    assert first.status_code == 200 and first.json()["total"] == 3 and first.json()["total_pages"] == 2
    missing, partial = first.json()["data"]
    assert (missing["ts"], missing["energy_kwh"], missing["observed_hours"], missing["expected_hours"],
            missing["quality"], missing["peak_hour_count"]) == ("2026-10-26", None, 0, 24, "missing", 0)
    assert partial == {
        "datasource_id": 1, "ts": "2026-10-25", "energy_kwh": 0.0, "observed_hours": 2, "expected_hours": 25,
        "peak_hourly_kwh": 0.0, "first_peak_ts": "2026-10-25T00:00:00Z", "peak_hour_count": 2,
        "latest_hourly_kwh": 0.0, "latest_hour_ts": "2026-10-25T01:00:00Z",
        "quality": "partial", "coverage_percent": 8.0,
    }
    last, = client.get(path, params={**params, "page": 2}).json()["data"]
    assert last["ts"] == "2026-10-24" and last["energy_kwh"] is None
    assert client.get(path, params={**params, "page": 3}).json()["data"] == []
    assert client.get(path, params={**params, "datasource_id": 2}).status_code == 404


def test_export_scopes_by_site_and_grant_and_matches_daily_json(client, reporting_db):
    app.dependency_overrides[get_db] = lambda: reporting_db
    app.dependency_overrides[verify_api_key] = lambda: AuthenticatedPrincipal(
        id=1, name="meter user", is_superuser=False, allowed_datasource_ids=frozenset({1}),
    )
    dates = {"start_date": "2026-10-24", "end_date": "2026-10-26"}
    path = "/api/v1/energy/daily.csv"
    response = client.get(path, params={"site_id": 1, **dates})
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "private, no-store"
    assert "attachment;" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    json_rows = client.get("/api/v1/energy/daily", params={
        **dates, "timezone": "Europe/Nicosia", "hourly_slots_only": True,
    }).json()["data"]
    assert len(rows) == 3
    for row, expected in zip(rows, json_rows, strict=True):
        assert row == {"site_id": "1", **{k: "" if v is None else str(v) for k, v in expected.items()}}
    assert rows[0]["energy_kwh"] == "" and float(rows[1]["energy_kwh"]) == 0
    assert rows[1]["expected_hours"] == "25" and rows[1]["quality"] == "partial"
    assert client.get(path, params={"site_id": 1, **dates, "datasource_id": 2}).status_code == 404
    other = client.get(path, params={"site_id": 9, **dates})
    assert other.status_code == 200 and other.text.splitlines() == response.text.splitlines()[:1]
    assert client.get(path, params={"site_id": 1, **dates, "end_date": "2027-10-25"}).status_code == 400


def test_cyprus_hourly_slots_preserve_history_for_unassigned_meter(energy_db):
    energy_db.execute(text("UPDATE datasource SET site_id = NULL WHERE id = 1"))
    rows, total = get_daily(energy_db, date(2026, 1, 2), date(2026, 1, 2), datasource_id=1,
                            timezone="Europe/Nicosia", hourly_slots_only=True)
    row, = rows
    # 22:00 and 23:00 UTC on Jan 1 also belong to Jan 2 in Cyprus.
    assert total == 1 and (row.energy_kwh, row.observed_hours, row.expected_hours) == (5, 3, 24)


def test_daily_endpoint_uses_hourly_aggregates(client, auth_headers, energy_db):
    app.dependency_overrides[get_db] = lambda: energy_db
    response = client.get(
        "/api/v1/energy/daily",
        headers=auth_headers,
        params={"start_date": "2026-01-01", "end_date": "2026-01-02", "page_size": 4},
    )
    assert response.status_code == 200
    assert response.json() == {
        "data": [
            {"datasource_id": 1, "ts": "2026-01-02", "energy_kwh": 7.0,
             "peak_hourly_kwh": 3.0, "first_peak_ts": "2026-01-02T12:00:00Z", "peak_hour_count": 1,
             "latest_hourly_kwh": 3.0, "latest_hour_ts": "2026-01-02T12:00:00Z",
             "observed_hours": 1, "expected_hours": 24,
             "quality": "partial", "coverage_percent": 100.0 / 24},
            {"datasource_id": 2, "ts": "2026-01-02", "energy_kwh": None,
             **EMPTY_HOURLY_METRICS,
             "observed_hours": 0, "expected_hours": 24,
             "quality": "missing", "coverage_percent": 0.0},
            {"datasource_id": 1, "ts": "2026-01-01", "energy_kwh": 26.0,
             "peak_hourly_kwh": 1.0, "first_peak_ts": "2026-01-01T00:00:00Z", "peak_hour_count": 24,
             "latest_hourly_kwh": 1.0, "latest_hour_ts": "2026-01-01T23:00:00Z",
             "observed_hours": 24, "expected_hours": 24,
             "quality": "complete", "coverage_percent": 100.0},
            {"datasource_id": 2, "ts": "2026-01-01", "energy_kwh": None,
             **EMPTY_HOURLY_METRICS,
             "observed_hours": 0, "expected_hours": 24,
             "quality": "missing", "coverage_percent": 0.0},
        ],
        "total": 4, "page": 1, "page_size": 4, "total_pages": 1,
    }


@pytest.mark.parametrize("allowed", [[2], []])
def test_daily_endpoint_filters_real_database_by_principal(client, energy_db, allowed):
    app.dependency_overrides[get_db] = lambda: energy_db
    app.dependency_overrides[verify_api_key] = lambda: AuthenticatedPrincipal(
        id=1, name="restricted", is_superuser=False, allowed_datasource_ids=frozenset(allowed)
    )
    response = client.get(
        "/api/v1/energy/daily",
        params={"start_date": "2026-01-01", "end_date": "2026-01-01"},
    )
    assert response.status_code == 200
    assert response.json()["total"] == len(allowed)
    assert [row["datasource_id"] for row in response.json()["data"]] == allowed


def test_daily_query_maximum_range_counts_missing_days(energy_db):
    records, total = get_daily(
        energy_db, date(2024, 1, 1), date(2024, 12, 31), page_size=1
    )
    assert total == 732
    assert records == [missing_day(1, date(2024, 12, 31))]


@pytest.mark.parametrize(("day", "utc_start", "hours", "hourly_kwh"), [
    ("2026-03-29", "2026-03-28 22:00", 23, 0.0),
    ("2026-10-25", "2026-10-24 21:00", 25, 2.0),
])
def test_daily_endpoint_cyprus_clock_changes(client, auth_headers, energy_db, day, utc_start, hours, hourly_kwh):
    app.dependency_overrides[get_db] = lambda: energy_db
    energy_db.execute(text("""
        INSERT INTO fact_energy_hourly
        SELECT 1, CAST(:utc_start AS timestamp) + n * interval '1 hour',
               CASE WHEN n < 0 OR n = :hours THEN 1000 ELSE :hourly_kwh END
        FROM generate_series(-1, :hours) AS n
    """), {"utc_start": utc_start, "hours": hours, "hourly_kwh": hourly_kwh})
    params = {"start_date": day, "end_date": day, "timezone": "Europe/Nicosia"}

    response = client.get("/api/v1/energy/daily", headers=auth_headers, params=params)
    assert response.status_code == 200
    first_hour = datetime.fromisoformat(utc_start)
    last_hour = first_hour + timedelta(hours=hours - 1)
    assert response.json()["data"] == [
        {"datasource_id": 1, "ts": day, "energy_kwh": hours * hourly_kwh,
         "peak_hourly_kwh": hourly_kwh, "first_peak_ts": first_hour.isoformat() + "Z", "peak_hour_count": hours,
         "latest_hourly_kwh": hourly_kwh, "latest_hour_ts": last_hour.isoformat() + "Z",
         "observed_hours": hours, "expected_hours": hours, "quality": "complete", "coverage_percent": 100.0},
        {"datasource_id": 2, "ts": day, "energy_kwh": None,
         **EMPTY_HOURLY_METRICS,
         "observed_hours": 0, "expected_hours": hours, "quality": "missing", "coverage_percent": 0.0},
    ]


def test_repeated_cyprus_hour_can_be_partially_observed(client, auth_headers, energy_db):
    app.dependency_overrides[get_db] = lambda: energy_db
    energy_db.execute(text("""
        INSERT INTO fact_energy_hourly
        SELECT 1, ts, 1 FROM generate_series(
            timestamp '2026-10-24 21:00', timestamp '2026-10-25 21:00', interval '1 hour'
        ) AS ts WHERE ts <> timestamp '2026-10-25 01:00'
    """))
    response = client.get("/api/v1/energy/daily", headers=auth_headers, params={
        "start_date": "2026-10-25", "end_date": "2026-10-25", "datasource_id": 1, "timezone": "Europe/Nicosia"
    })
    assert response.status_code == 200
    assert response.json()["data"] == [{
        "datasource_id": 1, "ts": "2026-10-25", "energy_kwh": 24.0,
        "peak_hourly_kwh": 1.0, "first_peak_ts": "2026-10-24T21:00:00Z", "peak_hour_count": 24,
        "latest_hourly_kwh": 1.0, "latest_hour_ts": "2026-10-25T21:00:00Z",
        "observed_hours": 24, "expected_hours": 25, "quality": "partial", "coverage_percent": 96.0,
    }]


def test_tied_peak_in_repeated_hour_and_latest_zero(client, auth_headers, energy_db):
    app.dependency_overrides[get_db] = lambda: energy_db
    energy_db.execute(text("""
        INSERT INTO fact_energy_hourly VALUES
            (1, '2026-10-25 01:00', 8), (1, '2026-10-25 00:00', 8),
            (1, '2026-10-25 06:00', 0), (1, '2026-10-25 06:30', 30),
            (2, '2026-10-25 07:00', 100)
    """))
    response = client.get("/api/v1/energy/daily", headers=auth_headers, params={
        "start_date": "2026-10-25", "end_date": "2026-10-25", "timezone": "Europe/Nicosia",
    })
    assert response.status_code == 200
    meter, other = response.json()["data"]
    assert meter["peak_hourly_kwh"] == 8
    assert meter["first_peak_ts"] == "2026-10-25T00:00:00Z"
    assert meter["peak_hour_count"] == 2
    assert meter["latest_hourly_kwh"] == 0
    assert meter["latest_hour_ts"] == "2026-10-25T06:00:00Z"
    assert other["peak_hourly_kwh"] == 100


def test_future_hours_are_excluded_from_peak_and_latest(client, auth_headers, energy_db):
    app.dependency_overrides[get_db] = lambda: energy_db
    tomorrow = energy_db.execute(text("""
        INSERT INTO fact_energy_hourly
        VALUES (1, date_trunc('day', CURRENT_TIMESTAMP AT TIME ZONE 'UTC') + interval '1 day', 7)
        RETURNING CAST(ts AS date)
    """)).scalar_one().isoformat()
    response = client.get("/api/v1/energy/daily", headers=auth_headers, params={
        "start_date": tomorrow, "end_date": tomorrow, "datasource_id": 1,
    })
    assert response.status_code == 200
    row, = response.json()["data"]
    assert {key: row[key] for key in EMPTY_HOURLY_METRICS} == EMPTY_HOURLY_METRICS
    response = client.get("/api/v1/energy/daily", headers=auth_headers, params={
        "start_date": tomorrow, "end_date": tomorrow, "datasource_id": 1, "hourly_slots_only": True,
    })
    row, = response.json()["data"]
    assert row["energy_kwh"] is None and row["observed_hours"] == 0 and row["quality"] == "missing"


def test_hourly_slots_summary_excludes_off_hour_readings(client, auth_headers, energy_db):
    app.dependency_overrides[get_db] = lambda: energy_db
    energy_db.execute(text("INSERT INTO fact_energy_hourly VALUES (2, '2026-01-02 01:30', 5)"))
    response = client.get("/api/v1/energy/daily", headers=auth_headers, params={
        "start_date": "2026-01-02", "end_date": "2026-01-02", "hourly_slots_only": True,
    })
    assert response.status_code == 200
    first, second = response.json()["data"]
    assert (first["energy_kwh"], first["observed_hours"]) == (3, 1)
    assert (second["energy_kwh"], second["observed_hours"]) == (None, 0)
