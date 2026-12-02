"""Tests for the Streamlit dashboard (no database, network, or API keys needed).

App tests run against tiny SYNTHETIC fixtures written to tmp_path in the same
file layout the real pipeline produces.
"""

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.dashboard.data_loader import (
    REQUIRED_COLUMNS,
    load_hourly_demand,
    summarize_zone,
    validate_demand,
)
from src.dashboard.fixtures import write_fixture, write_forecast_fixture

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "dashboard" / "app.py"


# --- Week 1 tests (sample data + helpers) ---------------------------------


def test_sample_data_matches_contract():
    df = load_hourly_demand("sample")
    assert list(df.columns) == REQUIRED_COLUMNS
    assert pd.api.types.is_datetime64_any_dtype(df["hour"])
    assert not df.duplicated(subset=["location_id", "hour"]).any()
    assert (df["pickup_count"] >= 0).all()


def test_sample_data_is_deterministic():
    pd.testing.assert_frame_equal(
        load_hourly_demand("sample"), load_hourly_demand("sample")
    )


def test_validate_rejects_missing_column():
    with pytest.raises(ValueError):
        validate_demand(pd.DataFrame({"location_id": [1], "hour": [1]}))


def test_postgres_not_implemented_yet():
    with pytest.raises(NotImplementedError):
        load_hourly_demand("postgres")


def test_unknown_source_rejected():
    with pytest.raises(ValueError):
        load_hourly_demand("csv")


def test_summarize_zone():
    df = pd.DataFrame(
        {
            "location_id": [161, 161, 237],
            "hour": pd.to_datetime(
                ["2025-01-01 08:00", "2025-01-01 09:00", "2025-01-01 08:00"]
            ),
            "pickup_count": [5, 12, 3],
        }
    )
    summary = summarize_zone(df, 161)
    assert summary["total_pickups"] == 17
    assert summary["peak_pickups"] == 12
    assert summary["peak_hour"] == pd.Timestamp("2025-01-01 09:00")


# --- App tests -------------------------------------------------------------


@pytest.fixture
def forecast_dir(tmp_path, monkeypatch):
    """Empty forecast dir so local artifacts/ never leak into tests."""
    path = tmp_path / "forecasting"
    path.mkdir()
    monkeypatch.setenv("DASHBOARD_FORECAST_DIR", str(path))
    return path


@pytest.fixture
def data_dir(tmp_path, monkeypatch, forecast_dir):
    path = tmp_path / "data"
    write_fixture(path)
    monkeypatch.setenv("DASHBOARD_DATA_DIR", str(path))
    return path


def run_app() -> AppTest:
    return AppTest.from_file(str(APP_PATH), default_timeout=60).run()


def test_app_renders_all_sections(data_dir):
    at = run_app()
    assert not at.exception
    assert not at.error
    assert at.title[0].value == "NYC Taxi Demand Forecasting"
    assert [t.label for t in at.tabs] == [
        "Overview", "Historical Demand", "Zone Comparison",
        "Time Patterns", "Forecast", "Assistant",
    ]
    labels = [m.label for m in at.metric]
    assert "Total pickups" in labels and "Unique taxi zones" in labels


def test_app_kpis_match_fixture(data_dir):
    at = run_app()
    expected = load_hourly_demand("sample")["pickup_count"].sum()
    total = next(m for m in at.metric if m.label == "Total pickups")
    assert total.value == f"{expected:,}"
    zones = next(m for m in at.metric if m.label == "Unique taxi zones")
    assert zones.value == "3"


def test_app_default_zones_and_labels(data_dir):
    at = run_app()
    ms = at.sidebar.multiselect[0]
    assert len(ms.value) == 3
    assert "161 - Midtown Center (Manhattan)" in ms.options


def test_app_empty_zone_selection_is_handled(data_dir):
    at = run_app()
    at.sidebar.multiselect[0].set_value([]).run()
    assert not at.exception
    assert any("Select at least one taxi zone" in i.value for i in at.info)


def test_app_hourly_granularity(data_dir):
    at = run_app()
    at.sidebar.radio[0].set_value("hour").run()
    assert not at.exception


def test_app_missing_data_shows_instructions(tmp_path, monkeypatch, forecast_dir):
    monkeypatch.setenv("DASHBOARD_DATA_DIR", str(tmp_path / "empty"))
    at = run_app()
    assert not at.exception
    assert "No processed demand data found" in at.error[0].value
    assert "clean_taxi_data.py" in at.code[0].value
    assert len(at.tabs) == 0


def test_app_missing_zone_lookup_still_works(data_dir):
    (data_dir / "raw" / "taxi_zone_lookup.csv").unlink()
    at = run_app()
    assert not at.exception
    assert any("Borough analysis needs the zone lookup" in i.value for i in at.info)


