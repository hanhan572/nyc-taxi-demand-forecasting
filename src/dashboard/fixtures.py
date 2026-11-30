"""SYNTHETIC test fixtures in the real pipeline's file layout.

Used only by automated tests and the smoke check. Nothing here is real
NYC TLC data or real model output.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.dashboard.data_loader import (
    BACKTEST_FILE,
    COMPARISON_FILE,
    DEFAULT_DEMAND_FILENAME,
    FUTURE_FORECAST_FILE,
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


def write_forecast_fixture(run_dir: Path) -> None:
    """Write a tiny SYNTHETIC forecast run in the forecasting module's file layout.

    Values are made up for testing; they are not model output.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    zones = [132, 161, 237]
    future_hours = pd.date_range("2025-01-09 00:00", periods=6, freq="h")
    future = pd.DataFrame(
        [(z, h, 10.0 + i, "xgboost", "run-fixture") for z in zones
         for i, h in enumerate(future_hours)],
        columns=["location_id", "forecast_hour", "predicted_demand", "model_name", "run_id"],
    )
    future.to_parquet(run_dir / FUTURE_FORECAST_FILE, index=False)

    back_hours = pd.date_range("2025-01-08 12:00", periods=6, freq="h")
    backtest = pd.DataFrame(
        [(z, h, 8.0 + i + (m == "xgboost"), m, "run-fixture", 9.0 + i)
         for z in zones for i, h in enumerate(back_hours)
         for m in ("previous_week", "xgboost")],
        columns=["location_id", "forecast_hour", "predicted_demand", "model_name",
                 "run_id", "actual_demand"],
    )
    backtest.to_parquet(run_dir / BACKTEST_FILE, index=False)

    pd.DataFrame({
        "partition": ["validation", "validation", "test", "test"],
        "model_name": ["previous_week", "xgboost"] * 2,
        "n": [18, 18, 18, 18],
        "mae": [1.5, 1.0, 1.4, 0.9],
        "rmse": [2.0, 1.3, 1.9, 1.2],
    }).to_csv(run_dir / COMPARISON_FILE, index=False)
