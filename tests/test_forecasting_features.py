"""Small deterministic coverage of schema, time grids, splits, and leakage."""

import numpy as np
import pandas as pd
import polars as pl
import pytest

from src.forecasting.baseline import predict_baselines
from src.forecasting.features import (
    FEATURE_COLUMNS, build_features, build_time_grid, load_hourly_demand,
    split_chronologically, validate_hourly_input,
)


def hourly_fixture(hours=240):
    times = pd.date_range("2025-01-01", periods=hours, freq="h").to_pydatetime().tolist()
    return pl.DataFrame({
        "location_id": pl.Series([1] * hours + [2] * hours, dtype=pl.Int64),
        "hour": times + times,
        "pickup_count": pl.Series(list(range(hours)) + [10] * hours, dtype=pl.UInt32),
    })


def test_grid_and_features_sort_chronologically():
    data = hourly_fixture().reverse()
    frame = build_features(build_time_grid(data).sample(frac=1, random_state=7))
    assert frame.equals(frame.sort_values(["location_id", "hour"]).reset_index(drop=True))
    row = frame.loc[(frame.location_id == 1) & (frame.hour == pd.Timestamp("2025-01-08"))].iloc[0]
    assert row.lag_1 == 167 and row.lag_24 == 144 and row.lag_168 == 0
    assert row.rolling_mean_3 == 166 and row.rolling_mean_24 == 155.5
    assert row.hour_of_day == 0 and row.day_of_week == 2 and row.is_weekend == 0
    assert frame.loc[frame.location_id == 2, "lag_1"].iloc[1] == 10
    saturday = frame.loc[frame.hour == pd.Timestamp("2025-01-04")].iloc[0]
    assert saturday.is_weekend == 1


def test_missing_zone_hours_require_explicit_assumption():
    data = hourly_fixture(4).filter(~((pl.col("location_id") == 1) & (pl.col("pickup_count") == 1)))
    with pytest.raises(ValueError, match="missing zone-hours"):
        build_time_grid(data)
    grid = build_time_grid(data, missing_policy="zero")
    assert len(grid) == 8 and grid.was_missing.sum() == 1
    assert grid.loc[grid.was_missing, "pickup_count"].item() == 0
    features = build_features(grid)
    assert features.loc[features.location_id == 1, "lag_1"].iloc[2] == 0


def test_global_gaps_are_never_silently_zero_filled():
    data = hourly_fixture(4).filter(pl.col("hour") != pd.Timestamp("2025-01-01 01:00").to_pydatetime())
    with pytest.raises(ValueError, match="Entire clock-hours"):
        build_time_grid(data, missing_policy="zero")


def test_feature_values_do_not_use_target_or_future_counts():
    original = hourly_fixture()
    cutoff = pd.Timestamp("2025-01-09").to_pydatetime()
    changed = original.with_columns(
        pl.when(pl.col("hour") >= cutoff).then(pl.lit(9999, dtype=pl.UInt32))
        .otherwise(pl.col("pickup_count")).alias("pickup_count")
    )
    before = build_features(build_time_grid(original))
    after = build_features(build_time_grid(changed))
    pd.testing.assert_frame_equal(
        before.loc[before.hour <= cutoff, list(FEATURE_COLUMNS)],
        after.loc[after.hour <= cutoff, list(FEATURE_COLUMNS)],
    )


def test_split_uses_timestamps_and_preserves_first_holdout_lags():
    features = build_features(build_time_grid(hourly_fixture()))
    train, validation, test = split_chronologically(features, "2025-01-09", "2025-01-10")
    assert len(train) == len(validation) == len(test) == 48
    assert train.hour.max() < validation.hour.min() <= validation.hour.max() < test.hour.min()
    assert train.hour.min() == pd.Timestamp("2025-01-08")
    assert validation.loc[validation.location_id == 1, "lag_1"].iloc[0] == 191
    assert not train[list(FEATURE_COLUMNS)].isna().any().any()
    baseline = predict_baselines(test)
    np.testing.assert_array_equal(baseline["previous_hour"], test.lag_1)
    np.testing.assert_array_equal(baseline["previous_week"], test.lag_168)


@pytest.mark.parametrize("validation,test", [
    ("2025-01-07", "2025-01-10"), ("2025-01-10", "2025-01-09"),
    ("2025-01-09", "2025-02-01"), ("2025-01-09 00:30", "2025-01-10"),
])
def test_invalid_splits(validation, test):
    with pytest.raises(ValueError):
        split_chronologically(build_features(build_time_grid(hourly_fixture())), validation, test)


@pytest.mark.parametrize("mutation", ["empty", "columns", "duplicate", "null", "dtype", "hour", "zone", "timezone"])
def test_malformed_input(mutation):
    data = hourly_fixture(4)
    if mutation == "empty":
        data = data.head(0)
    elif mutation == "columns":
        data = data.drop("pickup_count")
    elif mutation == "duplicate":
        data = pl.concat([data, data.head(1)])
    elif mutation == "null":
        data = data.with_columns(pl.lit(None, dtype=pl.UInt32).alias("pickup_count"))
    elif mutation == "dtype":
        data = data.with_columns(pl.col("pickup_count").cast(pl.Float64))
    elif mutation == "hour":
        data = data.with_columns(pl.col("hour") + pl.duration(minutes=1))
    elif mutation == "zone":
        data = data.with_columns(pl.lit(0, dtype=pl.Int64).alias("location_id"))
    elif mutation == "timezone":
        data = data.with_columns(pl.col("hour").dt.replace_time_zone("UTC"))
    with pytest.raises(ValueError):
        validate_hourly_input(data)


def test_missing_and_unreadable_files(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_hourly_demand(tmp_path / "missing.parquet")
    path = tmp_path / "bad.parquet"
    path.write_text("not parquet")
    with pytest.raises(ValueError, match="Cannot read"):
        load_hourly_demand(path)
    hourly_fixture().write_parquet(path)
    assert load_hourly_demand(path).height == 480


def test_dst_transition_requires_upstream_timezone_decision():
    data = hourly_fixture(4).with_columns(pl.col("hour") + pl.duration(days=67))
    with pytest.raises(ValueError, match="DST"):
        build_time_grid(data)


def test_nonhourly_feature_grid_and_missing_baseline_rejected():
    grid = build_time_grid(hourly_fixture())
    with pytest.raises(ValueError, match="consistent hourly"):
        build_features(grid.drop(index=1))
    with pytest.raises(ValueError, match="requires finite"):
        predict_baselines(build_features(grid).head(2))
