"""CPU-only model, recursive leakage, metric, and export integration tests."""

import numpy as np
import pandas as pd
import polars as pl
import pytest
from xgboost import XGBRegressor

from src.forecasting.evaluate import (
    OUTPUT_COLUMNS, backtest_output, future_output, regression_metrics,
    validate_prediction_output,
)
from src.forecasting.features import build_features, build_time_grid, split_chronologically
from src.forecasting.model import (
    predict_nonnegative, recursive_forecast, train_model,
)
from src.forecasting.train import resolve_boundaries, run_pipeline


def small_data():
    hours = 240
    times = pd.date_range("2025-01-01", periods=hours, freq="h").to_pydatetime().tolist()
    return pl.DataFrame({
        "location_id": pl.Series([1] * hours + [2] * hours, dtype=pl.Int64),
        "hour": times + times,
        "pickup_count": pl.Series([5 + i % 24 for i in range(hours)] * 2, dtype=pl.UInt32),
    })


def test_metrics_have_known_values():
    metrics = regression_metrics([0, 2, 4], [0, 0, 6])
    assert metrics["mae"] == pytest.approx(4 / 3)
    assert metrics["rmse"] == pytest.approx(np.sqrt(8 / 3))


@pytest.mark.parametrize("actual,predicted", [([], []), ([1], [1, 2]), ([1], [np.nan]), ([-1], [1]), ([1], [-1]), ([[1]], [[1]])])
def test_metrics_reject_invalid_values(actual, predicted):
    with pytest.raises(ValueError):
        regression_metrics(actual, predicted)


def test_model_training_reload_and_nonnegative_predictions(tmp_path):
    features = build_features(build_time_grid(small_data()))
    train, validation, test = split_chronologically(features, "2025-01-09", "2025-01-10")
    # Exercise native missing-feature handling, while targets remain known.
    train.loc[train.index[0], "rolling_mean_3"] = np.nan
    model = train_model(train, validation, {"n_estimators": 8, "early_stopping_rounds": 2})
    expected = predict_nonnegative(model, test)
    assert np.isfinite(expected).all() and (expected >= 0).all()
    model.save_model(tmp_path / "model.json")
    loaded = XGBRegressor()
    loaded.load_model(tmp_path / "model.json")
    np.testing.assert_allclose(expected, predict_nonnegative(loaded, test))
    with pytest.raises(ValueError, match="strictly precede"):
        train_model(validation, train)


class EchoLagModel:
    """The next prediction depends on the prior predicted value."""
    def predict(self, matrix):
        return matrix.lag_1.to_numpy() + 1


def test_recursive_forecast_uses_predictions_instead_of_unknown_actuals():
    grid = build_time_grid(small_data())
    result = recursive_forecast(EchoLagModel(), grid, 3)
    last_actual = grid.loc[grid.location_id == 1, "pickup_count"].iloc[-1]
    np.testing.assert_array_equal(result.loc[result.location_id == 1, "predicted_demand"], last_actual + np.arange(1, 4))
    output = future_output(result, "test-run")
    assert output.forecast_hour.min() == grid.hour.max() + pd.Timedelta(hours=1)
    assert output.actual_demand.isna().all()
    assert output.forecast_issue_time.nunique() == 1
    assert output.horizon_hours.max() == 3
    with pytest.raises(ValueError, match="trailing 168"):
        recursive_forecast(EchoLagModel(), grid.drop(index=grid.index[-1]), 2)


def test_negative_estimates_clipped_and_bad_predictions_rejected():
    class NegativeModel:
        def predict(self, matrix):
            return np.full(len(matrix), -5.0)
    class BadModel:
        def predict(self, matrix):
            return np.full(len(matrix), np.nan)
    features = build_features(build_time_grid(small_data())).tail(2)
    np.testing.assert_array_equal(predict_nonnegative(NegativeModel(), features), [0, 0])
    with pytest.raises(ValueError, match="invalid predictions"):
        predict_nonnegative(BadModel(), features)


@pytest.mark.parametrize("horizon", [0, -1, 169, True, 1.5])
def test_invalid_future_horizons(horizon):
    with pytest.raises(ValueError, match="horizon_hours"):
        recursive_forecast(EchoLagModel(), build_time_grid(small_data()), horizon)


def valid_output():
    test = build_features(build_time_grid(small_data())).tail(4)
    return backtest_output(test, {"xgboost": np.ones(len(test))}, "test-run")


