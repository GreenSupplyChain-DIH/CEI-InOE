"""PostgreSQL coverage for the rolling twelve calendar months of milk production."""

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.auth import AuthenticatedPrincipal, verify_api_key
from app.db.session import get_db
from app.main import app


PATH = "/api/v1/dairy/monthly-yield"
PARAMS = {"site_id": 1, "datasource_id": 73, "end_date": "2024-03-15"}


@pytest.fixture
def monthly_db():
    url = os.environ.get("API_TEST_DATABASE_URL")
    if not url:
        pytest.skip("API_TEST_DATABASE_URL is required for PostgreSQL query tests")
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.execute(text("CREATE TEMP TABLE datasource (id integer PRIMARY KEY, site_id integer, data_type text)"))
        conn.execute(text("""
            CREATE TEMP TABLE dairy_production (
                datasource_id integer, production_date date, day_production_per_cow_kg numeric(10,2),
                number_of_animals integer, UNIQUE (datasource_id, production_date)
            )
        """))
        conn.execute(text("INSERT INTO datasource VALUES (73, 1, 'milk'), (74, 1, 'dairy'), (75, 2, 'milk'), (116, 1, 'weather')"))
        conn.execute(text("""
            INSERT INTO dairy_production VALUES
                (73, '2023-03-31', 99, 500), (73, '2023-04-01', 0.1, 3),
                (73, '2024-01-01', 15, NULL), (73, '2024-01-02', 'NaN', 100),
                (73, '2024-02-01', 0, 100), (73, '2024-02-02', NULL, 200),
                (73, '2024-02-03', 20, NULL), (73, '2024-02-04', 5, 10), (73, '2024-02-29', 40, 100),
                (73, '2024-03-15', 0, 400), (73, '2024-03-16', 99, 500), (75, '2024-03-15', 99, 500)
        """))
        with Session(bind=conn) as session:
            app.dependency_overrides[get_db] = lambda: session
            yield session
        conn.rollback()
    engine.dispose()


def test_monthly_yield_calendar_and_separate_coverage(client, auth_headers, monthly_db):
    response = client.get(PATH, headers=auth_headers, params=PARAMS)
    assert response.status_code == 200
    months = response.json()
    assert [m["month"] for m in months] == [
        *(f"2023-{month:02d}-01" for month in range(4, 13)), "2024-01-01", "2024-02-01", "2024-03-01",
    ]
    assert [(m["average_kg_per_cow"], m["observed_days"], m["estimated_herd_kg"], m["herd_days"], m["expected_days"])
            for m in (months[0], months[1], *months[-3:])] == [
        (0.1, 1, 0.3, 1, 30), (None, 0, None, 0, 31), (15, 1, None, 0, 31),
        (16.25, 4, 4050, 3, 29), (0, 1, 0, 1, 15),
    ]


def test_monthly_yield_for_dairy_source_without_records(client, auth_headers, monthly_db):
    response = client.get(PATH, headers=auth_headers, params={**PARAMS, "datasource_id": 74})
    assert response.status_code == 200
    months = response.json()
    assert len(months) == 12 and months[-1]["expected_days"] == 15
    assert all(m["average_kg_per_cow"] is None and m["estimated_herd_kg"] is None
               and m["observed_days"] == m["herd_days"] == 0 for m in months)


@pytest.mark.parametrize("source", [75, 116, 999])
def test_source_must_belong_to_site_and_be_dairy(client, auth_headers, monthly_db, source):
    assert client.get(PATH, headers=auth_headers, params={**PARAMS, "datasource_id": source}).status_code == 404


def test_monthly_source_grant_checked_before_query(client):
    app.dependency_overrides[verify_api_key] = lambda: AuthenticatedPrincipal(
        id=1, name="limited", is_superuser=False, allowed_datasource_ids=frozenset({74}),
    )
    assert client.get(PATH, params=PARAMS).status_code == 404


@pytest.mark.parametrize("changes", [
    {"end_date": "0001-01-01"}, {"end_date": "9999-12-31"}, {"site_id": 0}, {"datasource_id": 0},
])
def test_monthly_yield_validates_request(client, auth_headers, changes):
    assert client.get(PATH, headers=auth_headers, params={**PARAMS, **changes}).status_code == 422
