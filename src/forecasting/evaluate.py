"""Metrics and a validated export contract shared by backtests and forecasts."""

import numpy as np
import pandas as pd

from src.forecasting import MODEL_VERSION
from src.forecasting.features import validate_local_hours

OUTPUT_COLUMNS = [
    "location_id", "forecast_hour", "predicted_demand", "model_name",
    "model_version", "run_id", "prediction_kind", "forecast_issue_time",
    "horizon_hours", "available_through", "actual_demand", "actual_was_missing",
]


def regression_metrics(actual, predicted) -> dict[str, float]:
    actual, predicted = np.asarray(actual, dtype=float), np.asarray(predicted, dtype=float)
    if actual.ndim != 1 or actual.size == 0 or actual.shape != predicted.shape:
        raise ValueError("Metrics require nonempty aligned one-dimensional arrays")
    if not np.isfinite(actual).all() or not np.isfinite(predicted).all():
        raise ValueError("Metrics require finite values")
    if (actual < 0).any() or (predicted < 0).any():
        raise ValueError("Demand and predictions must be nonnegative")
    errors = predicted - actual
    return {"mae": float(np.abs(errors).mean()), "rmse": float(np.sqrt(np.square(errors).mean()))}


def validate_prediction_output(output: pd.DataFrame) -> None:
    if output.empty or output.columns.tolist() != OUTPUT_COLUMNS:
        raise ValueError("Prediction output must be nonempty and match OUTPUT_COLUMNS")
    for name in ("location_id", "horizon_hours"):
        values = output[name]
        if not pd.api.types.is_integer_dtype(values) or values.isna().any() or (values <= 0).any():
            raise ValueError(f"{name} must contain positive integers")
    values = output.predicted_demand
    if not pd.api.types.is_numeric_dtype(values) or not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("predicted_demand must be finite and nonnegative")
    for name in ("forecast_hour", "forecast_issue_time", "available_through"):
        values = output[name]
        if not pd.api.types.is_datetime64_any_dtype(values) or values.isna().any():
            raise ValueError(f"{name} must contain datetimes")
        if values.dt.tz is not None or not values.eq(values.dt.floor("h")).all():
            raise ValueError(f"{name} must contain whole timezone-naive NYC local hours")
        validate_local_hours(pd.DatetimeIndex(values.unique()))
    for name in ("model_name", "model_version", "run_id"):
        if output[name].isna().any() or not output[name].map(lambda value: isinstance(value, str) and bool(value.strip())).all():
            raise ValueError(f"{name} must contain nonempty strings")
    if output.duplicated(["location_id", "forecast_hour", "model_name", "run_id"]).any():
        raise ValueError("Duplicate forecast output keys")
    expected_hour = output.forecast_issue_time + pd.to_timedelta(output.horizon_hours - 1, unit="h")
    if not output.forecast_hour.eq(expected_hour).all():
        raise ValueError("Forecast timestamps do not match their horizons")
    if not output.available_through.eq(output.forecast_issue_time - pd.Timedelta(hours=1)).all():
        raise ValueError("available_through must be the completed hour before issue time")
    kinds = {"rolling_one_step_backtest", "future_from_data_cutoff"}
    if not output.prediction_kind.isin(kinds).all():
        raise ValueError("Unknown prediction_kind")
    backtest = output.prediction_kind.eq("rolling_one_step_backtest")
    actual = output.loc[backtest, "actual_demand"]
    if not np.isfinite(actual.to_numpy(dtype=float)).all() or (actual < 0).any():
        raise ValueError("Backtests require finite nonnegative actuals")
    if not output.loc[backtest, "horizon_hours"].eq(1).all():
        raise ValueError("Observed-lag backtests must have horizon one")
    if not output.loc[backtest, "actual_was_missing"].map(lambda value: isinstance(value, (bool, np.bool_))).all():
        raise ValueError("Backtests must identify zero-filled actuals with booleans")
    if output.loc[~backtest, ["actual_demand", "actual_was_missing"]].notna().any().any():
        raise ValueError("Future forecasts cannot contain unknown future actuals")


