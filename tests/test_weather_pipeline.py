
"""Tests for NOAA ingestion and taxi-weather analysis."""

import csv
from datetime import date, datetime, timedelta
from io import StringIO

import polars as pl
import pytest

from src.ingestion.download_weather import (
    validate_weather_csv,
    download_weather,
)
from src.transformation import weather_taxi_analysis as analysis


START = date(2025, 1, 1)
DAYS = 90


def make_weather_csv(
    missing_day=None,
    duplicate_day=False,
    wrong_station=False,
    bad_precipitation=False,
):
    buffer = StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=[
            "STATION",
            "DATE",
            "PRCP",
            "PRCP_ATTRIBUTES",
            "TMAX",
            "TMIN",
        ],
    )
    writer.writeheader()

    for i in range(DAYS):
        day = START + timedelta(days=i)
        if day == missing_day:
            continue
        writer.writerow({
            "STATION": (
                "INVALID" if wrong_station and i == 0
                else "USW00094728"
            ),
            "DATE": day.isoformat(),
            "PRCP": (
                "invalid" if bad_precipitation and i == 0
                else ("2.0" if i % 2 == 0 else "0.0")
            ),
            "PRCP_ATTRIBUTES": "",
            "TMAX": "10.0",
            "TMIN": "3.0",
        })

    if duplicate_day:
        writer.writerow({
            "STATION": "USW00094728",
            "DATE": START.isoformat(),
            "PRCP": "0.0",
            "PRCP_ATTRIBUTES": "",
            "TMAX": "10.0",
            "TMIN": "3.0",
        })

    return buffer.getvalue()


def test_valid_noaa_coverage():
    assert validate_weather_csv(make_weather_csv()) == 90


def test_missing_noaa_date_rejected():
    with pytest.raises(ValueError, match="Missing"):
        validate_weather_csv(
            make_weather_csv(missing_day=START)
        )


def test_duplicate_noaa_date_rejected():
    with pytest.raises(ValueError, match="Duplicate"):
        validate_weather_csv(
            make_weather_csv(duplicate_day=True)
        )


def test_unexpected_station_rejected():
    with pytest.raises(ValueError, match="Unexpected"):
        validate_weather_csv(
            make_weather_csv(wrong_station=True)
        )


def test_invalid_precipitation_rejected():
    with pytest.raises(ValueError):
        validate_weather_csv(
            make_weather_csv(bad_precipitation=True)
        )


def test_missing_required_column_rejected():
    broken = make_weather_csv().replace(
        "PRCP_ATTRIBUTES", "OTHER_COLUMN", 1
    )
    with pytest.raises(ValueError, match="missing required"):
        validate_weather_csv(broken)


def test_download_weather_with_mocked_http(tmp_path, monkeypatch):
    class FakeResponse:
        text = make_weather_csv()

        def raise_for_status(self):
            pass

    def fake_get(url, params, timeout):
        assert "ncei.noaa.gov" in url
        assert params["dataset"] == "daily-summaries"
        return FakeResponse()

    monkeypatch.setattr(
        "src.ingestion.download_weather.requests.get",
        fake_get,
    )

    output = tmp_path / "raw" / "weather.csv"
    assert download_weather(output) == 90
    assert output.is_file()


def test_actual_analysis_contract_with_synthetic_fixture(
    tmp_path, monkeypatch
):
    hours = [
        datetime(2025, 1, 1) + timedelta(days=i)
        for i in range(DAYS)
    ]

    taxi_file = tmp_path / "taxi.parquet"
    weather_file = tmp_path / "weather.csv"

    taxi = pl.DataFrame({
        "location_id": pl.Series(
            [1] * DAYS, dtype=pl.Int64
        ),
        "hour": pl.Series(
            hours, dtype=pl.Datetime("us")
        ),
        "pickup_count": pl.Series(
            [10] * DAYS, dtype=pl.UInt32
        ),
    })
    taxi.write_parquet(taxi_file)
    weather_file.write_text(
        make_weather_csv(), encoding="utf-8"
    )

    monkeypatch.setattr(
        analysis,
        "OUTPUT_PATH",
        tmp_path / "daily.csv",
    )
    monkeypatch.setattr(
        analysis,
        "REPORT_PATH",
        tmp_path / "summary.json",
    )

    joined, summary = analysis.analyze(
        taxi_file, weather_file
    )

    assert joined.height == 90
    assert summary["joined_days"] == 90
    assert summary["total_taxi_pickups"] == 900
    assert summary["days_missing_precipitation"] == 0
    assert sum(
        item["days"] for item in summary["rainy_vs_dry"]
    ) == 90

    assert (tmp_path / "daily.csv").is_file()
    assert (tmp_path / "summary.json").is_file()