@pytest.mark.parametrize("mutation", ["schema", "negative", "duplicate", "actual", "horizon", "issue", "kind", "null", "fractional_zone", "future_actual", "missing_flag"])
def test_output_contract_rejects_bad_data(mutation):
    frame = valid_output()
    if mutation == "schema":
        frame = frame.drop(columns="model_name")
    elif mutation == "negative":
        frame["predicted_demand"] = -1.0
    elif mutation == "duplicate":
        frame = pd.concat([frame, frame.head(1)])
    elif mutation == "actual":
        frame["actual_demand"] = np.nan
    elif mutation == "horizon":
        frame["horizon_hours"] = 2
    elif mutation == "issue":
        frame["forecast_issue_time"] += pd.Timedelta(hours=1)
    elif mutation == "kind":
        frame["prediction_kind"] = "live"
    elif mutation == "null":
        frame["run_id"] = None
    elif mutation == "fractional_zone":
        frame["location_id"] = 1.5
    elif mutation == "future_actual":
        frame["prediction_kind"] = "future_from_data_cutoff"
    elif mutation == "missing_flag":
        frame["actual_was_missing"] = "false"
    with pytest.raises(ValueError):
        validate_prediction_output(frame)


def test_pipeline_writes_real_aligned_metrics_and_local_model(tmp_path):
    path = tmp_path / "input.parquet"
    small_data().write_parquet(path)
    output_dir = tmp_path / "outputs"
    metadata = run_pipeline(path, output_dir, validation_start="2025-01-09", test_start="2025-01-10", horizon_hours=3, parameters={"n_estimators": 8, "early_stopping_rounds": 2})
    comparison = pd.read_csv(output_dir / "model_comparison.csv")
    test = comparison.loc[comparison.partition == "test"]
    assert set(test.model_name) == {"previous_hour", "previous_day", "previous_week", "xgboost"}
    assert test.n.unique().tolist() == [48]
    backtest = pd.read_parquet(output_dir / "backtest_predictions.parquet")
    assert backtest.columns.tolist() == OUTPUT_COLUMNS
    for name, rows in backtest.groupby("model_name"):
        measured = regression_metrics(rows.actual_demand, rows.predicted_demand)
        assert test.loc[test.model_name == name, "mae"].item() == pytest.approx(measured["mae"])
        assert test.loc[test.model_name == name, "rmse"].item() == pytest.approx(measured["rmse"])
        assert set(zip(rows.location_id, rows.forecast_hour)) == set(zip(backtest.location_id, backtest.forecast_hour))
    assert (output_dir / "xgboost.json").is_file()
    assert (output_dir / "actual_vs_predicted.html").is_file()
    assert metadata["periods"]["train"]["end_exclusive"] == "2025-01-09T00:00:00"
    assert pd.read_parquet(output_dir / "future_forecasts.parquet").actual_demand.isna().all()


def test_multimonth_input_and_test_targets_do_not_change_trained_model(tmp_path):
    data = small_data().with_columns(pl.col("hour") + pl.duration(days=24))
    # This location is only observed in validation/test and must not define the model universe.
    unseen = data.filter((pl.col("location_id") == 1) & (pl.col("hour") >= pd.Timestamp("2025-02-02").to_pydatetime())).with_columns(pl.lit(999, dtype=pl.Int64).alias("location_id"))
    data = pl.concat([data, unseen])
    source = tmp_path / "multimonth.parquet"
    data.write_parquet(source)
    kwargs = dict(validation_start="2025-02-02", test_start="2025-02-03", horizon_hours=1, parameters={"n_estimators": 8, "early_stopping_rounds": 2})
    original = run_pipeline(source, tmp_path / "original", **kwargs)
    changed = data.with_columns(pl.when(pl.col("hour") >= pd.Timestamp("2025-02-03").to_pydatetime()).then(pl.lit(1000, dtype=pl.UInt32)).otherwise(pl.col("pickup_count")).alias("pickup_count"))
    changed.write_parquet(source)
    perturbed = run_pipeline(source, tmp_path / "perturbed", **kwargs)
    assert original["zones"] == perturbed["zones"] == [1, 2]
    assert original["excluded_unseen_zones"] == [999]
    assert original["model_sha256"] == perturbed["model_sha256"]
    assert original["best_iteration_zero_based"] == perturbed["best_iteration_zero_based"]
    assert original["periods"]["train"]["start"] == "2025-02-01T00:00:00"


def test_default_split_boundaries_and_insufficient_history():
    validation, test = resolve_boundaries(small_data())
    assert pd.Timestamp("2025-01-08") < validation < test < pd.Timestamp("2025-01-11")
    with pytest.raises(ValueError, match="173 consecutive"):
        resolve_boundaries(small_data().filter(pl.col("hour") < pd.Timestamp("2025-01-08").to_pydatetime()))
