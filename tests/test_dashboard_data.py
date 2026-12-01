"""Tests for dashboard data loading and validation.

All fixtures are tiny SYNTHETIC tables written to pytest's tmp_path.
No network, database, or API keys are needed.
"""

from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl
import pytest

from src.dashboard.data_loader import (
    DEFAULT_DEMAND_FILENAME,
    DataNotFoundError,
    EmptyDataError,
    list_demand_files,
    list_forecast_runs,
    load_demand_parquet,
    load_forecast_run,
    load_forecasts,
    load_hourly_demand,
    load_zone_lookup,
    validate_demand,
    validate_forecasts,
    validate_model_comparison,
    zone_label_map,
)
from src.dashboard.fixtures import write_forecast_fixture
from src.transformation.clean_taxi_data import build_hourly_demand


def make_demand(rows=None) -> pd.DataFrame:
    rows = rows or [
        (161, "2025-01-01 08:00", 5),
        (161, "2025-01-01 09:00", 7),
        (237, "2025-01-01 08:00", 3),
    ]
    df = pd.DataFrame(rows, columns=["location_id", "hour", "pickup_count"])
    df["hour"] = pd.to_datetime(df["hour"]).astype("datetime64[us]")
    df["location_id"] = df["location_id"].astype("int64")
    df["pickup_count"] = df["pickup_count"].astype("uint32")  # matches Polars UInt32
    return df


def write_processed(tmp_path: Path, df: pd.DataFrame, name=DEFAULT_DEMAND_FILENAME) -> Path:
    processed = tmp_path / "processed"
    processed.mkdir(parents=True, exist_ok=True)
    path = processed / name
    df.to_parquet(path, index=False)
    return path


# --- Parquet loading -------------------------------------------------------


def test_load_parquet_roundtrip(tmp_path):
    path = write_processed(tmp_path, make_demand())
    df = load_demand_parquet(path)
    assert list(df.columns) == ["location_id", "hour", "pickup_count"]
    assert len(df) == 3
    assert df["pickup_count"].sum() == 15
    assert df["pickup_count"].dtype == "int64"


def test_load_parquet_written_by_transformation_module(tmp_path):
    """Contract test: output of the real Polars transformation loads cleanly."""
    trips = pl.DataFrame({
        "tpep_pickup_datetime": [datetime(2025, 1, 1, 8, 10), datetime(2025, 1, 1, 8, 40),
                                 datetime(2025, 1, 1, 9, 5)],
        "tpep_dropoff_datetime": [datetime(2025, 1, 1, 8, 20), datetime(2025, 1, 1, 8, 55),
                                  datetime(2025, 1, 1, 9, 30)],
        "PULocationID": [161, 161, 237],
    }).lazy()
    zones = pl.DataFrame({"LocationID": [161, 237]})
    out = tmp_path / "processed" / DEFAULT_DEMAND_FILENAME
    out.parent.mkdir(parents=True)
    build_hourly_demand(trips, zones).write_parquet(out)

    df = load_demand_parquet(out)
    assert df["pickup_count"].sum() == 3
    assert set(df["location_id"]) == {161, 237}


def test_load_hourly_demand_uses_data_dir_env(tmp_path, monkeypatch):
    write_processed(tmp_path, make_demand())
    monkeypatch.setenv("DASHBOARD_DATA_DIR", str(tmp_path))
    assert load_hourly_demand("parquet")["pickup_count"].sum() == 15


def test_list_demand_files_default_first(tmp_path):
    write_processed(tmp_path, make_demand(), "hourly_demand_2025-01_to_2025-03.parquet")
    write_processed(tmp_path, make_demand(), DEFAULT_DEMAND_FILENAME)
    write_processed(tmp_path, make_demand(), "data_quality_report.parquet")  # ignored
    names = [p.name for p in list_demand_files(tmp_path)]
    assert names == [DEFAULT_DEMAND_FILENAME, "hourly_demand_2025-01_to_2025-03.parquet"]


# --- Missing / empty input -------------------------------------------------


def test_missing_file_raises_with_instructions(tmp_path):
    with pytest.raises(DataNotFoundError) as exc:
        load_demand_parquet(tmp_path / "processed" / DEFAULT_DEMAND_FILENAME)
    assert "clean_taxi_data.py" in str(exc.value)


def test_list_demand_files_missing_dir(tmp_path):
    assert list_demand_files(tmp_path / "does-not-exist") == []


def test_empty_parquet_raises(tmp_path):
    path = write_processed(tmp_path, make_demand().iloc[0:0])
    with pytest.raises(EmptyDataError):
        load_demand_parquet(path)


def test_validate_allows_empty_when_requested():
    out = validate_demand(make_demand().iloc[0:0], allow_empty=True)
    assert out.empty and list(out.columns) == ["location_id", "hour", "pickup_count"]


