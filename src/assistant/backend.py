"""Read-only storage for observed demand and exported model forecasts."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
import math
import os
from pathlib import Path
import stat
from typing import Protocol

import polars as pl

DEFAULT_HISTORICAL = "data/processed/hourly_demand_2025-01.parquet"
DEFAULT_FORECAST = "artifacts/forecasting/future_forecasts.parquet"
FORECAST_KIND = "future_from_data_cutoff"
MAX_LOCATION_ID = 265


class DataUnavailable(Exception):
    """The configured artifact does not exist."""


class InvalidData(Exception):
    """The configured artifact is unreadable or violates the data contract."""


class DemandBackend(Protocol):
    """Storage contract using timezone-naive NYC local hours."""

    def historical_totals(
        self, start: datetime, end: datetime | None, location_ids: list[int] | None
    ) -> list[dict]:
        """Return pickup totals and observed bucket counts; end=None means one hour."""
        ...

    def forecast(self, location_id: int, hour: datetime) -> dict | None:
        """Return a single exported model prediction with its provenance."""
        ...


def _local_datetime(dtype: pl.DataType) -> bool:
    return isinstance(dtype, pl.Datetime) and dtype.time_zone is None


@contextmanager
def _scan(path: Path, columns: dict, optional: dict | None = None):
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise InvalidData
        frame = pl.scan_parquet(path, glob=False)
        schema = frame.collect_schema()
        if optional and any(name in schema for name in optional):
            columns = {**columns, **optional}
        if any(name not in schema or not accepts(schema[name]) for name, accepts in columns.items()):
            raise InvalidData
        yield frame.select(list(columns))
    except FileNotFoundError as exc:
        raise DataUnavailable from exc
    except (OSError, pl.exceptions.PolarsError) as exc:
        raise InvalidData from exc


@dataclass(frozen=True)
class ParquetBackend:
    historical_path: Path
    forecast_path: Path

    @classmethod
    def from_environment(
        cls, *, historical_path: str | Path | None = None, forecast_path: str | Path | None = None
    ) -> "ParquetBackend":
        if historical_path is None:
            historical_path = os.getenv("TAXI_ASSISTANT_HISTORICAL_PATH") or DEFAULT_HISTORICAL
        if forecast_path is None:
            forecast_path = os.getenv("TAXI_ASSISTANT_FORECAST_PATH") or DEFAULT_FORECAST
        return cls(Path(historical_path), Path(forecast_path))

    def historical_totals(
        self, start: datetime, end: datetime | None, location_ids: list[int] | None
    ) -> list[dict]:
        zone = pl.col("location_id")
        hour = pl.col("hour")
        pickups = pl.col("pickup_count")
        columns = {
            "location_id": lambda dtype: dtype.is_integer(),
            "hour": _local_datetime,
            "pickup_count": lambda dtype: dtype.is_integer(),
        }
        with _scan(self.historical_path, columns) as frame:
            in_window = hour == start if end is None else (hour >= start) & (hour < end)
            frame = frame.filter(in_window)
            if location_ids is not None:
                frame = frame.filter(zone.is_in(location_ids))
            totals = frame.group_by("location_id").agg(
                pickups.cast(pl.UInt64, strict=False).sum().alias("pickup_count"),
                pl.len().alias("observed_hours"),
                hour.n_unique().alias("distinct_hours"),
                (
                    pickups.is_null()
                    | (pickups < 0)
                    | (pickups > 2**32 - 1)
                    | (hour != hour.dt.truncate("1h"))
                ).any().alias("invalid_rows"),
            ).collect()
        if totals.filter(
            ~zone.is_between(1, MAX_LOCATION_ID).fill_null(False)
            | pl.col("invalid_rows")
            | (pl.col("observed_hours") != pl.col("distinct_hours"))
        ).height:
            raise InvalidData
        return totals.select("location_id", "pickup_count", "observed_hours").to_dicts()

    def forecast(self, location_id: int, hour: datetime) -> dict | None:
        columns = {
            "location_id": lambda dtype: dtype.is_integer(),
            "forecast_hour": _local_datetime,
            "predicted_demand": lambda dtype: dtype.is_numeric(),
            "model_name": lambda dtype: dtype == pl.String,
            "model_version": lambda dtype: dtype == pl.String,
            "run_id": lambda dtype: dtype == pl.String,
            "prediction_kind": lambda dtype: dtype == pl.String,
            "forecast_issue_time": _local_datetime,
        }
        provenance_columns = {
            "available_through": _local_datetime,
            "horizon_hours": lambda dtype: dtype.is_integer(),
        }
        with _scan(self.forecast_path, columns, provenance_columns) as frame:
            rows = frame.filter(
                (pl.col("location_id") == location_id)
                & (pl.col("forecast_hour") == hour)
                & (pl.col("prediction_kind") == FORECAST_KIND)
            ).limit(2).collect().to_dicts()
        if not rows:
            return None
        if len(rows) != 1:
            raise InvalidData
        row = rows[0]
        predicted = row.pop("predicted_demand")
        issued = row["forecast_issue_time"]
        if (
            predicted is None or not math.isfinite(predicted) or predicted < 0
            or issued is None or issued > hour
            or issued != issued.replace(minute=0, second=0, microsecond=0)
            or any(not row[name] or not row[name].strip() for name in ("model_name", "model_version", "run_id"))
        ):
            raise InvalidData
        if "available_through" in row:
            through = row["available_through"]
            horizon = row["horizon_hours"]
            if (
                through is None or issued - through != timedelta(hours=1)
                or horizon != (hour - issued) // timedelta(hours=1) + 1
            ):
                raise InvalidData
            row["available_through"] = through.isoformat()
        row["predicted_pickups"] = float(predicted)
        row["forecast_issue_time"] = issued.isoformat()
        return row