def backtest_output(test: pd.DataFrame, predictions: dict[str, np.ndarray], run_id: str) -> pd.DataFrame:
    outputs = []
    for name, values in predictions.items():
        outputs.append(pd.DataFrame({
            "location_id": test.location_id.to_numpy(),
            "forecast_hour": test.hour.to_numpy(), "predicted_demand": values,
            "model_name": name, "model_version": MODEL_VERSION if name == "xgboost" else "persistence-v1",
            "run_id": run_id, "prediction_kind": "rolling_one_step_backtest",
            "forecast_issue_time": test.hour.to_numpy(), "horizon_hours": 1,
            "available_through": (test.hour - pd.Timedelta(hours=1)).to_numpy(),
            "actual_demand": test.pickup_count.to_numpy(),
            "actual_was_missing": test.was_missing.to_numpy(),
        }, columns=OUTPUT_COLUMNS))
    output = pd.concat(outputs, ignore_index=True).sort_values(["forecast_hour", "location_id", "model_name"]).reset_index(drop=True)
    output["actual_demand"] = output["actual_demand"].astype("float64")
    output["actual_was_missing"] = output["actual_was_missing"].astype("boolean")
    validate_prediction_output(output)
    return output


def future_output(future: pd.DataFrame, run_id: str) -> pd.DataFrame:
    output = future.rename(columns={"hour": "forecast_hour"}).assign(
        model_name="xgboost", model_version=MODEL_VERSION, run_id=run_id,
        prediction_kind="future_from_data_cutoff", actual_demand=np.nan,
        actual_was_missing=pd.NA,
    )[OUTPUT_COLUMNS].sort_values(["forecast_hour", "location_id"]).reset_index(drop=True)
    output["actual_was_missing"] = output["actual_was_missing"].astype("boolean")
    validate_prediction_output(output)
    return output


def error_by_zone(output: pd.DataFrame) -> pd.DataFrame:
    frame = output.loc[output.prediction_kind == "rolling_one_step_backtest"].copy()
    frame["absolute_error"] = (frame.predicted_demand - frame.actual_demand).abs()
    frame["squared_error"] = (frame.predicted_demand - frame.actual_demand) ** 2
    summary = frame.groupby(["model_name", "location_id"], as_index=False).agg(
        n=("absolute_error", "size"), mae=("absolute_error", "mean"), mse=("squared_error", "mean"),
    )
    summary["rmse"] = np.sqrt(summary.pop("mse"))
    return summary


def save_comparison_plot(output: pd.DataFrame, path, zone_id: int) -> None:
    """Offline Plotly HTML: total demand plus a zone selected using training only."""
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    figure = make_subplots(rows=2, cols=1, subplot_titles=["All modeled zones (sum)", f"Zone {zone_id} (selected from training)"])
    colors = {"previous_day": "#E69F00", "previous_hour": "#56B4E9", "previous_week": "#CC79A7", "xgboost": "#009E73"}
    actual = output.drop_duplicates(["location_id", "forecast_hour"])
    for row, subset in ((1, actual), (2, actual.loc[actual.location_id == zone_id])):
        series = subset.groupby("forecast_hour").actual_demand.sum()
        figure.add_trace(go.Scatter(x=series.index, y=series, name="actual", legendgroup="actual", line={"color": "black", "width": 2}, showlegend=row == 1), row=row, col=1)
        for name, predictions in output.groupby("model_name", sort=True):
            if row == 2:
                predictions = predictions.loc[predictions.location_id == zone_id]
            series = predictions.groupby("forecast_hour").predicted_demand.sum()
            figure.add_trace(go.Scatter(x=series.index, y=series, name=name, legendgroup=name, line={"color": colors[name], "width": 2 if name == "xgboost" else 1.2}, showlegend=row == 1), row=row, col=1)
    figure.update_layout(title="One-hour-ahead rolling backtest | NYC local time", height=800, template="plotly_white")
    figure.update_yaxes(title_text="Valid recorded pickups")
    figure.write_html(str(path), include_plotlyjs=True, full_html=True)