# --- Invalid schema --------------------------------------------------------


def test_missing_column_rejected(tmp_path):
    path = write_processed(tmp_path, make_demand().drop(columns=["pickup_count"]))
    with pytest.raises(ValueError, match="Missing required columns"):
        load_demand_parquet(path)


def test_string_hour_rejected():
    df = make_demand()
    df["hour"] = df["hour"].astype(str)
    with pytest.raises(TypeError):
        validate_demand(df)


def test_float_counts_rejected():
    df = make_demand()
    df["pickup_count"] = df["pickup_count"].astype(float)
    with pytest.raises(TypeError):
        validate_demand(df)


@pytest.mark.parametrize("rows, message", [
    ([(161, "2025-01-01 08:00", 5), (161, "2025-01-01 08:00", 6)], "Duplicate"),
    ([(161, "2025-01-01 08:30", 5)], "whole hours"),
    ([(0, "2025-01-01 08:00", 5)], "positive"),
])
def test_invalid_values_rejected(rows, message):
    with pytest.raises(ValueError, match=message):
        validate_demand(make_demand(rows))


def test_negative_counts_rejected():
    df = make_demand()
    df["pickup_count"] = df["pickup_count"].astype("int64")
    df.loc[0, "pickup_count"] = -1
    with pytest.raises(ValueError, match="non-negative"):
        validate_demand(df)


def test_timezone_aware_hour_rejected():
    df = make_demand()
    df["hour"] = df["hour"].dt.tz_localize("America/New_York")
    with pytest.raises(TypeError, match="timezone-naive"):
        validate_demand(df)


# --- Zone lookup -----------------------------------------------------------


def test_zone_lookup_and_labels(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "taxi_zone_lookup.csv").write_text(
        "LocationID,Borough,Zone,service_zone\n"
        "161,Manhattan,Midtown Center,Yellow Zone\n"
        "132,Queens,JFK Airport,Airports\n"
    )
    zones = load_zone_lookup(raw / "taxi_zone_lookup.csv")
    labels = zone_label_map([161, 999], zones)
    assert labels[161] == "161 - Midtown Center (Manhattan)"
    assert labels[999] == "999 - Unknown zone"


def test_zone_lookup_keeps_literal_na_values(tmp_path):
    """Rows copied verbatim from the official TLC taxi_zone_lookup.csv."""
    path = tmp_path / "taxi_zone_lookup.csv"
    path.write_text(
        "LocationID,Borough,Zone,service_zone\n"
        '264,"Unknown","N/A","N/A"\n'
        '265,"N/A","Outside of NYC","N/A"\n'
    )
    zones = load_zone_lookup(path).set_index("location_id")
    assert zones.loc[264, "borough"] == "Unknown"
    assert zones.loc[265, "borough"] == "N/A"
    assert zones.loc[265, "zone"] == "Outside of NYC"
    assert zone_label_map([265], zones.reset_index())[265] == "265 - Outside of NYC (N/A)"


def test_zone_lookup_missing_returns_none(tmp_path):
    assert load_zone_lookup(tmp_path / "nope.csv") is None
    assert zone_label_map([5], None) == {5: "5 - Unknown zone"}


# --- Forecasts (forecasting module's export layout) ----------------------


def make_forecasts():
    return pd.DataFrame({
        "location_id": [161, 237],
        "forecast_hour": pd.to_datetime(["2025-02-01 00:00", "2025-02-01 00:00"]),
        "predicted_demand": [6.5, 2.0],
        "model_name": ["xgboost", "xgboost"],
        "run_id": ["abc", "abc"],
    })


def test_forecasts_absent_returns_none(tmp_path):
    assert load_forecasts(tmp_path / "future_forecasts.parquet") is None
    assert list_forecast_runs(tmp_path / "nope") == []


def test_forecast_run_discovery_and_load(tmp_path):
    write_forecast_fixture(tmp_path / "january_2025")
    (tmp_path / "empty_dir").mkdir()
    runs = list_forecast_runs(tmp_path)
    assert [r.name for r in runs] == ["january_2025"]
    run = load_forecast_run(runs[0])
    assert run["run_id"] == "run-fixture"
    assert set(run["future"]["model_name"]) == {"xgboost"}
    assert run["backtest"]["actual_demand"].notna().all()
    assert set(run["comparison"]["partition"]) == {"validation", "test"}


def test_forecast_run_in_base_dir_itself(tmp_path):
    """train.py's default --output-dir writes directly into artifacts/forecasting."""
    write_forecast_fixture(tmp_path)
    assert list_forecast_runs(tmp_path) == [tmp_path]


def test_forecast_run_without_optional_files(tmp_path):
    make_forecasts().to_parquet(tmp_path / "future_forecasts.parquet", index=False)
    run = load_forecast_run(tmp_path)
    assert run["backtest"] is None and run["comparison"] is None
    assert run["run_id"] == "abc"


