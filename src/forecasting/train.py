"""CLI: python -m src.forecasting.train --help."""

import argparse
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess
from uuid import uuid4

import pandas as pd
import polars as pl

from src.forecasting import MODEL_VERSION
from src.forecasting.artifacts import (
    CONTRACT_VERSION, artifact_directory, file_sha256, require_empty_destination,
    write_manifest, write_predictions,
)
from src.forecasting.baseline import predict_baselines
from src.forecasting.evaluate import (
    backtest_output, error_by_zone, future_output, regression_metrics, save_comparison_plot,
)
from src.forecasting.features import (
    FEATURE_COLUMNS, WARMUP_HOURS, build_features, build_time_grid,
    load_hourly_demand, split_chronologically,
)
from src.forecasting.model import DEFAULT_PARAMETERS, predict_nonnegative, recursive_forecast, train_model


def resolve_boundaries(data, validation_start=None, test_start=None):
    first = pd.Timestamp(data["hour"].min()) + pd.Timedelta(hours=WARMUP_HOURS)
    end = pd.Timestamp(data["hour"].max()) + pd.Timedelta(hours=1)
    usable_hours = int((end - first) / pd.Timedelta(hours=1))
    if usable_hours < 5:
        raise ValueError("At least 173 consecutive hours are required, including 168-hour warmup")
    validation = pd.Timestamp(validation_start) if validation_start is not None else first + pd.Timedelta(hours=int(usable_hours * 0.6))
    test = pd.Timestamp(test_start) if test_start is not None else first + pd.Timedelta(hours=int(usable_hours * 0.8))
    if any(t.tzinfo is not None or t != t.floor("h") for t in (validation, test)) or not first < validation < test < end:
        raise ValueError("Require whole naive hours with warmup < validation_start < test_start < end")
    return validation, test


