"""Small reproducible CPU XGBoost model and recursive inference."""

import numpy as np
import pandas as pd
from xgboost import XGBRegressor

from src.forecasting.features import FEATURE_COLUMNS, WARMUP_HOURS, build_features, validate_local_hours

DEFAULT_PARAMETERS = {
    "objective": "reg:squarederror",
    "n_estimators": 200,
    "max_depth": 4,
    "learning_rate": 0.08,
    "min_child_weight": 10,
    "subsample": 0.9,
    "colsample_bytree": 0.9,
    "reg_lambda": 1.0,
    "tree_method": "hist",
    "device": "cpu",
    "n_jobs": 2,
    "random_state": 42,
    "eval_metric": "rmse",
    "early_stopping_rounds": 20,
}


def feature_matrix(frame: pd.DataFrame) -> pd.DataFrame:
    """Keep a stable order; XGBoost handles NaN features natively."""
    matrix = frame.loc[:, list(FEATURE_COLUMNS)].astype(float)
    if np.isinf(matrix.to_numpy()).any():
        raise ValueError("Features contain infinite values")
    return matrix


def train_model(
    train: pd.DataFrame,
    validation: pd.DataFrame,
    parameters: dict | None = None,
) -> XGBRegressor:
    if train.empty or validation.empty or train.hour.max() >= validation.hour.min():
        raise ValueError("Training must strictly precede a nonempty validation period")
    for frame in (train, validation):
        target = frame["pickup_count"].to_numpy(dtype=float)
        if not np.isfinite(target).all() or (target < 0).any():
            raise ValueError("Training and validation targets must be finite and nonnegative")
    model = XGBRegressor(**(DEFAULT_PARAMETERS | (parameters or {})))
    model.fit(
        feature_matrix(train), train["pickup_count"],
        eval_set=[(feature_matrix(validation), validation["pickup_count"])],
        verbose=False,
    )
    return model


def predict_nonnegative(model: XGBRegressor, features: pd.DataFrame) -> np.ndarray:
    predictions = np.asarray(model.predict(feature_matrix(features)), dtype=float)
    if predictions.shape != (len(features),) or not np.isfinite(predictions).all():
        raise ValueError("Model returned invalid predictions")
    return np.maximum(predictions, 0.0)


def recursive_forecast(
    model: XGBRegressor,
    history: pd.DataFrame,
    horizon_hours: int = 24,
) -> pd.DataFrame:
    """Forecast after the dataset cutoff, feeding predictions into future lags.

    This is future relative to the input history, not a claim of live 2026 data.
    All zones must have a complete, common trailing 168-hour history.
    """
    if isinstance(horizon_hours, bool) or not isinstance(horizon_hours, int) or not 1 <= horizon_hours <= 168:
        raise ValueError("horizon_hours must be an integer from 1 through 168")
    columns = ["location_id", "hour", "pickup_count"]
    history = history.loc[:, columns].sort_values(["location_id", "hour"]).copy()
    if history.empty or history.duplicated(["location_id", "hour"]).any():
        raise ValueError("History must be nonempty with unique zone-hour keys")
    if not pd.api.types.is_datetime64_any_dtype(history.hour):
        raise ValueError("History hours must be datetimes")
    validate_local_hours(pd.DatetimeIndex(history.hour))
    if not pd.api.types.is_integer_dtype(history.location_id) or (history.location_id <= 0).any():
        raise ValueError("History locations must be positive integers")
    counts = history["pickup_count"].to_numpy(dtype=float)
    if not np.isfinite(counts).all() or (counts < 0).any():
        raise ValueError("History counts must be finite and nonnegative")
    available_through = history["hour"].max()
    issue_time = available_through + pd.Timedelta(hours=1)
    future_hours = pd.date_range(issue_time, periods=horizon_hours, freq="h")
    validate_local_hours(future_hours)
    zones = np.sort(history["location_id"].unique())
    history = history.groupby("location_id", sort=False).tail(WARMUP_HOURS).reset_index(drop=True)
    expected = pd.date_range(end=available_through, periods=WARMUP_HOURS, freq="h")
    if any(not pd.DatetimeIndex(group.hour).equals(expected) for _, group in history.groupby("location_id")):
        raise ValueError("Each zone requires the same trailing 168 consecutive observed hours")
    history["pickup_count"] = history["pickup_count"].astype(float)
    outputs = []
    for step, forecast_hour in enumerate(future_hours, start=1):
        unknown = pd.DataFrame({"location_id": zones, "hour": forecast_hour, "pickup_count": np.nan})
        working = pd.concat([history, unknown], ignore_index=True)
        future = build_features(working)
        future = future.loc[future.hour == forecast_hour].copy()
        values = predict_nonnegative(model, future)
        outputs.append(pd.DataFrame({
            "location_id": future.location_id.to_numpy(), "hour": forecast_hour,
            "predicted_demand": values, "horizon_hours": step,
            "forecast_issue_time": issue_time, "available_through": available_through,
        }))
        # Only our predictions enter subsequent forecast lags, never future actuals.
        unknown["pickup_count"] = values
        history = pd.concat([history, unknown], ignore_index=True)
        history = history.sort_values(["location_id", "hour"]).groupby("location_id", sort=False).tail(WARMUP_HOURS)
    return pd.concat(outputs, ignore_index=True)
