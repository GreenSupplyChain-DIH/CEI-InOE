"""Verify that truck deliveries are enabled only at the configured site."""

import pytest

from app.config import Settings, settings


PAGES = ["/truck-deliveries", "/truck-delivery-form", "/truck-delivery-upload", "/truck-delivery-search"]
ROUTES = [
    ("GET", "/api/v1/truck-deliveries/"),
    ("GET", "/api/v1/truck-deliveries/summary/monthly"),
    ("GET", "/api/v1/truck-deliveries/1"),
    ("POST", "/api/v1/truck-deliveries/"),
    ("POST", "/api/v1/truck-deliveries/upload"),
    ("POST", "/api/v1/truck-deliveries/receipts"),
    ("PATCH", "/api/v1/truck-deliveries/1"),
    ("DELETE", "/api/v1/truck-deliveries/1"),
    ("DELETE", "/api/v1/truck-deliveries/receipts/example"),
]


@pytest.mark.parametrize("site", ["", "blue_farm", "lk_farm", "other"])
def test_other_sites_hide_pages_and_api(client, monkeypatch, site, auth_headers):
    monkeypatch.setattr(settings, "active_site", site)
    for path in PAGES:
        assert client.get(path).status_code == 404
    for method, path in ROUTES:
        assert client.request(method, path, headers=auth_headers).status_code == 404


def test_charalambides_pages_do_not_ask_for_key(client):
    main = client.get("/truck-deliveries")
    assert main.status_code == 200
    for path in PAGES:
        response = client.get(path)
        assert response.status_code == 200
        assert response.text == main.text
        assert "apiKey" not in response.text
        assert "X-API-Key" not in response.text
        for control in ('id="uploadForm"', 'id="receiptForm"', 'id="removeForm"',
                        'id="farm"', 'id="btnPdf"', 'id="editModal"'):
            assert control in response.text


def test_site_is_read_from_environment_and_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ACTIVE_SITE", raising=False)
    assert Settings(_env_file=None).active_site == ""
    monkeypatch.setenv("ACTIVE_SITE", "charalambides")
    assert Settings(_env_file=None).active_site == "charalambides"


def test_other_data_routes_still_require_api_key(client):
    assert client.get("/api/v1/energy/stats").status_code in (401, 403)
    assert client.get("/api/v1/principals").status_code in (401, 403)