def run_pipeline(
    input_path=Path("data/processed/hourly_demand_2025-01.parquet"),
    output_dir=Path("artifacts/forecasting"),
    *, missing_policy="error", validation_start=None, test_start=None,
    horizon_hours=24, parameters=None,
) -> dict:
    input_path, output_dir = Path(input_path), Path(output_dir)
    require_empty_destination(output_dir)
    if isinstance(horizon_hours, bool) or not isinstance(horizon_hours, int) or not 1 <= horizon_hours <= 168:
        raise ValueError("horizon_hours must be an integer from 1 through 168")
    data = load_hourly_demand(input_path)
    validation_start, test_start = resolve_boundaries(data, validation_start, test_start)
    # Fix the modeled universe before reading any validation/test targets.
    zones = sorted(data.filter(pl.col("hour") < validation_start.to_pydatetime())["location_id"].unique().to_list())
    grid = build_time_grid(data, missing_policy=missing_policy, location_ids=zones)
    features = build_features(grid)
    train, validation, test = split_chronologically(features, validation_start, test_start)
    configuration = {
        "input_sha256": file_sha256(input_path), "model_version": MODEL_VERSION,
        "missing_policy": missing_policy, "validation_start": validation_start.isoformat(),
        "test_start": test_start.isoformat(), "horizon_hours": horizon_hours,
        "parameters": DEFAULT_PARAMETERS | (parameters or {}),
        "features": list(FEATURE_COLUMNS), "zones": zones,
        "source_sha256": {path.name: file_sha256(path) for path in sorted(Path(__file__).parent.glob("*.py"))},
        "environment": {"python": platform.python_version(), **{name: version(name) for name in ("numpy", "pandas", "polars", "pyarrow", "scikit-learn", "xgboost", "plotly")}},
    }
    run_id = hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()[:16]
    model = train_model(train, validation, parameters)
    comparisons = []
    predictions = {}
    for name, partition in (("validation", validation), ("test", test)):
        estimates = predict_baselines(partition) | {"xgboost": predict_nonnegative(model, partition)}
        for model_name, values in estimates.items():
            comparisons.append({"partition": name, "model_name": model_name, "n": len(partition), **regression_metrics(partition.pickup_count, values)})
        if name == "test":
            predictions = estimates
    backtest = backtest_output(test, predictions, run_id)
    future = future_output(recursive_forecast(model, grid, horizon_hours), run_id)
    table = pd.DataFrame(comparisons)
    plot_zone = int(train.groupby("location_id").pickup_count.sum().idxmax())
    periods = {
        name: {"start": frame.hour.min().isoformat(), "end_exclusive": (frame.hour.max() + pd.Timedelta(hours=1)).isoformat(), "rows": len(frame)}
        for name, frame in (("train", train), ("validation", validation), ("test", test))
    }
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        commit = None
    metadata = {
        **configuration, "run_id": run_id, "execution_id": uuid4().hex,
        "contract_version": CONTRACT_VERSION, "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_path": str(input_path.resolve()), "source_commit": commit,
        "source_note": "Source hashes above identify executed code even if the working tree is uncommitted.",
        "periods": periods, "best_iteration_zero_based": int(model.best_iteration),
        "best_validation_rmse": float(model.best_score),
        "input_rows": data.height, "valid_pickups": int(data["pickup_count"].sum()),
        "grid_rows": len(grid), "zero_filled_zone_hours": int(grid.was_missing.sum()),
        "excluded_unseen_zones": sorted(set(data["location_id"].to_list()) - set(zones)),
        "test_zero_filled_zone_hours": int(test.was_missing.sum()),
        "plot_zone_selected_from_training": plot_zone, "comparison": comparisons,
        "timezone": "America/New_York local wall time, naive inherited schema; DST windows rejected",
        "target": "Valid recorded pickups during [forecast_hour, forecast_hour + 1 hour)",
        "backtest_setting": "Frozen model; rolling one-step forecasts at hour t after actual t-1 is available; no retraining on validation or test",
        "future_setting": "Forecast after input cutoff; recursive predicted lags; historical scenario, not a live forecast; no future metrics",
        "availability_assumption": "Completed prior-hour aggregates are immediately available; ingestion latency and trip-finalization delay are not modeled",
        "zero_fill_assumption": "Explicit user assertion of complete source coverage; omitted zone-hours mean zero valid recorded pickups, not proof of zero passenger demand",
    }
    with artifact_directory(output_dir) as staging:
        model_path = staging / "xgboost.json"
        model.save_model(model_path)
        metadata["model_sha256"] = file_sha256(model_path)
        table.to_csv(staging / "model_comparison.csv", index=False)
        for name, frame in (("backtest_predictions", backtest), ("future_forecasts", future)):
            write_predictions(frame, staging / f"{name}.parquet")
        error_by_zone(backtest).to_csv(staging / "error_by_zone.csv", index=False)
        save_comparison_plot(backtest, staging / "actual_vs_predicted.html", plot_zone)
        (staging / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        write_manifest(staging, metadata)
    print(table.to_string(index=False, float_format=lambda value: f"{value:.6f}"))
    print(f"Run {run_id}; outputs: {output_dir.resolve()}")
    return metadata


def main():
    parser = argparse.ArgumentParser(description="Train and evaluate hourly taxi demand forecasts on local Parquet data")
    parser.add_argument("--input", type=Path, default=Path("data/processed/hourly_demand_2025-01.parquet"))
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/forecasting"))
    parser.add_argument("--missing-policy", choices=["error", "zero"], default="error", help="Use zero only for a verified complete source window")
    parser.add_argument("--validation-start", help="Inclusive NYC local hour; default 60%% of post-warmup window")
    parser.add_argument("--test-start", help="Inclusive NYC local hour; default 80%% of post-warmup window")
    parser.add_argument("--horizon-hours", type=int, default=24, help="Recursive future hours after the data cutoff (1..168)")
    args = parser.parse_args()
    try:
        run_pipeline(args.input, args.output_dir, missing_policy=args.missing_policy, validation_start=args.validation_start, test_start=args.test_start, horizon_hours=args.horizon_hours)
    except (ValueError, FileNotFoundError) as exc:
        parser.exit(2, f"Forecasting input error: {exc}\n")


if __name__ == "__main__":
    main()
