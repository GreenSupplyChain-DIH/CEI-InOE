"""Daily source totals must never be treated as hourly readings."""
from unittest.mock import Mock

from connectors import FileConnector, TagoConnector
from models import SourceType


def test_tago_rejects_daily_variable_before_lookup(monkeypatch):
    connector = TagoConnector("energy", {})
    lookup = Mock()
    monkeypatch.setattr(connector, "_get_datasource", lookup)
    assert connector.fetch("meter:diffday") is None
    lookup.assert_not_called()


def test_only_hourly_files_get_an_energy_mapping(tmp_path):
    connector = FileConnector("energy", {})
    path = tmp_path / "meter.csv"
    path.write_text("Date and Time,Daily\n2025-01-01,50\n")
    assert not connector._detect_hints(str(path), SourceType.CSV).get("mapping")

    path.write_text("Date and Time,Hourly\n2025-01-01 10:00,2\n")
    hints = connector._detect_hints(str(path), SourceType.CSV)
    assert hints["mapping"].endswith("/energy_hourly.yaml")
    assert hints["granularity"] == "hourly"
