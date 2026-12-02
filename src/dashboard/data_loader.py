"""Data loading for the Streamlit dashboard.

This module has no Streamlit imports so it can be tested and reused on its own.

Shared hourly-demand contract (see data/README.md):

    location_id (int), hour (datetime, NYC local, timezone-naive), pickup_count (int >= 0)

Sources
-------
- "parquet": real processed NYC TLC data written by
  src/transformation/clean_taxi_data.py or process_multiple_months.py.
- "sample": small SYNTHETIC dataset for automated tests and demos only.
  It is NOT real NYC TLC data and must always be labeled as such.
- "postgres": placeholder until the database module is integrated.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = ["location_id", "hour", "pickup_count"]
# Minimum columns read from the forecasting module's prediction exports
# (src/forecasting/evaluate.py OUTPUT_COLUMNS on feature/xgboost-forecasting).
FORECAST_COLUMNS = ["location_id", "forecast_hour", "predicted_demand", "model_name"]
COMPARISON_COLUMNS = ["partition", "model_name", "n", "mae", "rmse"]
ZONE_LOOKUP_COLUMNS = ["LocationID", "Borough", "Zone"]

DEFAULT_DATA_DIR = Path("data")
DEFAULT_DEMAND_FILENAME = "hourly_demand_2025-01.parquet"
ZONE_LOOKUP_RELATIVE = Path("raw") / "taxi_zone_lookup.csv"
# Forecasting module writes one directory per run, e.g.
# artifacts/forecasting/january_2025/{future_forecasts,backtest_predictions}.parquet
DEFAULT_FORECAST_DIR = Path("artifacts") / "forecasting"
FUTURE_FORECAST_FILE = "future_forecasts.parquet"
BACKTEST_FILE = "backtest_predictions.parquet"
COMPARISON_FILE = "model_comparison.csv"
METADATA_FILE = "metadata.json"
MANIFEST_FILE = "manifest.json"
# prediction_kind values written by src/forecasting (contract taxi-forecast-artifacts-v1)
FUTURE_KIND = "future_from_data_cutoff"
BACKTEST_KIND = "rolling_one_step_backtest"

_DEMAND_FILE_PATTERN = re.compile(
    r"^hourly_demand_\d{4}-\d{2}(_to_\d{4}-\d{2})?\.parquet$"
)

REGENERATE_INSTRUCTIONS = """\
Generate the processed data with the existing pipeline scripts (repository root):

  # single month (default dashboard input)
  python src/ingestion/download_data.py --year 2025 --month 1
  python src/transformation/clean_taxi_data.py --year 2025 --month 1

  # optional combined multi-month file
  python -m src.ingestion.download_multiple_months --year 2025 --months 1 2 3
  python -m src.transformation.process_multiple_months --year 2025 --months 1 2 3
