"""Offline validation tests; no PostgreSQL, API keys, or downloaded data needed."""

from datetime import datetime

import polars as pl
import psycopg2
import pytest

from src.database import load_data as loader


@pytest.fixture
def raw_zones():
    return pl.DataFrame({"LocationID": [1, 2], "Borough": [" Manhattan ", "Queens"],
                         "Zone": ["First zone", "Second zone"], "service_zone": ["Yellow", None]})


@pytest.fixture
def demand():
    return pl.DataFrame({"location_id": [1, 2],
                         "hour": [datetime(2025, 1, 1, 8), datetime(2025, 1, 1, 8)],
                         "pickup_count": [10, 0]})


def test_valid_input_normalizes_lookup_without_filling_missing_hours(raw_zones, demand):
    zones = loader.validate_zones(raw_zones)
    result = loader.validate_demand(demand.with_columns(pl.col("pickup_count").cast(pl.UInt32)), zones)
    assert zones["borough"].to_list() == ["Manhattan", "Queens"]
    assert result.height == 2
    assert result["pickup_count"].to_list() == [10, 0]
    assert result.schema["pickup_count"] == pl.Int64


@pytest.mark.parametrize("change, message", [
    (lambda df: df.head(0), "empty"),
    (lambda df: df.drop("pickup_count"), "missing columns"),
    (lambda df: pl.concat([df, df.head(1)]), "duplicate"),
    (lambda df: df.with_columns(pl.lit(-1).alias("pickup_count")), "pickup_count"),
    (lambda df: df.with_columns(pl.lit(None, dtype=pl.Int64).alias("pickup_count")), "pickup_count"),
    (lambda df: df.with_columns(pl.col("pickup_count").cast(pl.Float64)), "integer type"),
    (lambda df: df.with_columns(pl.lit(2**63, dtype=pl.UInt64).alias("pickup_count")), "pickup_count"),
    (lambda df: df.with_columns(pl.lit(0).alias("location_id")), "location_id"),
    (lambda df: df.with_columns(pl.lit(2**31).alias("location_id")), "location_id"),
    (lambda df: df.head(1).with_columns(pl.lit(99).alias("location_id")), "absent"),
    (lambda df: df.with_columns(pl.col("hour").cast(pl.String)), "Datetime"),
    (lambda df: df.with_columns(pl.col("hour").dt.replace_time_zone("UTC")), "timezone-naive"),
    (lambda df: df.with_columns(pl.col("hour") + pl.duration(minutes=1)), "hour boundary"),
    (lambda df: df.with_columns(pl.col("hour") + pl.duration(microseconds=1)), "hour boundary"),
    (lambda df: df.with_columns(pl.lit(None, dtype=pl.Datetime).alias("hour")), "null"),
])
def test_invalid_demand_is_rejected(raw_zones, demand, change, message):
    with pytest.raises(ValueError, match=message):
        loader.validate_demand(change(demand), loader.validate_zones(raw_zones))


@pytest.mark.parametrize("change, message", [
    (lambda df: df.head(0), "empty"),
    (lambda df: df.drop("Zone"), "missing columns"),
    (lambda df: pl.concat([df, df.head(1)]), "duplicate"),
    (lambda df: df.with_columns(pl.lit(-1).alias("LocationID")), "LocationID"),
    (lambda df: df.with_columns(pl.lit("   ").alias("Borough")), "nonblank"),
    (lambda df: df.with_columns(pl.lit(None).alias("Zone")), "nonblank"),
    (lambda df: df.with_columns(pl.lit("bad\x00name").alias("Zone")), "NUL"),
])
def test_invalid_lookup_is_rejected(raw_zones, change, message):
    with pytest.raises(ValueError, match=message):
        loader.validate_zones(change(raw_zones))


def test_optional_service_zone_and_csv_column_order(raw_zones, demand, tmp_path):
    csv_path, parquet_path = tmp_path / "zones.csv", tmp_path / "demand.parquet"
    raw_zones.drop("service_zone").select("Zone", "LocationID", "Borough").write_csv(csv_path)
    demand.write_parquet(parquet_path)
    zones, loaded = loader.read_inputs(parquet_path, csv_path)
    assert zones["service_zone"].null_count() == 2
    assert loaded.height == 2


def test_malformed_and_missing_files_fail_before_connect(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "connect_database", lambda: pytest.fail("Must validate before connecting"))
    parquet_path, csv_path = tmp_path / "broken.parquet", tmp_path / "zones.csv"
    with pytest.raises(ValueError, match="Missing or empty"):
        loader.load_data(parquet_path, csv_path)
    parquet_path.write_text("not parquet")
    csv_path.write_text("LocationID,Borough,Zone\n1,Queens,Example\n")
    with pytest.raises(ValueError, match="Cannot parse"):
        loader.load_data(parquet_path, csv_path)


def test_database_error_does_not_expose_connection_secrets(monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise psycopg2.OperationalError("password=DO_NOT_PRINT")
    monkeypatch.setattr(loader, "load_data", fail)
    assert loader.main(["--input", "unused.parquet"]) == 1
    output = capsys.readouterr()
    assert "DO_NOT_PRINT" not in output.err
    assert "OperationalError" in output.err


def test_explicit_database_required(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGDATABASE", raising=False)
    with pytest.raises(ValueError, match="Set DATABASE_URL"):
        loader.connect_database()
