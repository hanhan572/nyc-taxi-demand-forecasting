"""SYNTHETIC test fixtures in the real pipeline's file layout.

Used only by automated tests and the smoke check. Nothing here is real
NYC TLC data or real model output.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.dashboard.data_loader import (
    BACKTEST_FILE,
    BACKTEST_KIND,
    COMPARISON_FILE,
    DEFAULT_DEMAND_FILENAME,
    FUTURE_FORECAST_FILE,
    FUTURE_KIND,
    MANIFEST_FILE,
    METADATA_FILE,
    load_sample_demand,
)

FIXTURE_ZONE_LOOKUP = (
    "LocationID,Borough,Zone,service_zone\n"
    "132,Queens,JFK Airport,Airports\n"
    "161,Manhattan,Midtown Center,Yellow Zone\n"
    "237,Manhattan,Upper East Side South,Yellow Zone\n"
)


def write_fixture(data_dir: Path) -> None:
    """Write a small synthetic dataset in the real pipeline's file layout."""
    processed = data_dir / "processed"
    raw = data_dir / "raw"
    processed.mkdir(parents=True, exist_ok=True)
    raw.mkdir(parents=True, exist_ok=True)

    df = load_sample_demand()
    df["pickup_count"] = df["pickup_count"].astype("uint32")
    df["hour"] = df["hour"].astype("datetime64[us]")
    df.to_parquet(processed / DEFAULT_DEMAND_FILENAME, index=False)
    (raw / "taxi_zone_lookup.csv").write_text(FIXTURE_ZONE_LOOKUP)


FIXTURE_RUN_ID = "run-fixture"


def write_forecast_fixture(run_dir: Path) -> None:
    """Write a tiny SYNTHETIC forecast run in the forecasting module's file layout.

    Columns, prediction kinds and provenance fields follow the
    taxi-forecast-artifacts-v1 contract (src/forecasting/artifacts.py).
    Values are made up for testing; they are not model output.
    """
    import json

    run_dir.mkdir(parents=True, exist_ok=True)
    zones = [132, 161, 237]
    issue = pd.Timestamp("2025-01-09 00:00")
    future_hours = pd.date_range(issue, periods=6, freq="h")
    future = pd.DataFrame(
        [(z, h, 10.0 + i, "xgboost", "xgboost-hourly-v1", FIXTURE_RUN_ID, FUTURE_KIND,
          issue, i + 1, issue - pd.Timedelta(hours=1))
         for z in zones for i, h in enumerate(future_hours)],
        columns=["location_id", "forecast_hour", "predicted_demand", "model_name",
                 "model_version", "run_id", "prediction_kind", "forecast_issue_time",
                 "horizon_hours", "available_through"],
    )
    future.to_parquet(run_dir / FUTURE_FORECAST_FILE, index=False)

    back_hours = pd.date_range("2025-01-08 12:00", periods=6, freq="h")
    backtest = pd.DataFrame(
        [(z, h, 8.0 + i + (m == "xgboost"), m, f"{m}-v1", FIXTURE_RUN_ID, BACKTEST_KIND,
          h, 1, h - pd.Timedelta(hours=1), 9.0 + i, i == 0)
         for z in zones for i, h in enumerate(back_hours)
         for m in ("previous_week", "xgboost")],
        columns=["location_id", "forecast_hour", "predicted_demand", "model_name",
                 "model_version", "run_id", "prediction_kind", "forecast_issue_time",
                 "horizon_hours", "available_through", "actual_demand", "actual_was_missing"],
    )
    backtest.to_parquet(run_dir / BACKTEST_FILE, index=False)

    pd.DataFrame({
        "partition": ["validation", "validation", "test", "test"],
        "model_name": ["previous_week", "xgboost"] * 2,
        "n": [18, 18, 18, 18],
        "mae": [1.5, 1.0, 1.4, 0.9],
        "rmse": [2.0, 1.3, 1.9, 1.2],
    }).to_csv(run_dir / COMPARISON_FILE, index=False)

    periods = {
        "train": {"start": "2025-01-06T00:00:00", "end_exclusive": "2025-01-08T00:00:00"},
        "validation": {"start": "2025-01-08T00:00:00", "end_exclusive": "2025-01-08T12:00:00"},
        "test": {"start": "2025-01-08T12:00:00", "end_exclusive": "2025-01-09T00:00:00"},
    }
    (run_dir / METADATA_FILE).write_text(json.dumps({
        "run_id": FIXTURE_RUN_ID, "model_version": "xgboost-hourly-v1",
        "contract_version": "taxi-forecast-artifacts-v1",
        # Absolute path on purpose: the dashboard must show only the file name.
        "input_path": "/Users/someone/private/data/processed/hourly_demand_fixture.parquet",
        "input_sha256": "0" * 64, "missing_policy": "zero",
        "created_at_utc": "2025-01-09T05:00:00+00:00", "periods": periods,
        "future_setting": "SYNTHETIC fixture: historical scenario, not a live forecast",
    }))
    (run_dir / MANIFEST_FILE).write_text(json.dumps({
        "run_id": FIXTURE_RUN_ID, "contract_version": "taxi-forecast-artifacts-v1",
        "forecast_scope": "historical_from_data_cutoff", "periods": periods,
    }))
