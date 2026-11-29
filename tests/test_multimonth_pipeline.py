
"""Tests for multi-month transformation and quality checks."""

from datetime import datetime

import polars as pl
import pytest

from src.transformation.process_multiple_months import (
    process_months,
    validate_hourly_data,
)
from src.transformation.data_quality import (
    generate_report,
)


def create_fixture(tmp_path):
    """Create small January and February input datasets."""

    raw_dir = tmp_path / "raw"
    processed_dir = tmp_path / "processed"
    raw_dir.mkdir()

    zones = pl.DataFrame({
        "LocationID": [1, 2],
        "Borough": ["Manhattan", "Queens"],
        "Zone": ["Zone A", "Zone B"],
    })

    zones.write_csv(raw_dir / "taxi_zone_lookup.csv")

    for month in (1, 2):
        trips = pl.DataFrame({
            "tpep_pickup_datetime": [
                datetime(2025, month, 1, 8, 10),
                datetime(2025, month, 1, 8, 20),
                datetime(2025, month, 1, 9, 0),
            ],
            "tpep_dropoff_datetime": [
                datetime(2025, month, 1, 8, 25),
                datetime(2025, month, 1, 8, 35),
                datetime(2025, month, 1, 9, 15),
            ],
            "PULocationID": [1, 1, 2],
        })

        trips.write_parquet(
            raw_dir
            / f"yellow_tripdata_2025-{month:02d}.parquet"
        )

    return raw_dir, processed_dir


def test_multimonth_processing(tmp_path):
    raw_dir, processed_dir = create_fixture(tmp_path)

    result = process_months(
        year=2025,
        months=(1, 2),
        raw_dir=raw_dir,
        output_dir=processed_dir,
    )

    assert result.height == 4
    assert result["pickup_count"].sum() == 6

    assert (
        processed_dir
        / "hourly_demand_2025-01_to_2025-02.parquet"
    ).exists()


def test_invalid_month(tmp_path):
    with pytest.raises(ValueError):
        process_months(months=(0, 13))


def test_empty_month_selection():
    with pytest.raises(ValueError):
        process_months(months=())


def test_missing_input_files(tmp_path):
    with pytest.raises(FileNotFoundError):
        process_months(
            raw_dir=tmp_path / "missing",
        )


def test_duplicate_zone_hour_detection():
    df = pl.DataFrame({
        "location_id": pl.Series(
            [1, 1], dtype=pl.Int64
        ),
        "hour": [
            datetime(2025, 1, 1, 8),
            datetime(2025, 1, 1, 8),
        ],
        "pickup_count": pl.Series(
            [2, 3], dtype=pl.UInt32
        ),
    })

    with pytest.raises(ValueError):
        validate_hourly_data(df)


def test_quality_report(tmp_path):
    raw_dir, processed_dir = create_fixture(tmp_path)

    process_months(
        year=2025,
        months=(1, 2),
        raw_dir=raw_dir,
        output_dir=processed_dir,
    )

    output = tmp_path / "quality.json"

    report = generate_report(
        year=2025,
        months=(1, 2),
        raw_dir=raw_dir,
        processed_dir=processed_dir,
        output_path=output,
    )

    assert report["status"] == "PASS"
    assert report["summary"]["total_raw_records"] == 6
    assert report["summary"]["total_valid_pickups"] == 6
    assert report["summary"]["total_excluded_records"] == 0
    assert output.exists()


def test_duplicate_month_selection(tmp_path):
    raw_dir, processed_dir = create_fixture(tmp_path)

    result = process_months(
        year=2025,
        months=(1, 1, 2),
        raw_dir=raw_dir,
        output_dir=processed_dir,
    )

    assert result["pickup_count"].sum() == 6
