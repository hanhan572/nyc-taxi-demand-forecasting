"""Validate the shared input contract and build strictly historical features."""

from pathlib import Path
from numbers import Integral
from typing import Iterable

import pandas as pd
import polars as pl

LAGS = (1, 24, 168)
WINDOWS = (3, 24, 168)
WARMUP_HOURS = max(*LAGS, *WINDOWS)
FEATURE_COLUMNS = (
    "location_id", "hour_of_day", "day_of_week", "is_weekend",
    *(f"lag_{lag}" for lag in LAGS),
    *(f"rolling_mean_{window}" for window in WINDOWS),
)


def validate_hourly_input(data: pl.DataFrame) -> None:
    """Reject malformed data rather than silently coercing counts or timestamps."""
    required = {"location_id", "hour", "pickup_count"}
    if not required.issubset(data.columns):
        raise ValueError(f"Missing required columns: {sorted(required - set(data.columns))}")
    if data.is_empty():
        raise ValueError("Hourly demand input is empty")
    schema = data.schema
    if schema["location_id"] != pl.Int64 or schema["pickup_count"] != pl.UInt32:
        raise ValueError("Expected location_id: Int64 and pickup_count: UInt32")
    if not isinstance(schema["hour"], pl.Datetime) or schema["hour"].time_zone is not None:
        raise ValueError("Expected hour: timezone-naive Datetime in NYC local wall time")
    selected = data.select(sorted(required))
    if selected.null_count().to_numpy().sum():
        raise ValueError("Hourly demand input contains nulls")
    if data["location_id"].min() <= 0:
        raise ValueError("location_id must be positive")
    if data.select(pl.struct("location_id", "hour").is_duplicated().any()).item():
        raise ValueError("Duplicate location_id/hour keys")
    if data.filter(pl.col("hour") != pl.col("hour").dt.truncate("1h")).height:
        raise ValueError("hour must be aligned to a whole hour")


def load_hourly_demand(path: Path) -> pl.DataFrame:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Missing hourly demand input: {path}")
    try:
        data = pl.read_parquet(path)
    except Exception as exc:
        raise ValueError(f"Cannot read Parquet input: {path}") from exc
    validate_hourly_input(data)
    return data.select("location_id", "hour", "pickup_count")


def validate_local_hours(hours: pd.DatetimeIndex) -> None:
    """The inherited naive schema cannot faithfully represent DST transitions."""
    if hours.tz is not None or hours.hasnans or not hours.equals(hours.floor("h")):
        raise ValueError("Expected finite whole timezone-naive NYC local hours")
    try:
        hours.tz_localize("America/New_York", ambiguous="raise", nonexistent="raise")
    except Exception as exc:
        raise ValueError(
            "Window crosses an ambiguous/nonexistent NYC DST hour; "
            "the shared naive timestamp schema needs an upstream timezone decision"
        ) from exc


def build_time_grid(
    data: pl.DataFrame,
    *,
    missing_policy: str = "error",
    location_ids: Iterable[int] | None = None,
) -> pd.DataFrame:
    """Complete the global min..max hourly window for a fixed zone universe.

    'zero' explicitly asserts that the source covers the full window and omitted
    combinations represent no *valid recorded* pickups. Globally missing hours
    remain an error even under that assumption. Never forward-fill targets.
    """
    validate_hourly_input(data)
    if missing_policy not in {"error", "zero"}:
        raise ValueError("missing_policy must be 'error' or 'zero'")
    frame = data.to_pandas()
    zones = sorted(set(frame["location_id"] if location_ids is None else location_ids))
    if any(isinstance(zone, bool) or not isinstance(zone, Integral) or zone <= 0 for zone in zones):
        raise ValueError("Zone universe must contain positive integer IDs")
    if not zones or not set(zones).issubset(set(frame["location_id"])):
        raise ValueError("Zone universe must be a nonempty subset of input locations")
    hours = pd.date_range(frame["hour"].min(), frame["hour"].max(), freq="h")
    validate_local_hours(hours)
    if len(zones) * len(hours) > 10_000_000:
        raise ValueError("Time grid exceeds 10 million rows; use a smaller input window")
    if not hours.isin(frame["hour"].unique()).all():
        raise ValueError("Entire clock-hours are missing; verify source coverage before filling")
    index = pd.MultiIndex.from_product([zones, hours], names=["location_id", "hour"])
    grid = frame.set_index(["location_id", "hour"])[["pickup_count"]].reindex(index)
    missing = grid["pickup_count"].isna()
    if missing.any() and missing_policy == "error":
        raise ValueError(
            f"{int(missing.sum())} missing zone-hours; use missing_policy='zero' "
            "only after confirming complete source coverage"
        )
    grid["was_missing"] = missing
    grid["pickup_count"] = grid["pickup_count"].fillna(0).astype("uint32")
    return grid.reset_index()


def build_features(grid: pd.DataFrame) -> pd.DataFrame:
    """Features for target [t,t+1h), issued at t after hour t-1 completes."""
    frame = grid.sort_values(["location_id", "hour"]).reset_index(drop=True).copy()
    if frame.duplicated(["location_id", "hour"]).any():
        raise ValueError("Duplicate zone-hour keys in feature grid")
    intervals = frame.groupby("location_id", sort=False)["hour"].diff().dropna()
    if not intervals.eq(pd.Timedelta(hours=1)).all():
        raise ValueError("Feature input must have a consistent hourly grid")
    frame["hour_of_day"] = frame["hour"].dt.hour
    frame["day_of_week"] = frame["hour"].dt.day_of_week
    frame["is_weekend"] = (frame["day_of_week"] >= 5).astype("int8")
    grouped = frame.groupby("location_id", sort=False)["pickup_count"]
    for lag in LAGS:
        frame[f"lag_{lag}"] = grouped.shift(lag)
    for window in WINDOWS:
        frame[f"rolling_mean_{window}"] = grouped.transform(
            lambda counts: counts.shift(1).rolling(window, min_periods=window).mean()
        )
    return frame


def split_chronologically(
    features: pd.DataFrame,
    validation_start: str | pd.Timestamp,
    test_start: str | pd.Timestamp,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Split by timestamps, sharing boundaries across zones and discarding warmup."""
    validation_start, test_start = pd.Timestamp(validation_start), pd.Timestamp(test_start)
    if any(t.tzinfo is not None or t != t.floor("h") for t in (validation_start, test_start)):
        raise ValueError("Split boundaries must be whole timezone-naive hours")
    first = features["hour"].min() + pd.Timedelta(hours=WARMUP_HOURS)
    if not first < validation_start < test_start <= features["hour"].max():
        raise ValueError("Require nonempty chronological training, validation, and test windows")
    ready = features.loc[features["hour"] >= first].copy()
    train = ready.loc[ready["hour"] < validation_start].copy()
    validation = ready.loc[(ready["hour"] >= validation_start) & (ready["hour"] < test_start)].copy()
    test = ready.loc[ready["hour"] >= test_start].copy()
    if any(part.empty for part in (train, validation, test)):
        raise ValueError("Chronological split produced an empty partition")
    return train, validation, test
