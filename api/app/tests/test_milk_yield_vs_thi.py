"""Integration tests for same-day milk yield and THI pairs."""

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.auth import AuthenticatedPrincipal, verify_api_key
from app.db.session import get_db
from app.main import app


PATH = "/api/v1/dairy/yield-vs-thi"
PARAMS = {
    "site_id": 1, "dairy_datasource_id": 73, "environmental_datasource_id": 116,
    "start_date": "2025-10-25", "end_date": "2025-10-31",
}


@pytest.fixture
def report_db():
    url = os.environ.get("API_TEST_DATABASE_URL")
    if not url:
        pytest.skip("API_TEST_DATABASE_URL is required for PostgreSQL query tests")
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.execute(text("CREATE TEMP TABLE datasource (id integer, site_id integer, data_type text)"))
        conn.execute(text("""
            CREATE TEMP TABLE dairy_production (
                datasource_id integer, production_date date, day_production_per_cow_kg numeric
            )
        """))
        conn.execute(text("""
            CREATE TEMP TABLE environmental_metrics (
                datasource_id integer, timestamp timestamptz, temperature numeric, humidity numeric
            )
        """))
        conn.execute(text("""
            INSERT INTO datasource VALUES
                (73, 1, 'milk'), (116, 1, 'environmental'), (74, 2, 'dairy'), (117, 2, 'weather')
        """))
        conn.execute(text("""
            INSERT INTO dairy_production VALUES
                (73, '2025-10-25', 20), (73, '2025-10-26', 10), (73, '2025-10-27', 0),
                (73, '2025-10-28', NULL), (73, '2025-10-29', 5), (73, '2025-10-30', 'NaN'),
                (74, '2025-10-31', 99)
        """))
        conn.execute(text("""
            INSERT INTO environmental_metrics VALUES
                (116, '2025-10-24 21:00Z', 0, 0), (116, '2025-10-26 00:00Z', 10, 0),
                (116, '2025-10-26 01:00Z', 30, 0), (116, '2025-10-26 22:00Z', 40, 0),
                (116, '2025-10-28 07:00Z', 10, 50), (116, '2025-10-29 07:00Z', 15, NULL),
                (116, '2025-10-30 07:00Z', 16, 50), (116, '2025-10-31 07:00Z', 17, 50),
                (117, '2025-10-29 07:00Z', 90, 90)
        """))
        with Session(bind=conn) as session:
            app.dependency_overrides[get_db] = lambda: session
            yield session
        conn.rollback()
    engine.dispose()


def test_pairs_use_the_same_cyprus_day_and_keep_zero(client, auth_headers, report_db):
    response = client.get(PATH, headers=auth_headers, params=PARAMS)
    assert response.status_code == 200
    report = response.json()
    assert report["paired_days"] == report["partial_thi_days"] == 3
    assert report["expected_days"] == 7
    assert report["r"] == pytest.approx(-1)
    assert [(p["ts"], p["day_production_per_cow_kg"], p["avg_thi"], p["thi_observed_hours"], p["expected_hours"])
            for p in report["points"]] == [
        ("2025-10-25", 20, 46.4, 1, 24),
        ("2025-10-26", 10, 62.4, 2, 25),
        ("2025-10-27", 0, 78.4, 1, 24),
    ]


def test_undefined_correlations_and_missing_pairs(client, auth_headers, report_db):
    def report(**changes):
        response = client.get(PATH, headers=auth_headers, params={**PARAMS, **changes})
        assert response.status_code == 200
        return response.json()

    two = report(end_date="2025-10-26")
    assert two["paired_days"] == two["expected_days"] == 2 and two["r"] is None
    assert report(start_date="2025-10-28") == {
        "points": [], "paired_days": 0, "partial_thi_days": 0, "expected_days": 4, "r": None,
    }
    report_db.execute(text("UPDATE dairy_production SET day_production_per_cow_kg = 10"))
    constant = report(end_date="2025-10-27")
    assert constant["paired_days"] == 3 and constant["r"] is None


@pytest.mark.parametrize("changes", [
    {"dairy_datasource_id": 74}, {"environmental_datasource_id": 117},
    {"dairy_datasource_id": 116}, {"environmental_datasource_id": 73},
    {"dairy_datasource_id": 999}, {"environmental_datasource_id": 999},
])
def test_sources_must_match_site_and_type(client, auth_headers, report_db, changes):
    assert client.get(PATH, headers=auth_headers, params={**PARAMS, **changes}).status_code == 404


@pytest.mark.parametrize("allowed_id", [73, 116])
def test_access_to_both_sources_is_required_before_query(client, allowed_id):
    app.dependency_overrides[verify_api_key] = lambda: AuthenticatedPrincipal(
        id=1, name="restricted", is_superuser=False, allowed_datasource_ids=frozenset({allowed_id}),
    )
    assert client.get(PATH, params=PARAMS).status_code == 404


@pytest.mark.parametrize("changes,status", [
    ({"end_date": "2025-10-24"}, 400), ({"end_date": "2026-10-26"}, 400),
    ({"environmental_datasource_id": 0}, 422),
])
def test_invalid_report_request(client, auth_headers, changes, status):
    assert client.get(PATH, headers=auth_headers, params={**PARAMS, **changes}).status_code == status
