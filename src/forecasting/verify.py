"""Independently reproduce exported scores, saved-model outputs, and consumers.

python -m src.forecasting.verify --help
No training or database writes are performed by this command.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl
from xgboost import XGBRegressor

from src.forecasting.artifacts import (
    artifact_directory, file_sha256, load_artifact_run, load_predictions,
    lookup_available_forecast,
)
from src.forecasting.baseline import predict_baselines
from src.forecasting.evaluate import error_by_zone, future_output, regression_metrics
from src.forecasting.features import build_features, build_time_grid, load_hourly_demand, split_chronologically
from src.forecasting.model import predict_nonnegative, recursive_forecast

CONFIGURATION_KEYS = (
    "input_sha256", "model_version", "missing_policy", "validation_start", "test_start",
    "horizon_hours", "parameters", "features", "zones", "source_sha256", "environment",
)


def database_exports(bundle: dict) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Map to the existing SQL schema, with one TEXT key per model/test summary.

    The current database module loads observations only. This function prepares
    importable frames and a REQUIRED provenance sidecar, without writing a DB.
    """
    metadata, comparison, future = bundle["metadata"], bundle["comparison"], bundle["future"]
    metrics = comparison.loc[comparison.partition == "test"].copy()
    metrics["model_run_id"] = metrics.model_name.map(lambda name: f"{metadata['run_id']}:{name}:test")
    for name in ("train_start", "train_end", "evaluation_start", "evaluation_end"):
        period = metadata["periods"]["train" if name.startswith("train") else "test"]
        metrics[name] = pd.Timestamp(period["start" if name.endswith("start") else "end_exclusive"])
    metrics["n_evaluated"] = metrics["n"].astype("int64")
    metrics["created_at"] = pd.Timestamp(metadata["created_at_utc"])
    metrics = metrics[["model_run_id", "model_name", "train_start", "train_end", "evaluation_start", "evaluation_end", "n_evaluated", "mae", "rmse", "created_at"]]
    model_run_id = f"{metadata['run_id']}:xgboost:test"
    forecasts = future[["location_id", "forecast_hour", "predicted_demand"]].rename(columns={"predicted_demand": "predicted_pickup_count"})
    forecasts.insert(0, "model_run_id", model_run_id)
    forecasts["generated_at"] = pd.Timestamp(metadata["created_at_utc"])
    provenance = {
        "artifact_run_id": metadata["run_id"], "execution_id": metadata["execution_id"],
        "forecast_model_run_id": model_run_id, "prediction_kind": "future_from_data_cutoff",
        "forecast_scope": "historical_from_data_cutoff", "timezone": "America/New_York",
        "forecast_issue_time": future.forecast_issue_time.iloc[0].isoformat(),
        "available_through": future.available_through.iloc[0].isoformat(),
        "max_horizon_hours": int(future.horizon_hours.max()),
        "input_sha256": metadata["input_sha256"], "model_sha256": metadata["model_sha256"],
        "model_run_ids": dict(zip(metrics.model_name, metrics.model_run_id)),
        "scope_note": "SQL tables do not retain issue time, horizon, kind, or source hashes. Retain this sidecar and the original manifest; generated_at is execution time, not forecast issue time.",
    }
    return metrics, forecasts, provenance


def check_consumers(directory: Path, source: Path, bundle: dict) -> dict:
    from src.assistant.backend import ParquetBackend
    from src.assistant.queries import get_forecast
    from src.dashboard.data_loader import load_forecast_run

    loaded = load_forecast_run(directory)
    metadata, future = bundle["metadata"], bundle["future"]
    if loaded["run_id"] != metadata["run_id"] or len(loaded["future"]) != len(future) or len(loaded["backtest"]) != len(bundle["backtest"]):
        raise ValueError("Dashboard did not load the selected artifact run")
    for name in ("future", "backtest"):
        keys = ["model_name", "location_id", "forecast_hour"]
        pd.testing.assert_frame_equal(loaded[name].sort_values(keys).reset_index(drop=True), bundle[name].sort_values(keys).reset_index(drop=True), check_dtype=False)
    backend = ParquetBackend(source, directory / "future_forecasts.parquet")
    for row in (future.iloc[0], future.iloc[-1]):
        hour = row.forecast_hour.tz_localize("America/New_York").isoformat()
        result = get_forecast(int(row.location_id), hour, backend=backend)
        if result.get("status") != "ok" or result.get("run_id") != metadata["run_id"] or result.get("predicted_pickups") != row.predicted_demand:
            raise ValueError("Assistant did not preserve forecast values and run provenance")
    outside = (future.forecast_hour.max() + pd.Timedelta(hours=1)).tz_localize("America/New_York").isoformat()
    if get_forecast(int(future.location_id.iloc[0]), outside, backend=backend)["status"] != "not_found":
        raise ValueError("Assistant invented an unavailable forecast")
    historical = ParquetBackend(source, directory / "backtest_predictions.parquet")
    backtest_row = bundle["backtest"].iloc[0]
    backtest_hour = backtest_row.forecast_hour.tz_localize("America/New_York").isoformat()
    if get_forecast(int(backtest_row.location_id), backtest_hour, backend=historical)["status"] != "not_found":
        raise ValueError("Assistant served backtests as future forecasts")
    return {"dashboard": "passed", "assistant": "passed", "database": "export mapping checked; no database writes or live PostgreSQL check"}


