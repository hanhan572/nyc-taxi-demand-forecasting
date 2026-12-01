"""Exercise real producer exports through current consumers without live services."""

import json

import pandas as pd
import polars as pl
import pytest

from src.forecasting.artifacts import load_artifact_run, write_manifest, write_predictions
from src.forecasting.train import run_pipeline
from src.forecasting.verify import database_exports, verify_run


@pytest.fixture
def produced(tmp_path):
    source = tmp_path / "hourly.parquet"
    times = pd.date_range("2025-01-01", periods=240, freq="h").to_pydatetime().tolist()
    pl.DataFrame({"location_id": pl.Series([161] * 240, dtype=pl.Int64), "hour": times,
                  "pickup_count": pl.Series([10 + i % 24 for i in range(240)], dtype=pl.UInt32)}).write_parquet(source)
    directory = tmp_path / "run"
    run_pipeline(source, directory, validation_start="2025-01-09", test_start="2025-01-10", horizon_hours=3,
                 parameters={"n_estimators": 5, "early_stopping_rounds": 2})
    return source, directory, tmp_path / "verification"


def test_full_saved_model_audit_and_existing_consumers(produced):
    source, directory, report_dir = produced
    report = verify_run(directory, source, report_dir, consumers=True)
    assert report["status"] == "passed"
    assert report["consumers"]["dashboard"] == report["consumers"]["assistant"] == "passed"
    assert report["test_rows_per_model"] == 24 and report["future_rows"] == 3
    assert (report_dir / "verification.json").is_file()
    assert len(pd.read_csv(report_dir / "database_model_metrics.csv")) == 4
    assert len(pd.read_csv(report_dir / "database_model_forecasts.csv")) == 3


def test_database_mapping_preserves_model_isolation_and_provenance(produced):
    _, directory, _ = produced
    bundle = load_artifact_run(directory)
    metrics, forecasts, provenance = database_exports(bundle)
    assert metrics.model_run_id.nunique() == 4
    assert set(forecasts.model_run_id).issubset(set(metrics.model_run_id))
    assert not forecasts.duplicated(["model_run_id", "location_id", "forecast_hour"]).any()
    assert forecasts.predicted_pickup_count.tolist() == bundle["future"].predicted_demand.tolist()
    assert metrics.created_at.dt.tz is not None and forecasts.generated_at.dt.tz is not None
    assert metrics.train_end.le(metrics.evaluation_start).all()
    assert provenance["forecast_scope"] == "historical_from_data_cutoff"
    assert provenance["artifact_run_id"] == bundle["metadata"]["run_id"]
    assert provenance["forecast_model_run_id"].endswith(":xgboost:test")


@pytest.mark.parametrize("tamper", ["metrics", "prediction", "input", "period", "zone_keys", "metadata_metric"])
def test_audit_detects_semantic_corruption_even_with_valid_file_hashes(produced, tamper):
    source, directory, report_dir = produced
    bundle = load_artifact_run(directory)
    metadata = bundle["metadata"]
    if tamper == "metrics":
        comparison = bundle["comparison"]
        comparison.loc[comparison.model_name == "xgboost", "mae"] = 0.0
        comparison.to_csv(directory / "model_comparison.csv", index=False)
    elif tamper in {"prediction", "zone_keys"}:
        frame = bundle["backtest"].copy()
        if tamper == "prediction":
            frame.loc[frame.index[0], "predicted_demand"] += 10
        else:
            frame.loc[frame.index[0], "location_id"] = 1
        write_predictions(frame, directory / "backtest_predictions.parquet")
    elif tamper == "input":
        data = pl.read_parquet(source).with_columns(pl.lit(999, dtype=pl.UInt32).alias("pickup_count"))
        data.write_parquet(source)
    elif tamper == "period":
        metadata["periods"]["test"]["start"] = "2025-01-09T00:00:00"
        (directory / "metadata.json").write_text(json.dumps(metadata))
    elif tamper == "metadata_metric":
        metadata["comparison"][0]["mae"] = 0.0
        (directory / "metadata.json").write_text(json.dumps(metadata))
    write_manifest(directory, metadata)
    with pytest.raises((ValueError, AssertionError)):
        verify_run(directory, source, report_dir)
    assert not report_dir.exists()
