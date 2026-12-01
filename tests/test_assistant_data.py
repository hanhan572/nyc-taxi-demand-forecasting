"""Week 2 query contracts using temporary historical and model Parquet files."""

from datetime import datetime, timedelta

import pandas as pd
import polars as pl
import pytest

from src.assistant.agent import query_demand
from src.assistant.backend import FORECAST_KIND
from src.assistant.queries import compare_zones, get_forecast, get_high_demand_zones, get_hourly_demand
from src.forecasting.evaluate import future_output

HOUR = "2025-01-31T23:00:00-05:00"
NEXT = "2025-02-01T00:00:00-05:00"
END = "2025-02-01T01:00:00-05:00"
BEFORE_COVERAGE = "2025-01-01T00:00:00-05:00"


@pytest.fixture
def historical_file(tmp_path, monkeypatch):
    path = tmp_path / "demand_january_february.parquet"
    pl.DataFrame({
        "location_id": [161, 161, 161, 236, 236, 132],
        "hour": [
            datetime(2025, 1, 31, 23), datetime(2025, 2, 1), datetime(2025, 2, 1, 1),
            datetime(2025, 1, 31, 23), datetime(2025, 2, 1), datetime(2025, 2, 1),
        ],
        "pickup_count": [16, 3, 500, 12, 7, 0],
    }).write_parquet(path)
    monkeypatch.setenv("TAXI_ASSISTANT_HISTORICAL_PATH", str(path))
    return path


@pytest.fixture
def forecast_file(tmp_path, monkeypatch):
    path = tmp_path / "future_forecasts.parquet"
    monkeypatch.setenv("TAXI_ASSISTANT_FORECAST_PATH", str(path))
    return path


def write_forecast(path, **overrides):
    row = {
        "location_id": 161,
        "forecast_hour": datetime(2025, 2, 1),
        "predicted_demand": 15.25,
        "model_name": "xgboost",
        "model_version": "test-version",
        "run_id": "test-run",
        "prediction_kind": FORECAST_KIND,
        "forecast_issue_time": datetime(2025, 2, 1),
    }
    pl.DataFrame([{**row, **overrides}], schema_overrides={
        "predicted_demand": pl.Float64, "forecast_issue_time": pl.Datetime("us"),
    }).write_parquet(path)


def test_hourly_demand_contract_and_utc_conversion(historical_file):
    assert get_hourly_demand(161, "2025-02-01T04:00:00Z") == {
        "status": "ok",
        "source": "historical",
        "timezone": "America/New_York",
        "location_id": 161,
        "hour": HOUR,
        "pickup_count": 16,
    }
    assert get_hourly_demand(132, NEXT)["pickup_count"] == 0
    for result in (get_hourly_demand(1, NEXT), get_hourly_demand(161, BEFORE_COVERAGE)):
        assert result["status"] == "not_found"
        assert "pickup_count" not in result


@pytest.mark.parametrize("zone", [0, 266, -1, True, 161.0, "161", None])
def test_location_validation(zone):
    with pytest.raises(ValueError, match="location_id"):
        get_hourly_demand(zone, HOUR)


@pytest.mark.parametrize("hour", [
    "2025-01-31", "2025-01-31T23:00", "2025-02-30T23:00-05:00",
    "2025-01-31T23:30-05:00", "2025-01-31T23:00-04:60",
    "2025-11-02T01:00-05:00", "2025-11-02T01:00-04:00", None,
])
def test_hour_validation(hour):
    with pytest.raises(ValueError, match="hour"):
        get_hourly_demand(161, hour)


@pytest.mark.parametrize("limit", [0, 11, True, "2"])
def test_ranking_limit_validation(limit):
    with pytest.raises(ValueError, match="limit"):
        get_high_demand_zones(HOUR, END, limit)


@pytest.mark.parametrize("ids", [[161], [161, 161], [1, 2, 3, 4, 5, 6], [161, True], (161, 236)])
def test_comparison_list_validation(ids):
    with pytest.raises(ValueError, match="location_id"):
        compare_zones(ids, HOUR, END)


def test_top_zones_across_month_boundary_excludes_end(historical_file):
    result = get_high_demand_zones(HOUR, END, 2)
    assert result == {
        "source": "historical", "status": "ok", "timezone": "America/New_York",
        "start_hour": HOUR, "end_hour": END,
        "zones": [
            {"location_id": 161, "pickup_count": 19, "observed_hours": 2},
            {"location_id": 236, "pickup_count": 19, "observed_hours": 2},
        ],
    }
    with pytest.raises(ValueError, match="end_hour"):
        get_high_demand_zones(END, HOUR)
    empty = get_high_demand_zones(BEFORE_COVERAGE, "2025-01-01T01:00-05:00")
    assert empty["status"] == "not_found"
    assert empty["zones"] == []


def test_compare_zones_preserves_explicit_zero_and_reports_missing(historical_file):
    result = compare_zones([236, 132, 161, 1], HOUR, END)
    assert result["status"] == "ok"
    assert result["zones"][-1] == {"location_id": 132, "pickup_count": 0, "observed_hours": 1}
    assert [row["location_id"] for row in result["zones"]] == [161, 236, 132]
    assert result["missing_location_ids"] == [1]
    empty = compare_zones([1, 2], HOUR, END)
    assert empty["status"] == "not_found"
    assert empty["missing_location_ids"] == [1, 2]


def test_missing_historical_path(tmp_path, monkeypatch):
    monkeypatch.setenv("TAXI_ASSISTANT_HISTORICAL_PATH", str(tmp_path / "missing.parquet"))
    for result in (
        get_hourly_demand(161, HOUR),
        get_high_demand_zones(HOUR, END),
        compare_zones([161, 236], HOUR, END),
    ):
        assert result["status"] == "unavailable"
        assert result["source"] == "historical"
        assert str(tmp_path) not in result["message"]


