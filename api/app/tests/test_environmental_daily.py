"""Integration tests for daily environmental reporting."""

import pytest
from sqlalchemy import text

from app.auth import AuthenticatedPrincipal, verify_api_key
from app.db.session import get_db
from app.main import app


PATH = "/api/v1/environmental/daily"
PARAMS = {"datasource_id": 1, "start_date": "2025-10-25", "end_date": "2025-10-26"}


@pytest.fixture
def environmental_db(environmental_reporting_db):
    db = environmental_reporting_db
    db.execute(text("""INSERT INTO datasource VALUES
        (1, 1, 'weather', 'offline'), (2, 1, 'weather', 'online'), (3, 1, 'energy', 'online')"""))
    db.execute(text("""
        INSERT INTO environmental_metrics VALUES
            (1, '2025-10-25 21:00Z', 0, 0),
            (1, '2025-10-26 00:15Z', 10, 20),
            (1, '2025-10-26 01:15Z', 30, 80),
            (1, '2025-10-26 01:50Z', 30, 80),
            (1, '2025-10-26 01:45Z', NULL, 40),
            (1, '2025-10-26 02:00Z', 5, NULL),
            (1, '2025-10-26 03:00Z', 15, 101),
            (1, '2025-10-26 04:00Z', NULL, 0),
            (1, '2025-10-26 22:00Z', 50, 100),
            (2, '2025-10-26 03:00Z', 90, 90)
    """))
    return db


def test_daily_means_pair_by_reading_and_keep_missing_days(client, auth_headers, environmental_db):
    app.dependency_overrides[get_db] = lambda: environmental_db
    def page(number):
        response = client.get(PATH, headers=auth_headers, params={**PARAMS, "page_size": 1, "page": number})
        assert response.status_code == 200
        return response.json()

    first = page(1)
    assert first["total"] == first["total_pages"] == 2
    assert first["data"] == [{
        "datasource_id": 1, "ts": "2025-10-26", "avg_temperature": 15,
        "min_temperature": 0, "max_temperature": 30, "latest_temperature": 15, "latest_temperature_ts": "2025-10-26T03:00:00Z",
        "min_humidity": 0, "max_humidity": 101, "latest_humidity": 0, "latest_humidity_ts": "2025-10-26T04:00:00Z",
        "avg_humidity": pytest.approx(321 / 7), "avg_thi": pytest.approx((46.4 + 53.52 + 82.88 * 2) / 4),
        "temperature_sum": 90, "humidity_sum": 321, "thi_sum": pytest.approx(265.68),
        "temperature_count": 6, "temperature_observed_hours": 5, "humidity_count": 7, "humidity_observed_hours": 5,
        "thi_count": 4, "thi_observed_hours": 3, "expected_hours": 25,
    }]
    assert page(2)["data"] == [{
        "datasource_id": 1, "ts": "2025-10-25", "avg_temperature": None,
        "min_temperature": None, "max_temperature": None, "latest_temperature": None, "latest_temperature_ts": None,
        "min_humidity": None, "max_humidity": None, "latest_humidity": None, "latest_humidity_ts": None,
        "avg_humidity": None, "avg_thi": None, "temperature_count": 0, "temperature_observed_hours": 0,
        "temperature_sum": None, "humidity_sum": None, "thi_sum": None,
        "humidity_count": 0, "humidity_observed_hours": 0, "thi_count": 0, "thi_observed_hours": 0, "expected_hours": 24,
    }]
    assert page(3)["data"] == []


def test_spring_day_and_future_observations(client, auth_headers, environmental_db):
    app.dependency_overrides[get_db] = lambda: environmental_db
    environmental_db.execute(text("""
        INSERT INTO environmental_metrics VALUES
            (1, '2025-03-29 22:00Z', 0, NULL), (1, '2025-03-30 21:00Z', 90, 90),
            (1, '2090-01-02 10:00Z', 90, 90)
    """))
    for day, expected, temperature in [("2025-03-30", 23, 0), ("2090-01-02", 24, None)]:
        result = client.get(PATH, headers=auth_headers, params={
            "datasource_id": 1, "start_date": day, "end_date": day,
        }).json()["data"][0]
        assert result["expected_hours"] == expected
        assert result["avg_temperature"] == temperature
        assert result["temperature_sum"] == temperature
        assert result["avg_humidity"] is None and result["avg_thi"] is None
        assert result["humidity_observed_hours"] == result["thi_count"] == 0


def test_period_means_use_sample_counts_and_zero_humidity_covers_an_hour(client, auth_headers, environmental_db):
    app.dependency_overrides[get_db] = lambda: environmental_db
    environmental_db.execute(text("""INSERT INTO environmental_metrics VALUES
        (1, '2025-10-25 12:00Z', 'NaN', 0), (1, '2025-10-25 13:15Z', 0, 'NaN')
    """))
    api = client.get(PATH, headers=auth_headers, params=PARAMS)
    assert api.status_code == 200
    days = api.json()["data"]
    first = days[1]
    assert (first["temperature_sum"], first["temperature_count"], first["temperature_observed_hours"]) == (0, 1, 1)
    assert (first["humidity_sum"], first["humidity_count"], first["humidity_observed_hours"]) == (0, 1, 1)
    assert (first["thi_sum"], first["thi_count"], first["thi_observed_hours"]) == (None, 0, 0)
    assert first["latest_humidity"] == 0 and first["latest_temperature"] == 0
    for metric, mean in [("temperature", 90 / 7), ("humidity", 321 / 8), ("thi", 265.68 / 4)]:
        sums = [r[f"{metric}_sum"] for r in days if r[f"{metric}_count"]]
        assert sum(sums) / sum(r[f"{metric}_count"] for r in days) == pytest.approx(mean)


@pytest.mark.parametrize("source", [3, 999])
def test_other_datasource_types_and_unknown_ids(client, auth_headers, environmental_db, source):
    app.dependency_overrides[get_db] = lambda: environmental_db
    result = client.get(PATH, headers=auth_headers, params={**PARAMS, "datasource_id": source}).json()
    assert result["data"] == [] and result["total"] == 0


def test_restricted_source_is_checked_before_query(client):
    app.dependency_overrides[verify_api_key] = lambda: AuthenticatedPrincipal(
        id=1, name="restricted", is_superuser=False, allowed_datasource_ids=frozenset({2})
    )
    assert client.get(PATH, params=PARAMS).status_code == 404


@pytest.mark.parametrize("changes,status", [
    ({"end_date": "2025-10-24"}, 400), ({"end_date": "2026-10-26"}, 400), ({"page": 0}, 422),
])
def test_invalid_daily_request(client, auth_headers, changes, status):
    assert client.get(PATH, headers=auth_headers, params={**PARAMS, **changes}).status_code == status