def save_metric_chart(comparison: pd.DataFrame, path: Path) -> None:
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    rows = comparison.loc[comparison.partition == "test"]
    figure = make_subplots(rows=1, cols=2, subplot_titles=["MAE", "RMSE"])
    colors = ["#56B4E9", "#E69F00", "#CC79A7", "#009E73"]
    for col, metric in enumerate(("mae", "rmse"), 1):
        figure.add_trace(go.Bar(x=rows.model_name, y=rows[metric], marker_color=colors,
                               text=rows[metric].round(4), textposition="outside", showlegend=False), row=1, col=col)
    figure.update_layout(title="Test errors per zone-hour | rolling one-hour-ahead backtest", template="plotly_white", height=480)
    figure.update_yaxes(title_text="Pickups", rangemode="tozero")
    figure.write_html(str(path), include_plotlyjs=True, full_html=True)


def verify_run(directory: Path, source: Path, report_dir: Path, *, reference_dir: Path | None = None, consumers: bool = False) -> dict:
    directory, source, report_dir = Path(directory), Path(source), Path(report_dir)
    bundle = load_artifact_run(directory)
    metadata, backtest, future, comparison = (bundle[name] for name in ("metadata", "backtest", "future", "comparison"))
    configuration = {name: metadata[name] for name in CONFIGURATION_KEYS}
    expected_id = hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()[:16]
    if expected_id != metadata["run_id"] or file_sha256(source) != metadata["input_sha256"]:
        raise ValueError("Run ID or input provenance mismatch")
    for name, digest in metadata["source_sha256"].items():
        if Path(name).name != name or file_sha256(Path(__file__).parent / name) != digest:
            raise ValueError("Executed-source hashes differ from this checkout; use the producer revision")
    data = load_hourly_demand(source)
    eligible_zones = sorted(data.filter(pl.col("hour") < pd.Timestamp(metadata["validation_start"]).to_pydatetime())["location_id"].unique().to_list())
    if metadata["zones"] != eligible_zones:
        raise ValueError("Zone universe was not fixed from pre-validation observations")
    grid = build_time_grid(data, missing_policy=metadata["missing_policy"], location_ids=metadata["zones"])
    features = build_features(grid)
    train, validation, test = split_chronologically(features, metadata["validation_start"], metadata["test_start"])
    for name, part in (("train", train), ("validation", validation), ("test", test)):
        period = {"start": part.hour.min().isoformat(), "end_exclusive": (part.hour.max() + pd.Timedelta(hours=1)).isoformat(), "rows": len(part)}
        if period != metadata["periods"][name]:
            raise ValueError("Chronological period metadata mismatch")
    model = XGBRegressor()
    model.load_model(directory / "xgboost.json")
    recomputed = []
    expected_pairs = {(partition, name) for partition in ("validation", "test") for name in (*predict_baselines(test), "xgboost")}
    if len(comparison) != len(expected_pairs) or set(zip(comparison.partition, comparison.model_name)) != expected_pairs:
        raise ValueError("Comparison must contain exactly one row per model and partition")
    for partition, frame in (("validation", validation), ("test", test)):
        predictions = predict_baselines(frame) | {"xgboost": predict_nonnegative(model, frame)}
        for name, values in predictions.items():
            metrics = regression_metrics(frame.pickup_count, values)
            saved = comparison.loc[(comparison.partition == partition) & (comparison.model_name == name)].iloc[0]
            if saved.n != len(frame) or not np.allclose([saved.mae, saved.rmse], [metrics["mae"], metrics["rmse"]], rtol=1e-12, atol=1e-12):
                raise ValueError(f"Exported metrics mismatch: {partition}/{name}")
            recomputed.append({"partition": partition, "model_name": name, "n": len(frame), **metrics})
            if partition == "test":
                stored = backtest.loc[backtest.model_name == name].sort_values(["location_id", "forecast_hour"])
                if not list(zip(stored.location_id, stored.forecast_hour)) == list(zip(frame.location_id, frame.hour)):
                    raise ValueError("Models do not share identical test zone-hours")
                np.testing.assert_array_equal(values, stored.predicted_demand)
                np.testing.assert_array_equal(frame.pickup_count, stored.actual_demand)
                np.testing.assert_array_equal(frame.was_missing, stored.actual_was_missing)
    if len(backtest) != 4 * len(test) or set(backtest.model_name) != set(predictions):
        raise ValueError("Unexpected backtest models or coverage")
    pd.testing.assert_frame_equal(pd.DataFrame(metadata["comparison"]), pd.DataFrame(recomputed), check_dtype=False, rtol=1e-12, atol=1e-12)
    expected_future = future_output(recursive_forecast(model, grid, metadata["horizon_hours"]), metadata["run_id"])
    pd.testing.assert_frame_equal(future, expected_future, check_dtype=False, check_exact=True)
    for name, frame in (("future_forecasts", future), ("backtest_predictions", backtest)):
        csv = load_predictions(directory / f"{name}.csv")
        pd.testing.assert_frame_equal(frame, csv, check_dtype=False, check_exact=False, rtol=1e-12, atol=1e-12)
    pd.testing.assert_frame_equal(pd.read_csv(directory / "error_by_zone.csv"), error_by_zone(backtest), check_dtype=False, rtol=1e-12, atol=1e-12)
    target = future.forecast_hour.min()
    if lookup_available_forecast(future, int(future.location_id.iloc[0]), target, as_of=target - pd.Timedelta(hours=1)) is not None:
        raise ValueError("Forecast available before its issue time")
    reference = None
    if reference_dir is not None:
        previous = pd.read_csv(Path(reference_dir) / "model_comparison.csv")
        pd.testing.assert_frame_equal(comparison.sort_values(["partition", "model_name"]).reset_index(drop=True), previous.sort_values(["partition", "model_name"]).reset_index(drop=True), rtol=1e-12, atol=1e-12)
        old_metadata = json.loads((Path(reference_dir) / "metadata.json").read_text())
        reference = {"run_id": old_metadata["run_id"], "metrics_identical": True,
                     "model_hash_identical": metadata["model_sha256"] == old_metadata["model_sha256"]}
    integrations = check_consumers(directory, source, bundle) if consumers else {"status": "not requested"}
    metrics_export, forecasts_export, provenance = database_exports(bundle)
    provenance["manifest_sha256"] = file_sha256(directory / "manifest.json")
    observation_scores = []
    for (name, missing), rows in backtest.groupby(["model_name", "actual_was_missing"]):
        observation_scores.append({"model_name": name, "actual_was_missing": bool(missing), "n": len(rows), **regression_metrics(rows.actual_demand, rows.predicted_demand)})
    report = {
        "status": "passed", "run_id": metadata["run_id"], "execution_id": metadata["execution_id"],
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "artifact_directory": str(directory.resolve()), "manifest_sha256": provenance["manifest_sha256"],
        "input_sha256": metadata["input_sha256"], "model_sha256": metadata["model_sha256"],
        "test_rows_per_model": len(test), "future_rows": len(future), "comparison": recomputed,
        "checks": ["manifest hashes", "input and executed-source hashes", "chronological periods", "all baseline and XGBoost scores", "all saved-model test predictions", "all recursive future predictions", "CSV/Parquet equivalence", "zero-fill flags", "error by zone", "pre-issue availability"],
        "reference": reference, "consumers": integrations,
        "database_model_run_ids": provenance["model_run_ids"],
        "forecast_scope": "historical_from_data_cutoff; not live predictions",
    }
    with artifact_directory(report_dir) as staging:
        pd.DataFrame(recomputed).to_csv(staging / "metrics_recomputed.csv", index=False)
        pd.DataFrame(observation_scores).to_csv(staging / "metrics_by_observation.csv", index=False)
        metrics_export.to_csv(staging / "database_model_metrics.csv", index=False)
        forecasts_export.to_csv(staging / "database_model_forecasts.csv", index=False)
        (staging / "database_provenance.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
        save_metric_chart(comparison, staging / "model_comparison.html")
        (staging / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(description="Verify one forecast run against real input, saved model, and optional downstream consumers")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--input", type=Path, default=Path("data/processed/hourly_demand_2025-01.parquet"))
    parser.add_argument("--report-dir", type=Path, required=True, help="New directory; prior evidence is never overwritten")
    parser.add_argument("--reference-dir", type=Path, help="Optional previous run for numerical reproducibility comparison")
    parser.add_argument("--check-consumers", action="store_true", help="Exercise the existing dashboard and assistant loaders, without an LLM call")
    args = parser.parse_args()
    try:
        verify_run(args.run_dir, args.input, args.report_dir, reference_dir=args.reference_dir, consumers=args.check_consumers)
    except (ValueError, OSError, AssertionError) as exc:
        parser.exit(2, f"Forecast verification failed: {exc}\n")


if __name__ == "__main__":
    main()
