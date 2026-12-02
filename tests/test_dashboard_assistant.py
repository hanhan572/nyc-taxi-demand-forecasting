"""Tests for the dashboard's adapter to the Assistant API (offline, no API key)."""

from datetime import date

import pandas as pd
import pytest

from src.dashboard import assistant_client as ac
from src.dashboard.fixtures import write_fixture, write_forecast_fixture


@pytest.fixture
def paths(tmp_path):
    write_fixture(tmp_path / "data")
    write_forecast_fixture(tmp_path / "run")
    return (tmp_path / "data" / "processed" / "hourly_demand_2025-01.parquet",
            tmp_path / "run" / "future_forecasts.parquet")


# --- NYC time conversion ---------------------------------------------------


@pytest.mark.parametrize("day, hour, expected", [
    (date(2025, 1, 16), 18, "2025-01-16T18:00:00-05:00"),
    (date(2025, 3, 14), 18, "2025-03-14T18:00:00-04:00"),   # after DST start
    (date(2025, 3, 9), 3, "2025-03-09T03:00:00-04:00"),
])
def test_nyc_iso_offsets(day, hour, expected):
    assert ac.nyc_iso(day, hour) == expected


@pytest.mark.parametrize("day, hour", [
    (date(2025, 3, 9), 2),    # does not exist (spring forward)
    (date(2025, 11, 2), 1),   # ambiguous (fall back)
    (date(2025, 1, 1), 24),
])
def test_nyc_iso_rejects_invalid_hours(day, hour):
    with pytest.raises(ValueError):
        ac.nyc_iso(day, hour)


# --- Request building ------------------------------------------------------


def test_build_requests_match_assistant_contract():
    d = date(2025, 1, 6)
    assert ac.build_request("get_hourly_demand", zone=161, hour=(d, 8)) == (
        "get_hourly_demand", {"location_id": 161, "hour": "2025-01-06T08:00:00-05:00"})
    assert ac.build_request("get_forecast", zone=161, hour=(d, 8))[1] == {
        "location_id": 161, "forecast_hour": "2025-01-06T08:00:00-05:00"}
    tool, args = ac.build_request("compare_zones", zones=[161, 237], start=(d, 8), end=(d, 10))
    assert args == {"location_ids": [161, 237], "start_hour": "2025-01-06T08:00:00-05:00",
                    "end_hour": "2025-01-06T10:00:00-05:00"}
    tool, args = ac.build_request("get_high_demand_zones", start=(d, 8), end=(d, 10), limit=2)
    assert args["limit"] == 2 and set(args) == {"start_hour", "end_hour", "limit"}
    with pytest.raises(ValueError):
        ac.build_request("drop_table")


def test_demo_questions_use_known_tools():
    from src.assistant.tool_execution import TOOL_DEFINITIONS
    schemas = {t["name"]: set(t["parameters"]["required"]) for t in TOOL_DEFINITIONS}
    for demo in ac.DEMO_QUESTIONS:
        assert set(demo["arguments"]) == schemas[demo["tool"]]
    assert set(ac.TOOL_LABELS) == set(schemas)


# --- Calls through the real Assistant API ----------------------------------


def test_historical_lookup_matches_dataset(paths):
    historical, forecast = paths
    df = pd.read_parquet(historical)
    row = df[(df.location_id == 161) & (df.hour == "2025-01-06 08:00")].iloc[0]
    tool, args = ac.build_request("get_hourly_demand", zone=161, hour=(date(2025, 1, 6), 8))
    response = ac.run_query(tool, args, historical, forecast)
    assert response["status"] == "ok"
    assert response["results"][0]["pickup_count"] == int(row.pickup_count)
    assert ac.source_labels(response) == ["Observed historical data (NYC TLC)"]


def test_forecast_lookup_keeps_provenance(paths):
    historical, forecast = paths
    tool, args = ac.build_request("get_forecast", zone=161, hour=(date(2025, 1, 9), 2))
    response = ac.run_query(tool, args, historical, forecast)
    assert response["status"] == "ok"
    result = response["results"][0]
    assert result["predicted_pickups"] == 12.0          # fixture value for horizon 3
    assert result["run_id"] == "run-fixture"
    assert result["prediction_kind"] == "future_from_data_cutoff"
    assert ac.source_labels(response) == [
        "Model forecast (historical-cutoff scenario, not live) · run run-fixture"]


def test_missing_files_are_unavailable(tmp_path):
    tool, args = ac.build_request("get_hourly_demand", zone=161, hour=(date(2025, 1, 6), 8))
    response = ac.run_query(tool, args, tmp_path / "nope.parquet", tmp_path / "nope2.parquet")
    assert response["status"] == "unavailable"


def test_question_without_api_key(paths, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    response = ac.run_question("Busiest zones?", *paths)
    assert (response["status"], response["code"]) == ("unavailable", "missing_api_key")


# --- Defensive wrappers ----------------------------------------------------


def test_module_unavailable_is_reported(paths, monkeypatch):
    def broken():
        raise ac.AssistantUnavailable("ModuleNotFoundError: polars")
    monkeypatch.setattr(ac, "load_api", broken)
    assert ac.run_query("get_hourly_demand", {}, *paths)["code"] == "assistant_unavailable"
    assert ac.run_question("hi", *paths)["code"] == "assistant_unavailable"


def test_unexpected_exceptions_do_not_propagate(paths, monkeypatch):
    def boom(*args, **kwargs):
        raise KeyError("unexpected")
    monkeypatch.setattr(ac, "load_api", lambda: (boom, boom))
    assert ac.run_query("get_hourly_demand", {}, *paths)["code"] == "dashboard_error"
    assert ac.run_question("hi", *paths)["code"] == "dashboard_error"
