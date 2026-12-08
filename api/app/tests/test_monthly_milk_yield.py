"""PostgreSQL coverage for the rolling twelve calendar months of milk production."""

import pytest

from app.auth import AuthenticatedPrincipal, verify_api_key
from app.main import app


PATH = "/api/v1/dairy/monthly-yield"
PARAMS = {"site_id": 1, "datasource_id": 73, "end_date": "2024-03-15"}


def test_monthly_yield_calendar_and_separate_coverage(client, auth_headers, milk_yield_db):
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


def test_monthly_yield_for_dairy_source_without_records(client, auth_headers, milk_yield_db):
    response = client.get(PATH, headers=auth_headers, params={**PARAMS, "datasource_id": 74})
    assert response.status_code == 200
    months = response.json()
    assert len(months) == 12 and months[-1]["expected_days"] == 15
    assert all(m["average_kg_per_cow"] is None and m["estimated_herd_kg"] is None
               and m["observed_days"] == m["herd_days"] == 0 for m in months)


@pytest.mark.parametrize("source", [75, 116, 999])
def test_source_must_belong_to_site_and_be_dairy(client, auth_headers, milk_yield_db, source):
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
