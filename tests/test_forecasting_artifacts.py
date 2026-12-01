"""Artifact isolation, physical schemas, timestamps, and forecast availability."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl
import pyarrow.parquet as pq
import pytest

from src.forecasting.artifacts import (
    PREDICTION_SCHEMA, artifact_directory, load_artifact_run, load_predictions,
    lookup_available_forecast, write_manifest, write_predictions,
)
from src.forecasting.evaluate import backtest_output, validate_prediction_output
from src.forecasting.features import build_features, build_time_grid
from src.forecasting.model import recursive_forecast
from src.forecasting.train import run_pipeline


def small_input():
    times = pd.date_range("2025-01-01", periods=240, freq="h")
    return pl.DataFrame({
        "location_id": pl.Series([161] * 240, dtype=pl.Int64),
        "hour": times.to_pydatetime().tolist(),
        "pickup_count": pl.Series([5 + i % 24 for i in range(240)], dtype=pl.UInt32),
    })


@pytest.fixture
def run(tmp_path):
    source = tmp_path / "input.parquet"
    small_input().write_parquet(source)
    destination = tmp_path / "run"
    run_pipeline(source, destination, validation_start="2025-01-09", test_start="2025-01-10", horizon_hours=3,
                 parameters={"n_estimators": 5, "early_stopping_rounds": 2})
    return destination


def test_physical_schema_is_stable_for_future_nulls_and_observed_actuals(run):
    bundle = load_artifact_run(run)
    for name, kind in (("future_forecasts", "future_from_data_cutoff"), ("backtest_predictions", "rolling_one_step_backtest")):
        assert pq.read_schema(run / f"{name}.parquet").equals(PREDICTION_SCHEMA, check_metadata=False)
        parquet = load_predictions(run / f"{name}.parquet", kind)
        csv = load_predictions(run / f"{name}.csv", kind)
        pd.testing.assert_frame_equal(parquet, csv, check_dtype=False, check_exact=False, rtol=1e-12)
    assert bundle["future"].actual_was_missing.isna().all()
    assert bundle["manifest"]["forecast_scope"] == "historical_from_data_cutoff"


@pytest.mark.parametrize("run_id", ["1234567890123456", "0000000000000001"])
def test_csv_preserves_numeric_looking_text_identity(run, tmp_path, run_id):
    frame = load_artifact_run(run)["future"].copy()
    frame["run_id"] = run_id
    frame["model_version"] = "0001"
    path = tmp_path / "numeric_identity.parquet"
    write_predictions(frame, path)
    loaded = load_predictions(path.with_suffix(".csv"))
    assert loaded.run_id.unique().tolist() == [run_id]
    assert loaded.model_version.unique().tolist() == ["0001"]
    pd.testing.assert_frame_equal(loaded, load_predictions(path), check_dtype=False, check_exact=False, rtol=1e-12)


@pytest.mark.parametrize("name", ["future_forecasts.parquet", "metadata.json", "xgboost.json", "model_comparison.csv"])
def test_corruption_or_missing_files_fail_before_loading(run, name):
    (run / name).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="hash mismatch"):
        load_artifact_run(run)


def test_mixed_runs_are_rejected_even_with_recomputed_file_hashes(run):
    bundle = load_artifact_run(run)
    frame = bundle["future"].copy()
    frame["run_id"] = "different-run"
    write_predictions(frame, run / "future_forecasts.parquet")
    write_manifest(run, bundle["metadata"])
    with pytest.raises(ValueError, match="declared run"):
        load_artifact_run(run)


def test_partial_run_and_manifest_paths_are_rejected(run):
    path = run / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["artifacts"]["xgboost.json"]["path"] = "../other-model.json"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="unsafe artifact"):
        load_artifact_run(run)
    (run / "manifest.json").unlink()
    with pytest.raises(FileNotFoundError):
        load_artifact_run(run)


def test_missing_artifact_fails_closed(run):
    (run / "future_forecasts.parquet").unlink()
    with pytest.raises(ValueError, match="Missing or unsafe"):
        load_artifact_run(run)


@pytest.mark.parametrize("field,value", [("timezone", "UTC"), ("forecast_scope", "live"), ("prediction_schema", [])])
def test_manifest_cannot_relabel_timestamp_or_forecast_scope(run, field, value):
    path = run / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest[field] = value
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="declarations"):
        load_artifact_run(run)


def test_failed_publication_leaves_no_visible_partial_run(tmp_path):
    target = tmp_path / "failed"
    with pytest.raises(RuntimeError):
        with artifact_directory(target) as staging:
            (staging / "future_forecasts.parquet").write_bytes(b"incomplete")
            raise RuntimeError("simulated interrupted export")
    assert not target.exists()
    assert not list(tmp_path.glob(".forecast-*"))


def test_existing_results_are_never_overwritten(run):
    before = (run / "manifest.json").read_bytes()
    with pytest.raises(ValueError, match="preserve prior runs"):
        run_pipeline(input_path=Path("does-not-exist.parquet"), output_dir=run)
    assert (run / "manifest.json").read_bytes() == before


def test_forecast_not_available_before_issue_and_never_invented_for_current_dates(run):
    future = load_artifact_run(run)["future"]
    target = future.forecast_hour.min()
    assert lookup_available_forecast(future, 161, target, as_of=target - pd.Timedelta(hours=1)) is None
    assert lookup_available_forecast(future, 161, target, as_of=target)["prediction_kind"] == "future_from_data_cutoff"
    assert lookup_available_forecast(future, 999, target, as_of=target) is None
    assert lookup_available_forecast(future, 161, "2026-12-01", as_of="2026-12-01") is None
    with pytest.raises(ValueError, match="backtest"):
        lookup_available_forecast(load_artifact_run(run)["backtest"], 161, target, as_of=target)


@pytest.mark.parametrize("bad", ["2025-01-01 00:30", "2025-01-01T00:00:00Z", None, "2025-03-09 02:00", "2025-11-02 01:00"])
def test_timestamp_contract_rejects_offsets_missing_hours_and_dst(bad):
    grid = build_time_grid(small_input())
    frame = backtest_output(build_features(grid).tail(2), {"xgboost": np.ones(2)}, "test-run")
    frame["forecast_hour"] = pd.Timestamp(bad)
    with pytest.raises(ValueError):
        validate_prediction_output(frame)


def test_recursive_history_rejects_offhour_or_timezone_aware_timestamps():
    class ConstantModel:
        def predict(self, matrix):
            return np.ones(len(matrix))
    grid = build_time_grid(small_input())
    for times in (grid.hour + pd.Timedelta(minutes=30), grid.hour.dt.tz_localize("UTC")):
        invalid = grid.assign(hour=times)
        with pytest.raises(ValueError, match="whole timezone-naive"):
            recursive_forecast(ConstantModel(), invalid, 2)
