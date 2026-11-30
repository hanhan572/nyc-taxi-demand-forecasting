"""Validated Week 2 queries for real observations and model artifacts."""

from datetime import datetime
import re

from .backend import DataUnavailable, DemandBackend, InvalidData, MAX_LOCATION_ID, ParquetBackend
from .tools import NY_TIMEZONE

_HOUR_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})")
_TIMEZONE = "America/New_York"
_OBSERVED = "historical"
_FORECAST = "model_forecast"


def _location_id(value: int) -> int:
    if type(value) is not int or not 1 <= value <= MAX_LOCATION_ID:
        raise ValueError(f"location_id must be an integer from 1 to {MAX_LOCATION_ID}")
    return value


def _hour(value: str, field: str) -> datetime:
    if not isinstance(value, str) or not _HOUR_PATTERN.fullmatch(value):
        raise ValueError(f"{field} must be an ISO-8601 datetime with a time zone offset")
    offset = value[-5:]
    if not value.endswith("Z") and (int(offset[:2]) > 23 or int(offset[3:]) > 59):
        raise ValueError(f"{field} has an invalid time zone offset")
    try:
        local = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(NY_TIMEZONE)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must specify a valid datetime") from exc
    if (local.minute, local.second, local.microsecond) != (0, 0, 0):
        raise ValueError(f"{field} must align to a whole NYC local hour")
    if local.utcoffset() != local.replace(fold=1 - local.fold).utcoffset():
        raise ValueError(f"{field} is ambiguous in the NYC local data")
    return local


def _window(start_hour: str, end_hour: str) -> tuple[datetime, datetime]:
    start, end = _hour(start_hour, "start_hour"), _hour(end_hour, "end_hour")
    if end <= start:
        raise ValueError("end_hour must be after start_hour")
    return start, end


def _result(source: str, **context) -> dict:
    return {"source": source, "timezone": _TIMEZONE, **context}


def _read(query, source: str) -> tuple[object, dict]:
    try:
        return query(), {}
    except DataUnavailable:
        return None, {
            "status": "unavailable",
            "message": (
                "The historical demand file is unavailable."
                if source == _OBSERVED else "No model forecast file is available."
            ),
        }
    except InvalidData:
        return None, {"status": "error", "message": "The data file is unreadable or invalid."}


def get_hourly_demand(
    location_id: int, hour: str, *, backend: DemandBackend | None = None
) -> dict:
    """Look up observed pickups for one TLC location and hour."""
    location_id = _location_id(location_id)
    local = _hour(hour, "hour")
    context = _result(_OBSERVED, location_id=location_id, hour=local.isoformat())
    backend = backend if backend is not None else ParquetBackend.from_environment()
    rows, problem = _read(
        lambda: backend.historical_totals(local.replace(tzinfo=None), None, [location_id]),
        _OBSERVED,
    )
    if problem:
        return {**context, **problem}
    if not rows:
        return {**context, "status": "not_found", "message": "No observation for this zone and hour."}
    return {**context, "status": "ok", "pickup_count": rows[0]["pickup_count"]}


def _historical_window(
    start: datetime,
    end: datetime,
    backend: DemandBackend | None,
    location_ids: list[int] | None = None,
) -> dict:
    context = _result(_OBSERVED, start_hour=start.isoformat(), end_hour=end.isoformat(), zones=[])
    if location_ids is not None:
        context["missing_location_ids"] = []
    backend = backend if backend is not None else ParquetBackend.from_environment()
    rows, problem = _read(
        lambda: backend.historical_totals(
            start.replace(tzinfo=None), end.replace(tzinfo=None), location_ids
        ),
        _OBSERVED,
    )
    if problem:
        return {**context, **problem}
    context["zones"] = sorted(rows, key=lambda row: (-row["pickup_count"], row["location_id"]))
    if location_ids is not None:
        present = {row["location_id"] for row in rows}
        context["missing_location_ids"] = [zone for zone in location_ids if zone not in present]
    if not rows:
        return {**context, "status": "not_found", "message": "No observations for this query."}
    return {**context, "status": "ok"}


def get_high_demand_zones(
    start_hour: str, end_hour: str, limit: int = 3, *, backend: DemandBackend | None = None
) -> dict:
    """Rank zones by observed pickups during the half-open NYC local interval."""
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("limit must be an integer from 1 to 10")
    result = _historical_window(*_window(start_hour, end_hour), backend)
    result["zones"] = result["zones"][:limit]
    return result


def compare_zones(
    location_ids: list[int], start_hour: str, end_hour: str, *, backend: DemandBackend | None = None
) -> dict:
    """Compare observed pickup totals for two to five distinct TLC locations."""
    if not isinstance(location_ids, list) or not 2 <= len(location_ids) <= 5:
        raise ValueError("location_ids must contain 2 to 5 zone IDs")
    location_ids = [_location_id(value) for value in location_ids]
    if len(set(location_ids)) != len(location_ids):
        raise ValueError("location_ids must be unique")
    return _historical_window(*_window(start_hour, end_hour), backend, location_ids)


def get_forecast(
    location_id: int, forecast_hour: str, *, backend: DemandBackend | None = None
) -> dict:
    """Look up a model prediction from a separate forecast artifact."""
    location_id = _location_id(location_id)
    local = _hour(forecast_hour, "forecast_hour")
    context = _result(_FORECAST, location_id=location_id, forecast_hour=local.isoformat())
    backend = backend if backend is not None else ParquetBackend.from_environment()
    row, problem = _read(lambda: backend.forecast(location_id, local.replace(tzinfo=None)), _FORECAST)
    if problem:
        return {**context, **problem}
    if row is None:
        return {**context, "status": "not_found", "message": "No model forecast for this zone and hour."}
    return {**row, **context, "status": "ok"}