"""

SAMPLE_DATA_LABEL = (
    "SAMPLE DATA: synthetic values generated in code for development only. "
    "These are NOT real NYC TLC pickup counts."
)

# Zone names verified against the official TLC taxi_zone_lookup.csv.
SAMPLE_ZONES = {
    132: "JFK Airport (Queens)",
    161: "Midtown Center (Manhattan)",
    237: "Upper East Side South (Manhattan)",
}

# Rough synthetic daily scale per zone (purely illustrative).
_SAMPLE_SCALE = {132: 180, 161: 260, 237: 140}


class DataNotFoundError(FileNotFoundError):
    """Raised when an expected data file does not exist."""


class EmptyDataError(ValueError):
    """Raised when a data file exists but contains no rows."""


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def get_data_dir() -> Path:
    """Data directory, overridable with DASHBOARD_DATA_DIR (used in Docker)."""
    return Path(os.getenv("DASHBOARD_DATA_DIR", str(DEFAULT_DATA_DIR)))


def get_forecast_dir() -> Path:
    """Forecast artifact directory, overridable with DASHBOARD_FORECAST_DIR."""
    return Path(os.getenv("DASHBOARD_FORECAST_DIR", str(DEFAULT_FORECAST_DIR)))


def list_demand_files(data_dir: Path | None = None) -> list[Path]:
    """Return processed hourly-demand Parquet files, default month first."""
    processed = Path(data_dir or get_data_dir()) / "processed"
    if not processed.is_dir():
        return []
    files = [
        p for p in processed.iterdir()
        if p.is_file() and _DEMAND_FILE_PATTERN.match(p.name)
    ]
    # Default file first, then the rest alphabetically.
    return sorted(files, key=lambda p: (p.name != DEFAULT_DEMAND_FILENAME, p.name))


def file_signature(path: Path) -> tuple[str, float, int]:
    """Cache key that changes when the file is regenerated."""
    stat = Path(path).stat()
    return (str(Path(path).resolve()), stat.st_mtime, stat.st_size)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_demand(df: pd.DataFrame, allow_empty: bool = False) -> pd.DataFrame:
    """Check the shared data contract and return a clean, sorted copy."""
    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns: {missing}")

    if df.empty:
        if allow_empty:
            return df[REQUIRED_COLUMNS].copy()
        raise EmptyDataError("Demand data contains no rows")

    if df[REQUIRED_COLUMNS].isnull().any().any():
        raise ValueError("Demand data contains null values")

    if not pd.api.types.is_datetime64_any_dtype(df["hour"]):
        raise TypeError("Column 'hour' must be a datetime type")

    if getattr(df["hour"].dt, "tz", None) is not None:
        raise TypeError("Column 'hour' must be timezone-naive (NYC local time)")

    for col in ("location_id", "pickup_count"):
        if not pd.api.types.is_integer_dtype(df[col]):
            raise TypeError(f"Column '{col}' must be an integer type")

    if (df["location_id"] <= 0).any():
        raise ValueError("location_id must be positive")

    if (df["pickup_count"] < 0).any():
        raise ValueError("pickup_count must be non-negative")

    if (df["hour"] != df["hour"].dt.floor("h")).any():
        raise ValueError("Column 'hour' must be aligned to whole hours")

    if df.duplicated(subset=["location_id", "hour"]).any():
        raise ValueError("Duplicate (location_id, hour) keys found")

    out = df[REQUIRED_COLUMNS].copy()
    out["location_id"] = out["location_id"].astype("int64")
    out["pickup_count"] = out["pickup_count"].astype("int64")
    out["hour"] = out["hour"].astype("datetime64[ns]")
    return out.sort_values(["location_id", "hour"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Real data
# ---------------------------------------------------------------------------


def load_demand_parquet(path: Path) -> pd.DataFrame:
    """Load and validate a processed hourly-demand Parquet file."""
    path = Path(path)
    if not path.is_file():
        raise DataNotFoundError(
            f"Demand file not found: {path}\n\n{REGENERATE_INSTRUCTIONS}"
        )
    df = pd.read_parquet(path, columns=None)
    if df.empty:
        raise EmptyDataError(f"Demand file has no rows: {path}")
    return validate_demand(df)


def load_zone_lookup(path: Path | None = None) -> pd.DataFrame | None:
    """Load TLC zone names/boroughs; return None if the file is unavailable."""
    path = Path(path) if path else get_data_dir() / ZONE_LOOKUP_RELATIVE
    if not path.is_file():
        return None
    # keep_default_na=False: the TLC file uses literal "N/A" (e.g. zone 265,
    # borough "N/A", zone "Outside of NYC"). pandas would otherwise turn it
    # into NaN and merge it with zone 264 ("Unknown").
    zones = pd.read_csv(path, keep_default_na=False, dtype=str)
    missing = [c for c in ZONE_LOOKUP_COLUMNS if c not in zones.columns]
    if missing:
        raise ValueError(f"Zone lookup missing columns: {missing}")
    zones = zones.rename(
        columns={"LocationID": "location_id", "Borough": "borough", "Zone": "zone"}
    )[["location_id", "borough", "zone"]]
    zones["location_id"] = zones["location_id"].astype("int64")
    for col in ("borough", "zone"):
        zones[col] = zones[col].str.strip().replace("", "Unknown")
    return zones.drop_duplicates("location_id").reset_index(drop=True)


def zone_label_map(
    location_ids, zones: pd.DataFrame | None
) -> dict[int, str]:
    """Human-readable labels such as '161 - Midtown Center (Manhattan)'."""
    lookup = {}
    if zones is not None:
        lookup = {
            int(r.location_id): f"{r.zone} ({r.borough})"
            for r in zones.itertuples(index=False)
        }
    return {
        int(z): f"{int(z)} - {lookup.get(int(z), 'Unknown zone')}"
        for z in location_ids
    }


# ---------------------------------------------------------------------------
# Forecasts (optional, read-only model output files)
# ---------------------------------------------------------------------------


def _check_hours(series: pd.Series, name: str) -> None:
    if not pd.api.types.is_datetime64_any_dtype(series):
        raise TypeError(f"Column '{name}' must be a datetime type")
    if getattr(series.dt, "tz", None) is not None:
        raise TypeError(f"Column '{name}' must be timezone-naive (NYC local time)")
    if (series != series.dt.floor("h")).any():
        raise ValueError(f"Column '{name}' must be aligned to whole hours")


def _check_non_negative(values: pd.Series, name: str) -> pd.Series:
    numbers = pd.to_numeric(values, errors="coerce").astype("float64")
    if numbers.isnull().any() or not np.isfinite(numbers).all() or (numbers < 0).any():
        raise ValueError(f"{name} must be finite and non-negative")
    return numbers


def validate_forecasts(
    df: pd.DataFrame, require_actuals: bool = False, expected_kind: str | None = None
) -> pd.DataFrame:
    """Validate prediction exports (future forecasts or backtests).

    Never fills, shifts, or alters predicted values; invalid files are rejected.
    When the file carries ``prediction_kind`` it must equal ``expected_kind``, so a
    backtest file can never be displayed as a future forecast (or vice versa).
    """
    required = FORECAST_COLUMNS + (["actual_demand"] if require_actuals else [])
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"Forecast data missing columns: {missing}")
    if df.empty:
        raise EmptyDataError("Forecast data contains no rows")
    if df[FORECAST_COLUMNS].isnull().any().any():
        raise ValueError("Forecast data contains null values")
    if not pd.api.types.is_integer_dtype(df["location_id"]) or (df["location_id"] <= 0).any():
        raise ValueError("location_id must contain positive integers")
    _check_hours(df["forecast_hour"], "forecast_hour")

    if expected_kind is not None and "prediction_kind" in df.columns:
        kinds = set(df["prediction_kind"].astype(str).unique())
        if kinds != {expected_kind}:
            raise ValueError(f"Expected prediction_kind '{expected_kind}', found {sorted(kinds)}")
    for name in ("forecast_issue_time", "available_through"):
        if name in df.columns:
            _check_hours(df[name], name)

    out = df.copy()
    out["predicted_demand"] = _check_non_negative(df["predicted_demand"], "predicted_demand")
    if require_actuals:
        out["actual_demand"] = _check_non_negative(df["actual_demand"], "actual_demand")
    out["location_id"] = out["location_id"].astype("int64")
    out["forecast_hour"] = out["forecast_hour"].astype("datetime64[ns]")
    out["model_name"] = out["model_name"].astype(str)
    for name in ("forecast_issue_time", "available_through"):
        if name in out.columns:
            out[name] = out[name].astype("datetime64[ns]")
    for name in ("model_version", "run_id", "prediction_kind"):
        if name in out.columns:
            out[name] = out[name].astype(str)

    key = ["location_id", "forecast_hour", "model_name"] + (
        ["run_id"] if "run_id" in out.columns else []
    )
    if out.duplicated(subset=key).any():
        raise ValueError("Duplicate forecast keys found")
    return out.sort_values(["model_name", "location_id", "forecast_hour"]).reset_index(drop=True)


def validate_model_comparison(df: pd.DataFrame) -> pd.DataFrame:
    """Validate model_comparison.csv (partition, model_name, n, mae, rmse)."""
    missing = [c for c in COMPARISON_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Model comparison missing columns: {missing}")
    if df.empty:
        raise EmptyDataError("Model comparison contains no rows")
    out = df[COMPARISON_COLUMNS].copy()
    for col in ("mae", "rmse", "n"):
        out[col] = _check_non_negative(out[col], col)
    out["n"] = out["n"].astype("int64")
    return out


def list_forecast_runs(base: Path | None = None) -> list[Path]:
    """Run directories (base itself or its subdirectories) with future forecasts."""
    base = Path(base or get_forecast_dir())
    if not base.is_dir():
        return []
    candidates = [base] + sorted(p for p in base.iterdir() if p.is_dir())
    return [p for p in candidates if (p / FUTURE_FORECAST_FILE).is_file()]


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path.name} is not valid JSON") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return data


def _single(frame: pd.DataFrame, column: str):
    if column not in frame.columns:
        return None
    values = frame[column].dropna().unique()
    return values[0] if len(values) == 1 else None


def build_provenance(future: pd.DataFrame, metadata: dict | None, manifest: dict | None) -> dict:
    """Display-safe provenance for one run (file names only, no local paths)."""
    meta = metadata or {}
    man = manifest or {}
    issue = _single(future, "forecast_issue_time")
    through = _single(future, "available_through")
    periods = meta.get("periods") or man.get("periods") or {}
    input_path = meta.get("input_path")
    return {
        "run_id": _single(future, "run_id") or meta.get("run_id") or man.get("run_id"),
        "model_version": _single(future, "model_version") or meta.get("model_version"),
        "contract_version": meta.get("contract_version") or man.get("contract_version"),
        "forecast_scope": man.get("forecast_scope"),
        "forecast_issue_time": pd.Timestamp(issue) if issue is not None else None,
        "available_through": pd.Timestamp(through) if through is not None else None,
        "horizon_min": int(future["horizon_hours"].min()) if "horizon_hours" in future else None,
        "horizon_max": int(future["horizon_hours"].max()) if "horizon_hours" in future else None,
        "forecast_start": future["forecast_hour"].min(),
        "forecast_end": future["forecast_hour"].max(),
        "input_file": Path(input_path).name if input_path else None,
        "input_sha256": meta.get("input_sha256"),
        "created_at_utc": meta.get("created_at_utc"),
        "missing_policy": meta.get("missing_policy"),
        "periods": periods if isinstance(periods, dict) else {},
        "backtest_setting": meta.get("backtest_setting"),
        "future_setting": meta.get("future_setting"),
        "availability_assumption": meta.get("availability_assumption"),
        "zero_fill_assumption": meta.get("zero_fill_assumption"),
    }


def load_forecast_run(run_dir: Path) -> dict:
    """Load one forecasting run. Future forecasts are required; the rest optional.

    Returns {"future", "backtest", "comparison", "run_id", "provenance"}.
    """
    run_dir = Path(run_dir)
    future_path = run_dir / FUTURE_FORECAST_FILE
    if not future_path.is_file():
        raise DataNotFoundError(f"No {FUTURE_FORECAST_FILE} in {run_dir}")
    future = validate_forecasts(pd.read_parquet(future_path), expected_kind=FUTURE_KIND)

    backtest = None
    if (run_dir / BACKTEST_FILE).is_file():
        backtest = validate_forecasts(
            pd.read_parquet(run_dir / BACKTEST_FILE),
            require_actuals=True, expected_kind=BACKTEST_KIND,
        )

    comparison = None
    if (run_dir / COMPARISON_FILE).is_file():
        comparison = validate_model_comparison(pd.read_csv(run_dir / COMPARISON_FILE))

    metadata = _read_json(run_dir / METADATA_FILE)
    manifest = _read_json(run_dir / MANIFEST_FILE)

    run_ids = future["run_id"].unique().tolist() if "run_id" in future.columns else []
    run_id = run_ids[0] if len(run_ids) == 1 else None
    for name, doc in (("metadata.json", metadata), ("manifest.json", manifest)):
        if run_id and doc and doc.get("run_id") and doc["run_id"] != run_id:
            raise ValueError(f"{name} run_id {doc['run_id']} does not match predictions ({run_id})")
    if backtest is not None and run_id and "run_id" in backtest.columns:
        if set(backtest["run_id"].unique()) != {run_id}:
            raise ValueError("Backtest predictions come from a different run")

    return {
        "future": future,
        "backtest": backtest,
        "comparison": comparison,
        "run_id": run_id,
        "provenance": build_provenance(future, metadata, manifest),
    }


def load_forecasts(path: Path | None = None) -> pd.DataFrame | None:
    """Return validated future forecasts from one file, or None if absent."""
    path = Path(path) if path else get_forecast_dir() / FUTURE_FORECAST_FILE
    if not path.is_file():
        return None
    return validate_forecasts(pd.read_parquet(path))


# ---------------------------------------------------------------------------
# Synthetic sample (tests / demos only)
# ---------------------------------------------------------------------------


def load_sample_demand(
    start: str = "2025-01-06",
    days: int = 3,
    seed: int = 706,
) -> pd.DataFrame:
    """Return a small, deterministic SYNTHETIC hourly-demand dataset."""
    rng = np.random.default_rng(seed)
    hours = pd.date_range(start=start, periods=days * 24, freq="h")
    hour_of_day = hours.hour.to_numpy()

    # Two-peak daily shape (morning + evening), low overnight.
    shape = (
        0.15
        + 0.6 * np.exp(-((hour_of_day - 8) ** 2) / 6)
        + 0.8 * np.exp(-((hour_of_day - 18) ** 2) / 8)
    )

    frames = []
    for location_id, scale in _SAMPLE_SCALE.items():
        noise = rng.normal(1.0, 0.08, size=len(hours)).clip(0.7, 1.3)
        counts = np.round(scale * shape * noise).astype("int64")
        frames.append(
            pd.DataFrame(
                {
                    "location_id": location_id,
                    "hour": hours,
                    "pickup_count": counts,
                }
            )
        )

    df = pd.concat(frames, ignore_index=True)
    df["location_id"] = df["location_id"].astype("int64")
    return validate_demand(df)


def _load_from_postgres() -> pd.DataFrame:
    """Placeholder for the database integration (not implemented yet)."""
    raise NotImplementedError(
        "PostgreSQL loading is not implemented yet. "
        "Use source='parquet' until the database module is integrated."
    )


def load_hourly_demand(source: str = "parquet", path: Path | None = None) -> pd.DataFrame:
    """Load hourly demand from the requested source."""
    if source == "parquet":
        return load_demand_parquet(
            Path(path) if path else get_data_dir() / "processed" / DEFAULT_DEMAND_FILENAME
        )
    if source == "sample":
        return load_sample_demand()
    if source == "postgres":
        return validate_demand(_load_from_postgres())
    raise ValueError(f"Unknown data source: {source!r}")


def summarize_zone(df: pd.DataFrame, location_id: int) -> dict:
    """Return simple summary statistics for one zone (Week 1 helper)."""
    zone = df[df["location_id"] == location_id]
    if zone.empty:
        raise ValueError(f"No data for location_id={location_id}")

    peak_row = zone.loc[zone["pickup_count"].idxmax()]
    by_hour_of_day = zone.groupby(zone["hour"].dt.hour)["pickup_count"].mean()

    return {
        "total_pickups": int(zone["pickup_count"].sum()),
        "peak_hour": peak_row["hour"],
        "peak_pickups": int(peak_row["pickup_count"]),
        "busiest_hour_of_day": int(by_hour_of_day.idxmax()),
        "hours_covered": int(zone["hour"].nunique()),
    }
