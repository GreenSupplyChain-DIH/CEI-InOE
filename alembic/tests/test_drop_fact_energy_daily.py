"""Check the legacy table guard and rollback without touching application tables."""
import os
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError


def test_drop_only_empty_daily_table(monkeypatch):
    url = os.environ.get("API_TEST_DATABASE_URL")
    if not url:
        pytest.skip("API_TEST_DATABASE_URL is required for PostgreSQL migration tests")
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1]))
    migration = scripts.get_revision("9b6a2c83f105").module
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.execute(text("CREATE SCHEMA energy_drop_test"))
        conn.execute(text("SET LOCAL search_path TO energy_drop_test"))
        conn.execute(text("CREATE TABLE datasource (id integer PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE ingest_batch (batch_id uuid PRIMARY KEY)"))
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(conn)))
        migration.downgrade()
        migration.upgrade()
        assert conn.scalar(text("SELECT to_regclass('fact_energy_daily')")) is None

        migration.downgrade()
        conn.execute(text("""
            INSERT INTO fact_energy_daily (ts, energy_kwh, source_type)
            VALUES ('2025-01-01', 0, 'csv')
        """))
        with pytest.raises(DBAPIError, match="fact_energy_daily is not empty"), conn.begin_nested():
            migration.upgrade()
        assert conn.scalar(text("SELECT energy_kwh FROM fact_energy_daily")) == 0
    engine.dispose()