def test_corrupt_and_duplicate_historical_data(historical_file):
    rows = pl.read_parquet(historical_file)
    pl.concat([rows, rows]).write_parquet(historical_file)
    assert get_hourly_demand(161, HOUR)["status"] == "error"
    historical_file.write_bytes(b"not parquet")
    assert get_high_demand_zones(HOUR, END)["status"] == "error"


def test_missing_forecast_never_uses_week_one_mock_or_observations(forecast_file, historical_file):
    for hour in (HOUR, "2026-11-23T18:00:00-05:00"):
        result = get_forecast(161, hour)
        assert result["status"] == "unavailable"
        assert result["source"] == "model_forecast"
        assert "predicted_pickups" not in result


def test_reads_model_forecast_and_reports_missing_zone(forecast_file):
    write_forecast(forecast_file)
    assert get_forecast(161, NEXT) == {
        "status": "ok",
        "source": "model_forecast",
        "timezone": "America/New_York",
        "location_id": 161,
        "forecast_hour": NEXT,
        "predicted_pickups": 15.25,
        "model_name": "xgboost",
        "model_version": "test-version",
        "run_id": "test-run",
        "prediction_kind": "future_from_data_cutoff",
        "forecast_issue_time": "2025-02-01T00:00:00",
    }
    assert get_forecast(236, NEXT)["status"] == "not_found"


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -1.0, None])
def test_invalid_forecast_values_are_never_exposed(forecast_file, invalid):
    write_forecast(forecast_file, predicted_demand=invalid)
    result = get_forecast(161, NEXT)
    assert result["status"] == "error"
    assert "predicted_pickups" not in result


def test_backtest_rows_are_excluded_and_forecast_duplicates_are_rejected(forecast_file):
    write_forecast(forecast_file, prediction_kind="rolling_one_step_backtest")
    assert get_forecast(161, NEXT)["status"] == "not_found"
    write_forecast(forecast_file)
    rows = pl.read_parquet(forecast_file)
    pl.concat([rows, rows]).write_parquet(forecast_file)
    assert get_forecast(161, NEXT)["status"] == "error"


def test_public_offline_api_uses_the_selected_artifact(historical_file, tmp_path, monkeypatch):
    monkeypatch.setenv("TAXI_ASSISTANT_HISTORICAL_PATH", str(tmp_path / "missing.parquet"))
    arguments = {"location_ids": [161, 236, 1], "start_hour": HOUR, "end_hour": END}
    answer = query_demand("compare_zones", arguments, historical_path=historical_file)
    assert answer.keys() == {"status", "code", "answer", "results"}
    assert answer["status"] == "ok" and answer["code"] is None
    result, = answer["results"]
    assert result["zones"] == [
        {"location_id": 161, "pickup_count": 19, "observed_hours": 2},
        {"location_id": 236, "pickup_count": 19, "observed_hours": 2},
    ]
    assert result["missing_location_ids"] == [1]
    assert "Zone 161 had 19 pickups" in answer["answer"]
    assert "No observations for location IDs 1." in answer["answer"]
    assert query_demand("compare_zones", arguments)["code"] == "unavailable"


def test_public_offline_api_reports_invalid_requests_and_data(historical_file):
    arguments = {"location_id": 161, "hour": HOUR}
    invalid = query_demand("get_hourly_demand", {**arguments, "historical_path": str(historical_file)})
    assert invalid["status"] == "error" and invalid["code"] == "invalid_request"
    assert str(historical_file) not in invalid["answer"]
    historical_file.write_bytes(b"not parquet")
    invalid = query_demand("get_hourly_demand", arguments)
    assert invalid["status"] == "error" and invalid["code"] == "invalid_data"
    assert "pickup_count" not in invalid["results"][0]


def test_public_api_consumes_the_producer_forecast_export(forecast_file, historical_file):
    issue = datetime(2025, 2, 1)
    exported = future_output(pd.DataFrame({
        "location_id": [161, 161],
        "hour": [issue, issue + timedelta(hours=1)],
        "predicted_demand": [18.5, 15.25],
        "forecast_issue_time": [issue, issue],
        "available_through": [issue - timedelta(hours=1)] * 2,
        "horizon_hours": [1, 2],
    }), "integration-test-run")
    exported.to_parquet(forecast_file, index=False)
    answer = query_demand("get_forecast", {"location_id": 161, "forecast_hour": END})
    assert answer["status"] == "ok"
    assert "Historical-cutoff demonstration" in answer["answer"]
    assert "integration-test-run" in answer["answer"]
    result, = answer["results"]
    assert result["predicted_pickups"] == 15.25
    assert result["forecast_issue_time"] == "2025-02-01T00:00:00"
    assert result["available_through"] == "2025-01-31T23:00:00"
    assert result["horizon_hours"] == 2

    no_match = query_demand("get_forecast", {"location_id": 161, "forecast_hour": HOUR})
    assert no_match["status"] == "not_found"
    assert "predicted_pickups" not in no_match["results"][0]


@pytest.mark.parametrize("metadata", [
    {"available_through": datetime(2025, 1, 31, 23)},
    {"available_through": datetime(2025, 2, 1), "horizon_hours": 1},
    {"available_through": datetime(2025, 1, 31, 23), "horizon_hours": 2},
])
def test_inconsistent_forecast_provenance_is_rejected(forecast_file, metadata):
    write_forecast(forecast_file, **metadata)
    result = query_demand("get_forecast", {"location_id": 161, "forecast_hour": NEXT})
    assert result["code"] == "invalid_data"
    assert "predicted_pickups" not in result["results"][0]