def test_forecasts_load_keeps_values_unchanged(tmp_path):
    path = tmp_path / "future_forecasts.parquet"
    make_forecasts().to_parquet(path, index=False)
    fc = load_forecasts(path)
    assert fc["predicted_demand"].tolist() == [6.5, 2.0]


@pytest.mark.parametrize("bad_value", [-1.0, np.inf, np.nan])
def test_forecasts_invalid_values_rejected(bad_value):
    df = make_forecasts()
    df.loc[0, "predicted_demand"] = bad_value
    with pytest.raises(ValueError):
        validate_forecasts(df)


def test_forecasts_missing_column_rejected():
    with pytest.raises(ValueError, match="missing columns"):
        validate_forecasts(make_forecasts().drop(columns=["model_name"]))


def test_forecasts_duplicate_keys_rejected():
    df = pd.concat([make_forecasts(), make_forecasts().iloc[[0]]])
    with pytest.raises(ValueError, match="Duplicate"):
        validate_forecasts(df)


def test_forecasts_non_hour_rejected():
    df = make_forecasts()
    df.loc[0, "forecast_hour"] = pd.Timestamp("2025-02-01 00:30")
    with pytest.raises(ValueError, match="whole hours"):
        validate_forecasts(df)


def test_backtest_requires_actuals():
    with pytest.raises(ValueError, match="actual_demand"):
        validate_forecasts(make_forecasts(), require_actuals=True)


def test_model_comparison_validation():
    good = pd.DataFrame({"partition": ["test"], "model_name": ["xgboost"],
                         "n": [10], "mae": [1.0], "rmse": [2.0]})
    assert len(validate_model_comparison(good)) == 1
    with pytest.raises(ValueError):
        validate_model_comparison(good.assign(mae=-1.0))
    with pytest.raises(ValueError, match="missing columns"):
        validate_model_comparison(good.drop(columns=["rmse"]))


@pytest.mark.parametrize("column", ["model_name", "location_id"])
def test_forecasts_null_keys_rejected(column):
    df = make_forecasts()
    df[column] = df[column].astype(object)
    df.loc[0, column] = None
    with pytest.raises((ValueError, TypeError)):
        validate_forecasts(df)


def test_regenerate_instructions_use_module_invocation():
    """Multi-month scripts import `src.*`, so they must run with `python -m`."""
    from src.dashboard.data_loader import REGENERATE_INSTRUCTIONS
    assert "python -m src.ingestion.download_multiple_months" in REGENERATE_INSTRUCTIONS
    assert "python -m src.transformation.process_multiple_months" in REGENERATE_INSTRUCTIONS
    assert "python src/ingestion/download_multiple_months.py" not in REGENERATE_INSTRUCTIONS



def test_forecast_run_provenance(tmp_path):
    write_forecast_fixture(tmp_path / "run")
    prov = load_forecast_run(tmp_path / "run")["provenance"]
    assert prov["run_id"] == "run-fixture"
    assert prov["model_version"] == "xgboost-hourly-v1"
    assert prov["forecast_issue_time"] == pd.Timestamp("2025-01-09 00:00")
    assert prov["available_through"] == pd.Timestamp("2025-01-08 23:00")
    assert (prov["horizon_min"], prov["horizon_max"]) == (1, 6)
    assert prov["forecast_scope"] == "historical_from_data_cutoff"
    assert prov["input_file"] == "hourly_demand_fixture.parquet"
    assert set(prov["periods"]) == {"train", "validation", "test"}


def test_forecast_run_rejects_wrong_prediction_kind(tmp_path):
    run = tmp_path / "run"
    write_forecast_fixture(run)
    (run / "backtest_predictions.parquet").replace(run / "future_forecasts.parquet")
    with pytest.raises(ValueError, match="prediction_kind"):
        load_forecast_run(run)


def test_forecast_run_rejects_mismatched_metadata(tmp_path):
    import json
    run = tmp_path / "run"
    write_forecast_fixture(run)
    meta = json.loads((run / "metadata.json").read_text())
    meta["run_id"] = "another-run"
    (run / "metadata.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="does not match"):
        load_forecast_run(run)


def test_forecast_run_rejects_invalid_metadata_json(tmp_path):
    run = tmp_path / "run"
    write_forecast_fixture(run)
    (run / "metadata.json").write_text("{not json")
    with pytest.raises(ValueError, match="not valid JSON"):
        load_forecast_run(run)


def test_forecast_rejects_non_hour_issue_time():
    df = make_forecasts().assign(forecast_issue_time=pd.to_datetime(["2025-02-01 00:30"] * 2))
    with pytest.raises(ValueError, match="whole hours"):
        validate_forecasts(df)
