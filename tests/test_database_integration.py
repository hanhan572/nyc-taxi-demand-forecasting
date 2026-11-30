"""Real PostgreSQL checks, opt-in with TAXI_TEST_DATABASE_URL.

This suite TRUNCATES the four tables only in a database named taxi_loader_test.
It never falls back to DATABASE_URL or a developer's normal database.
"""

from contextlib import closing
from datetime import datetime
import os

import polars as pl
import psycopg2
from psycopg2.extensions import parse_dsn
import pytest

from src.database import load_data as loader


@pytest.fixture
def database(monkeypatch):
    dsn = os.environ.get("TAXI_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set TAXI_TEST_DATABASE_URL to a dedicated taxi_loader_test database")
    if parse_dsn(dsn).get("dbname") != "taxi_loader_test":
        pytest.fail("Safety guard: integration database must be named taxi_loader_test")
    monkeypatch.setenv("DATABASE_URL", dsn)
    with closing(psycopg2.connect(dsn)) as connection:
        loader.initialize_schema(connection)
        with connection:
            with connection.cursor() as cursor:
                cursor.execute("TRUNCATE public.model_forecasts, public.model_metrics, public.hourly_demand, public.taxi_zones")
    return dsn


@pytest.fixture
def files(tmp_path):
    zones_path, demand_path = tmp_path / "zones.csv", tmp_path / "hourly.parquet"
    pl.DataFrame({"LocationID": [1, 2], "Borough": ["Manhattan", "Queens"],
                  "Zone": ["O'Brien, \"Central\"\nEast", "Second zone"],
                  "service_zone": ["Yellow", None]}).write_csv(zones_path)
    pl.DataFrame({"location_id": [1, 2, 1],
                  "hour": [datetime(2025, 1, 3, 8), datetime(2025, 1, 3, 8), datetime(2025, 2, 1, 9)],
                  "pickup_count": [10, 0, 20]}).write_parquet(demand_path)
    return demand_path, zones_path


def query(dsn, statement):
    with closing(psycopg2.connect(dsn)) as connection:
        with connection.cursor() as cursor:
            cursor.execute(statement)
            return cursor.fetchall()


def test_load_replay_and_lossless_csv_text(database, files):
    first = loader.load_data(*files, init_schema=True)
    replay = loader.load_data(*files, init_schema=True)
    assert first["demand_inserted_or_updated"] == 3
    assert replay["demand_inserted_or_updated"] == 0
    assert replay["zones_inserted_or_updated"] == 0
    assert replay["database_demand_rows"] == 3
    assert replay["verified_input_pickups"] == 30
    assert query(database, "SELECT zone FROM taxi_zones WHERE location_id = 1")[0][0] == "O'Brien, \"Central\"\nEast"
    assert query(database, "SELECT service_zone FROM taxi_zones WHERE location_id = 2") == [(None,)]


def test_upsert_replaces_count_and_preserves_other_month(database, files):
    loader.load_data(*files)
    pl.read_parquet(files[0]).head(1).with_columns(pl.lit(7).alias("pickup_count")).write_parquet(files[0])
    result = loader.load_data(*files)
    assert result["demand_inserted_or_updated"] == 1
    assert result["verified_input_rows"] == 1
    assert result["database_demand_rows"] == 3
    assert result["database_total_pickups"] == 27  # replaced 10 with 7, not 10 + 7


def test_invalid_batch_cannot_change_either_table(database, files):
    loader.load_data(*files)
    pl.read_csv(files[1]).with_columns(pl.lit("Changed").alias("Zone")).write_csv(files[1])
    pl.read_parquet(files[0]).with_columns(pl.lit(-1).alias("pickup_count")).write_parquet(files[0])
    with pytest.raises(ValueError, match="pickup_count"):
        loader.load_data(*files)
    assert query(database, "SELECT SUM(pickup_count) FROM hourly_demand") == [(30,)]
    assert query(database, "SELECT COUNT(*) FROM taxi_zones WHERE zone = 'Changed'") == [(0,)]


def test_verification_failure_rolls_back_both_tables(database, files, monkeypatch):
    loader.load_data(*files)
    pl.read_csv(files[1]).with_columns(pl.lit("Changed").alias("Zone")).write_csv(files[1])
    pl.read_parquet(files[0]).with_columns(pl.lit(99).alias("pickup_count")).write_parquet(files[0])
    def fail_verification(*args):
        raise RuntimeError("Simulated reconciliation failure")
    monkeypatch.setattr(loader, "_verify_batch", fail_verification)
    with pytest.raises(RuntimeError, match="reconciliation"):
        loader.load_data(*files)
    assert query(database, "SELECT SUM(pickup_count) FROM hourly_demand") == [(30,)]
    assert query(database, "SELECT COUNT(*) FROM taxi_zones WHERE zone = 'Changed'") == [(0,)]


def test_bigint_sum_does_not_overflow(database, files):
    pl.read_parquet(files[0]).with_columns(pl.lit(2**63 - 1, dtype=pl.Int64).alias("pickup_count")).write_parquet(files[0])
    result = loader.load_data(*files)
    assert result["verified_input_pickups"] == 3 * (2**63 - 1)


def test_all_six_analyses_match_fixture(database, files):
    loader.load_data(*files)
    statements = [part.strip() for part in (loader.ROOT / "sql/queries.sql").read_text().split(";") if part.strip()]
    assert len(statements) == 6
    results = [query(database, statement) for statement in statements]
    assert results[0][0][0] == 1  # highest-demand zone
    assert [(row[0], int(row[1])) for row in results[1]] == [(8, 10), (9, 20)]
    assert results[2][0][0] == "Manhattan"
    assert {row[0]: int(row[3]) for row in results[3]} == {"weekday": 10, "weekend": 20}
    assert int(results[4][0][1]) == 20  # highest-demand citywide hour
    assert [int(row[1]) for row in results[5]] == [10, 20]  # Jan, Feb