def test_app_forecast_unavailable_message(data_dir):
    at = run_app()
    assert any("Forecasts unavailable" in i.value for i in at.info)
    assert any("src.forecasting.train" in c.value for c in at.code)


def test_app_shows_forecast_run(data_dir, forecast_dir):
    write_forecast_fixture(forecast_dir / "january_2025")
    at = run_app()
    assert not at.exception
    assert not at.error
    assert not any("Forecasts unavailable" in i.value for i in at.info)
    subheaders = [h.value for h in at.subheader]
    assert "Model performance (held-out periods)" in subheaders
    assert "1 · Backtest: actual vs predicted (held-out test period)" in subheaders
    assert "2 · Historical-cutoff forecast" in subheaders
    metrics = next(d.value for d in at.dataframe if "test_mae" in d.value.columns)
    assert metrics["model_name"].tolist() == ["xgboost", "previous_week"]
    infos = " ".join(i.value for i in at.info)
    assert "Model backtest" in infos
    assert "Forecast issued 2025-01-09 00:00" in infos and "2025-01-08 23:00" in infos
    assert "not a live forecast" in infos
    assert any("Dashed colour = model forecast" in c.value for c in at.caption)
    assert any("zero-filled" in c.value for c in at.caption)


def test_app_provenance_shows_file_name_only(data_dir, forecast_dir):
    write_forecast_fixture(forecast_dir / "january_2025")
    at = run_app()
    table = next(t.value for t in at.table if "Value" in t.value.columns)
    values = table["Value"].tolist()
    assert "hourly_demand_fixture.parquet" in values
    assert not any("/Users/" in v for v in values)
    assert "run-fixture" in values


def test_app_forecast_run_selector_in_sidebar(data_dir, forecast_dir):
    write_forecast_fixture(forecast_dir / "run_a")
    write_forecast_fixture(forecast_dir / "run_b")
    at = run_app()
    selector = next(s for s in at.sidebar.selectbox if s.label == "Forecast run")
    assert list(selector.options) == ["run_a", "run_b"]
    assert selector.value.name == "run_b"


def test_app_rejects_backtest_file_as_future(data_dir, forecast_dir):
    run = forecast_dir / "swapped"
    write_forecast_fixture(run)
    (run / "backtest_predictions.parquet").replace(run / "future_forecasts.parquet")
    at = run_app()
    assert not at.exception
    assert any("prediction_kind" in e.value for e in at.error)


def test_app_rejects_invalid_forecast(data_dir, forecast_dir):
    run = forecast_dir / "bad_run"
    run.mkdir()
    pd.DataFrame({
        "location_id": [161],
        "forecast_hour": pd.to_datetime(["2025-01-09 00:00"]),
        "predicted_demand": [-5.0],
        "model_name": ["xgboost"],
    }).to_parquet(run / "future_forecasts.parquet", index=False)
    at = run_app()
    assert not at.exception
    assert any("is invalid and was not displayed" in e.value for e in at.error)


def test_app_forecast_zone_not_in_run(data_dir, forecast_dir):
    run = forecast_dir / "other_zones"
    run.mkdir()
    pd.DataFrame({
        "location_id": [1],
        "forecast_hour": pd.to_datetime(["2025-01-09 00:00"]),
        "predicted_demand": [5.0],
        "model_name": ["xgboost"],
    }).to_parquet(run / "future_forecasts.parquet", index=False)
    at = run_app()
    assert not at.exception
    assert any("no predictions for the zones selected" in w.value for w in at.warning)


def test_app_assistant_demo_uses_real_api(data_dir, forecast_dir):
    write_forecast_fixture(forecast_dir / "run")
    at = run_app()
    at.button(key="demo_2").click().run()          # forecast for zone 161, Feb 1 00:00
    response = at.session_state["assistant_response"]
    assert not at.exception
    assert response["status"] == "not_found"       # fixture run covers Jan 9 only
    at.button(key="assistant_run").click().run()   # default structured lookup
    assert at.session_state["assistant_response"]["status"] in {"ok", "not_found"}
    assert not any("MOCK" in w.value for w in at.warning)


def test_app_assistant_question_without_api_key(data_dir, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    at = run_app()
    at.text_input(key="assistant_question").input("Which zones were busiest?").run()
    at.button(key="assistant_ask").click().run()
    assert not at.exception
    response = at.session_state["assistant_response"]
    assert (response["status"], response["code"]) == ("unavailable", "missing_api_key")
    assert any("Status: **unavailable**" in w.value for w in at.warning)


def test_app_assistant_module_missing(data_dir, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "src.assistant.agent", None)  # import now fails
    at = run_app()
    at.button(key="demo_0").click().run()
    assert not at.exception
    assert at.session_state["assistant_response"]["code"] == "assistant_unavailable"
