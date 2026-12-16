"""Selected-period milk yield, estimated herd production and independent day counts."""

import pytest

from app.auth import AuthenticatedPrincipal, verify_api_key
from app.main import app


PATH = "/api/v1/dairy/period-summary"
PARAMS = {"site_id": 1, "datasource_id": 73, "start_date": "2024-02-01", "end_date": "2024-02-29"}


@pytest.mark.parametrize("start,end,source,average,herd,observed_days,herd_days,expected_days", [
    ("2024-02-01", "2024-02-29", 73, 16.25, 4050, 4, 3, 29),
    ("2024-02-29", "2024-03-15", 73, 20, 4000, 2, 2, 16),
    ("2024-03-15", "2024-03-15", 73, 0, 0, 1, 1, 1),
    ("2024-01-01", "2024-01-02", 73, 15, None, 1, 0, 2),
    ("2024-01-02", "2024-01-03", 73, None, None, 0, 0, 2),
    ("2024-02-01", "2024-02-29", 74, None, None, 0, 0, 29),
])
def test_period_summary(client, milk_yield_db, start, end, source, average, herd, observed_days, herd_days, expected_days):
    app.dependency_overrides[verify_api_key] = lambda: AuthenticatedPrincipal(
        id=1, name="limited", is_superuser=False, allowed_datasource_ids=frozenset({source}),
    )
    params = {**PARAMS, "start_date": start, "end_date": end, "datasource_id": source}
    response = client.get(PATH, params=params)
    assert response.status_code == 200
    assert response.json() == {
        **params, "average_kg_per_cow": average, "estimated_herd_kg": herd,
        "observed_days": observed_days, "herd_days": herd_days, "expected_days": expected_days,
    }


@pytest.mark.parametrize("source", [75, 116, 999])
def test_period_summary_requires_dairy_source_in_site(client, auth_headers, milk_yield_db, source):
    assert client.get(PATH, headers=auth_headers, params={**PARAMS, "datasource_id": source}).status_code == 404


def test_period_summary_checks_grant_before_query(client):
    app.dependency_overrides[verify_api_key] = lambda: AuthenticatedPrincipal(
        id=1, name="limited", is_superuser=False, allowed_datasource_ids=frozenset({74}),
    )
    assert client.get(PATH, params=PARAMS).status_code == 404


@pytest.mark.parametrize("changes,status", [
    ({"end_date": "2024-01-31"}, 400), ({"end_date": "2025-02-01"}, 400),
    ({"site_id": 0}, 422), ({"datasource_id": 0}, 422),
])
def test_period_summary_validates_request(client, auth_headers, changes, status):
    assert client.get(PATH, headers=auth_headers, params={**PARAMS, **changes}).status_code == status
