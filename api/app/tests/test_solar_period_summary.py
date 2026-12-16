"""Factory solar reporting uses independent totals, paired readings and balanced breakdowns."""

from datetime import date
import os

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.auth import AuthenticatedPrincipal, verify_api_key
from app.db.session import get_db
from app.main import app
from shared import FactSolarDaily


PATH = "/api/v1/solar/period-summary"
PARAMS = {"site_id": 1, "datasource_id": 124, "start_date": "2026-11-01", "end_date": "2026-11-02"}


@pytest.fixture
def solar_db():
    url = os.environ.get("API_TEST_DATABASE_URL")
    if not url:
        pytest.skip("API_TEST_DATABASE_URL is required for PostgreSQL query tests")
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.execute(text("CREATE TEMP TABLE datasource (id integer PRIMARY KEY, site_id integer, data_type text)"))
        conn.execute(text("""
            CREATE TEMP TABLE fact_solar_daily (
                datasource_id integer, ts date, pv_yield_kwh float8, self_use_power_kwh float8,
                ongrid_power_kwh float8, buy_power_kwh float8, use_power_kwh float8,
                UNIQUE (datasource_id, ts)
            )
        """))
        conn.execute(text("INSERT INTO datasource VALUES (124, 1, 'solar'), (125, 1, 'pv'), (126, 2, 'solar'), (127, 1, 'weather')"))
        conn.execute(text("""
            INSERT INTO fact_solar_daily VALUES
                (124, '2026-11-01', 50, 40, 10, 5, 45),
                (124, '2026-11-02', 20.01, 10, 10, 90, 100),
                (124, '2026-11-03', 50, 40, NULL, 60, 100),
                (124, '2026-11-04', NULL, 60, 0, 240, 300),
                (124, '2026-11-05', 0, 0, 0, 0, 0),
                (124, '2026-11-06', 50, 40, 0, 60, 100),
                (124, '2026-11-07', 5, 10, -5, 10, 20),
                (124, '2026-11-08', 10, 0, 10, 10, 10),
                (124, '2026-11-09', NULL, NULL, NULL, NULL, NULL),
                (124, '2026-11-10', 'NaN', 'Infinity', 0, '-Infinity', 0),
                (126, '2026-11-01', 999, 999, 0, 0, 999)
        """))
        with Session(bind=conn) as session:
            app.dependency_overrides[get_db] = lambda: session
            yield session
        conn.rollback()
    engine.dispose()


def test_period_summary_totals_pairs_and_balance(client, auth_headers, solar_db):
    response = client.get(PATH, params=PARAMS, headers=auth_headers)
    assert response.status_code == 200
    report = response.json()
    assert {key: report[key] for key in PARAMS} == PARAMS
    assert report["expected_days"] == 2
    assert report["same_reading_days"] is True
    for field, total in (("pv_yield_kwh", 70.01), ("self_use_power_kwh", 50), ("ongrid_power_kwh", 20),
                         ("buy_power_kwh", 95), ("use_power_kwh", 145)):
        assert report["totals"][field] == {"total_kwh": pytest.approx(total), "observed_days": 2}
    assert report["pv_self_consumption"] == {
        "onsite_kwh": 50, "basis_kwh": pytest.approx(70.01), "paired_days": 2, "percent": pytest.approx(5000 / 70.01),
    }
    assert report["solar_share_of_demand"]["percent"] == pytest.approx(5000 / 145)
    assert report["balanced_generation_onsite_pct"] == pytest.approx(5000 / 70)
    assert report["balanced_demand_onsite_pct"] == pytest.approx(5000 / 145)


def test_period_summary_different_dates_with_the_same_count(client, auth_headers, solar_db):
    params = {**PARAMS, "start_date": "2026-11-03", "end_date": "2026-11-04"}
    report = client.get(PATH, params=params, headers=auth_headers).json()
    assert report["expected_days"] == 2 and report["same_reading_days"] is False
    assert report["totals"]["pv_yield_kwh"] == {"observed_days": 1, "total_kwh": 50}
    assert report["totals"]["ongrid_power_kwh"] == {"observed_days": 1, "total_kwh": 0}
    assert report["pv_self_consumption"] == {"onsite_kwh": 40, "basis_kwh": 50, "paired_days": 1, "percent": 80}
    assert report["solar_share_of_demand"] == {"onsite_kwh": 100, "basis_kwh": 400, "paired_days": 2, "percent": 25}
    assert report["balanced_generation_onsite_pct"] is None
    assert report["balanced_demand_onsite_pct"] == 25


@pytest.mark.parametrize("day,total,observed,pair_count,share,balance", [
    (5, 0, 1, 1, None, None), (6, 50, 1, 1, 80, None), (7, 5, 1, 0, None, None),
    (8, 10, 1, 1, 0, 0), (9, None, 0, 0, None, None), (10, None, 0, 0, None, None),
])
def test_period_summary_distinguishes_zero_missing_and_invalid(client, auth_headers, solar_db, day, total,
                                                              observed, pair_count, share, balance):
    selected = date(2026, 11, day).isoformat()
    report = client.get(PATH, params={**PARAMS, "start_date": selected, "end_date": selected}, headers=auth_headers).json()
    assert report["totals"]["pv_yield_kwh"] == {"total_kwh": total, "observed_days": observed}
    assert report["pv_self_consumption"]["paired_days"] == pair_count
    assert report["pv_self_consumption"]["percent"] == share
    assert report["balanced_generation_onsite_pct"] == balance


def test_empty_source_and_scoped_access(client, solar_db):
    app.dependency_overrides[verify_api_key] = lambda: AuthenticatedPrincipal(
        id=1, name="limited", is_superuser=False, allowed_datasource_ids=frozenset({125, 126, 127}),
    )
    report = client.get(PATH, params={**PARAMS, "datasource_id": 125}).json()
    assert report["expected_days"] == 2 and report["same_reading_days"] is True
    assert all(value == {"total_kwh": None, "observed_days": 0} for value in report["totals"].values())
    assert report["pv_self_consumption"] == {"onsite_kwh": None, "basis_kwh": None, "paired_days": 0, "percent": None}
    for source in (124, 126, 127):
        assert client.get(PATH, params={**PARAMS, "datasource_id": source}).status_code == 404


@pytest.mark.parametrize("changes,status", [
    ({"end_date": "2026-10-31"}, 400), ({"end_date": "2027-11-02"}, 400),
    ({"site_id": 0}, 422), ({"datasource_id": 0}, 422),
])
def test_period_summary_validates_range_and_ids(client, auth_headers, changes, status):
    assert client.get(PATH, params={**PARAMS, **changes}, headers=auth_headers).status_code == status


def test_daily_grid_exchange_requires_both_values_and_preserves_sign(solar_db):
    exchange = select(FactSolarDaily.net_grid_exchange_kwh).where(
        FactSolarDaily.datasource_id == 124, FactSolarDaily.ts <= date(2026, 11, 5),
    ).order_by(FactSolarDaily.ts)
    assert solar_db.scalars(exchange).all() == [-5, 80, None, 240, 0]
