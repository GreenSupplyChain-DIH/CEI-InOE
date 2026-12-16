"""Test fixtures for the API package."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Iterator

import pytest
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session


REPO_ROOT = Path(__file__).resolve().parents[3]
API_ROOT = REPO_ROOT / "api"
SHARED_SRC = REPO_ROOT / "shared" / "src"

for path in (API_ROOT, SHARED_SRC):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from app.config import settings  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app  # noqa: E402


class DummyDB:
    """Sentinel object used to prove route handlers receive the dependency."""


@pytest.fixture
def db() -> DummyDB:
    return DummyDB()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, db: DummyDB) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "api_key", "test-api-key")
    monkeypatch.setattr(settings, "active_site", "charalambides")

    def override_get_db() -> Iterator[DummyDB]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"X-API-Key": "test-api-key"}


@pytest.fixture
def environmental_reporting_db():
    url = os.environ.get("API_TEST_DATABASE_URL")
    if not url:
        pytest.skip("API_TEST_DATABASE_URL is required for PostgreSQL query tests")
    migrations_root = next(p / "alembic" for p in Path(__file__).resolve().parents if (p / "alembic.ini").is_file())
    scripts = ScriptDirectory(str(migrations_root))
    engine = create_engine(url)
    with engine.connect() as conn:
        # Schema-qualified views need regular source tables. Roll all fixture DDL back together.
        conn.execute(text("CREATE SCHEMA env_daily_test"))
        conn.execute(text("SET LOCAL search_path TO env_daily_test, public"))
        conn.execute(text("CREATE TABLE datasource (id integer PRIMARY KEY, site_id integer, data_type text, status text)"))
        conn.execute(text("""CREATE TABLE environmental_metrics (
            datasource_id integer, timestamp timestamptz, temperature numeric(6,2), humidity numeric(6,2)
        )"""))
        conn.execute(text("CREATE SCHEMA IF NOT EXISTS reporting"))
        hourly = scripts.get_revision("4d9f6a83c712").module.ENV_THI_HOURLY_QUERY
        daily = scripts.get_revision("5e49a21bd063").module.ENV_DAILY_QUERY
        conn.execute(text(f"CREATE OR REPLACE VIEW reporting.v_env_thi_hourly AS {hourly}"))
        conn.execute(text(f"CREATE OR REPLACE VIEW reporting.v_env_daily AS {daily}"))
        with Session(bind=conn) as session:
            yield session
        conn.rollback()
    engine.dispose()


@pytest.fixture
def milk_yield_db():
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
