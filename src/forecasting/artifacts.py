"""Versioned, portable artifact contract and explicit forecast availability."""

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from src.forecasting.evaluate import validate_prediction_output
from src.forecasting.features import validate_local_hours

CONTRACT_VERSION = "taxi-forecast-artifacts-v1"
ARTIFACT_FILES = (
    "xgboost.json", "metadata.json", "model_comparison.csv", "error_by_zone.csv",
    "actual_vs_predicted.html", "backtest_predictions.parquet", "backtest_predictions.csv",
    "future_forecasts.parquet", "future_forecasts.csv",
)
PREDICTION_SCHEMA = pa.schema([
    pa.field("location_id", pa.int64(), nullable=False),
    pa.field("forecast_hour", pa.timestamp("us"), nullable=False),
    pa.field("predicted_demand", pa.float64(), nullable=False),
    *[pa.field(name, pa.string(), nullable=False) for name in ("model_name", "model_version", "run_id", "prediction_kind")],
    pa.field("forecast_issue_time", pa.timestamp("us"), nullable=False),
    pa.field("horizon_hours", pa.int64(), nullable=False),
    pa.field("available_through", pa.timestamp("us"), nullable=False),
    pa.field("actual_demand", pa.float64()),
    pa.field("actual_was_missing", pa.bool_()),
])


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def artifact_directory(destination: Path):
    """Publish a complete run by directory rename; never replace prior results."""
    destination = Path(destination)
    require_empty_destination(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".forecast-", dir=destination.parent))
    try:
        yield staging
        staging.rename(destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)  # Only the temporary directory created above.


def require_empty_destination(destination: Path) -> None:
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError("Output directory must be absent or empty; choose a new directory to preserve prior runs")


def write_predictions(frame: pd.DataFrame, path: Path) -> None:
    validate_prediction_output(frame)
    table = pa.Table.from_pandas(frame, schema=PREDICTION_SCHEMA, preserve_index=False, safe=True)
    pq.write_table(table, path)
    frame.to_csv(Path(path).with_suffix(".csv"), index=False)


def load_predictions(path: Path, expected_kind: str | None = None) -> pd.DataFrame:
    path = Path(path)
    if path.suffix == ".parquet":
        if not pq.read_schema(path).equals(PREDICTION_SCHEMA, check_metadata=False):
            raise ValueError("Parquet physical schema does not match the prediction contract")
        frame = pd.read_parquet(path)
    elif path.suffix == ".csv":
        dtypes = {
            "location_id": "int64", "horizon_hours": "int64", "actual_was_missing": "boolean",
            "predicted_demand": "float64", "actual_demand": "float64",
            **{name: "string" for name in ("model_name", "model_version", "run_id", "prediction_kind")},
        }
        frame = pd.read_csv(path, dtype=dtypes)
        for name in ("forecast_hour", "forecast_issue_time", "available_through"):
            frame[name] = pd.to_datetime(frame[name], errors="raise")
    else:
        raise ValueError("Prediction input must be .parquet or .csv")
    validate_prediction_output(frame)
    if expected_kind is not None and not frame.prediction_kind.eq(expected_kind).all():
        raise ValueError(f"Expected only {expected_kind} predictions")
    return frame


def write_manifest(directory: Path, metadata: dict) -> dict:
    files = {}
    for name in ARTIFACT_FILES:
        path = directory / name
        record = {"path": name, "sha256": file_sha256(path), "bytes": path.stat().st_size}
        if path.suffix == ".parquet":
            record["rows"] = pq.read_metadata(path).num_rows
        files[name] = record
    manifest = {
        "contract_version": CONTRACT_VERSION, "run_id": metadata["run_id"],
        "execution_id": metadata["execution_id"], "model_version": metadata["model_version"],
        "timezone": "America/New_York", "datetime_encoding": "timezone-naive local wall time; DST hours rejected",
        "forecast_scope": "historical_from_data_cutoff", "periods": metadata["periods"],
        "prediction_schema": [{"name": field.name, "type": str(field.type), "nullable": field.nullable} for field in PREDICTION_SCHEMA],
        "artifacts": files,
    }
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def load_artifact_run(directory: Path) -> dict:
    """Fail closed on missing, corrupted, or mixed-run files before serving them."""
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("contract_version") != CONTRACT_VERSION or set(manifest.get("artifacts", {})) != set(ARTIFACT_FILES):
        raise ValueError("Unsupported or incomplete artifact manifest")
    for name in ARTIFACT_FILES:
        record = manifest["artifacts"][name]
        path = directory / name
        if record.get("path") != name or not path.is_file() or path.is_symlink():
            raise ValueError(f"Missing or unsafe artifact: {name}")
        if path.stat().st_size != record.get("bytes") or file_sha256(path) != record.get("sha256"):
            raise ValueError(f"Artifact hash mismatch: {name}")
    metadata = json.loads((directory / "metadata.json").read_text())
    if metadata["run_id"] != manifest.get("run_id") or metadata["execution_id"] != manifest.get("execution_id"):
        raise ValueError("Manifest and metadata identify different runs")
    schema = [{"name": field.name, "type": str(field.type), "nullable": field.nullable} for field in PREDICTION_SCHEMA]
    if (manifest.get("prediction_schema") != schema or manifest.get("timezone") != "America/New_York"
            or manifest.get("forecast_scope") != "historical_from_data_cutoff"
            or manifest.get("model_version") != metadata.get("model_version")
            or manifest.get("periods") != metadata.get("periods")):
        raise ValueError("Manifest schema, scope, or period declarations do not match the contract")
    future = load_predictions(directory / "future_forecasts.parquet", "future_from_data_cutoff")
    backtest = load_predictions(directory / "backtest_predictions.parquet", "rolling_one_step_backtest")
    for frame, name in ((future, "future_forecasts.parquet"), (backtest, "backtest_predictions.parquet")):
        if frame.run_id.unique().tolist() != [metadata["run_id"]] or len(frame) != manifest["artifacts"][name].get("rows"):
            raise ValueError("Predictions do not match the declared run or row count")
    if file_sha256(directory / "xgboost.json") != metadata["model_sha256"]:
        raise ValueError("Model does not match metadata")
    return {"metadata": metadata, "manifest": manifest, "future": future, "backtest": backtest,
            "comparison": pd.read_csv(directory / "model_comparison.csv")}


def lookup_available_forecast(future: pd.DataFrame, location_id: int, forecast_hour, *, as_of) -> dict | None:
    """Explicit historical as-of lookup; never extrapolate an unavailable hour."""
    validate_prediction_output(future)
    if not future.prediction_kind.eq("future_from_data_cutoff").all():
        raise ValueError("Forecast lookup cannot use backtest predictions")
    if isinstance(location_id, bool) or not isinstance(location_id, int) or location_id <= 0:
        raise ValueError("location_id must be a positive integer")
    target, issued_by = pd.Timestamp(forecast_hour), pd.Timestamp(as_of)
    validate_local_hours(pd.DatetimeIndex([target, issued_by]))
    rows = future.loc[(future.location_id == location_id) & (future.forecast_hour == target) & (future.forecast_issue_time <= issued_by)]
    if len(rows) > 1:
        raise ValueError("Ambiguous forecast; select one run and model")
    return None if rows.empty else rows.iloc[0].to_dict()
