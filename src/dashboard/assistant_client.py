"""Thin, testable adapter between the dashboard and the Assistant API.

The Assistant module (src/assistant, owned by the assistant teammate) exposes:

    query_demand(tool, arguments, *, historical_path=None, forecast_path=None)
    ask_assistant(question, *, historical_path=None, forecast_path=None)

Both return {"status", "code", "answer", "results"} (see docs/assistant_week3.md).
This module only builds requests, converts NYC local times to ISO-8601 with an
offset, and turns unexpected exceptions into the same response shape so the UI
never crashes. No Streamlit imports here.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd

NYC_TZ = "America/New_York"

TOOL_LABELS = {
    "get_hourly_demand": "Pickups in one zone-hour (observed)",
    "get_high_demand_zones": "Busiest zones in a time window (observed)",
    "compare_zones": "Compare zones in a time window (observed)",
    "get_forecast": "Model forecast for one zone-hour",
}

# Demo questions verified by the assistant teammate in docs/assistant_week3.md.
# The first two need the January-March dataset; the forecast answers depend on
# the selected forecast run.
DEMO_QUESTIONS = [
    {
        "label": "Busiest zones on Mar 14, 2025, 6-7 p.m.",
        "tool": "get_high_demand_zones",
        "arguments": {"start_hour": "2025-03-14T18:00:00-04:00",
                      "end_hour": "2025-03-14T19:00:00-04:00", "limit": 3},
    },
    {
        "label": "Compare zones 161 and 236, Feb 28 11 p.m. to Mar 1 1 a.m.",
        "tool": "compare_zones",
        "arguments": {"location_ids": [161, 236],
                      "start_hour": "2025-02-28T23:00:00-05:00",
                      "end_hour": "2025-03-01T01:00:00-05:00"},
    },
    {
        "label": "Model forecast for zone 161 at midnight, Feb 1, 2025",
        "tool": "get_forecast",
        "arguments": {"location_id": 161, "forecast_hour": "2025-02-01T00:00:00-05:00"},
    },
    {
        "label": "Model forecast for zone 161 at 6 p.m., Mar 14, 2025 (expected: not found)",
        "tool": "get_forecast",
        "arguments": {"location_id": 161, "forecast_hour": "2025-03-14T18:00:00-04:00"},
    },
]


class AssistantUnavailable(RuntimeError):
    """The Assistant module cannot be imported in this environment."""


def load_api():
    """Import the Assistant API lazily; raise AssistantUnavailable if missing."""
    try:
        from src.assistant.agent import ask_assistant, query_demand
    except Exception as exc:  # missing module, missing polars, syntax error...
        raise AssistantUnavailable(f"{type(exc).__name__}: {exc}") from None
    return query_demand, ask_assistant


def nyc_iso(day: date, hour: int) -> str:
    """NYC local wall-clock hour -> ISO-8601 string with the correct UTC offset.

    Raises ValueError for hours that do not exist or are ambiguous (DST changes).
    """
    if not 0 <= int(hour) <= 23:
        raise ValueError("hour must be between 0 and 23")
    naive = pd.Timestamp(datetime(day.year, day.month, day.day, int(hour)))
    try:
        local = naive.tz_localize(NYC_TZ, ambiguous="raise", nonexistent="raise")
    except Exception as exc:
        raise ValueError(f"{naive:%Y-%m-%d %H:00} is not a unique NYC local hour (DST change)") from exc
    return local.isoformat()


def build_request(tool: str, *, zone=None, zones=None, start=None, end=None,
                  limit: int = 3, hour=None) -> tuple[str, dict]:
    """Build (tool, arguments) for query_demand from UI values.

    start / end / hour are (date, hour_int) tuples in NYC local time.
    """
    if tool == "get_hourly_demand":
        return tool, {"location_id": int(zone), "hour": nyc_iso(*hour)}
    if tool == "get_forecast":
        return tool, {"location_id": int(zone), "forecast_hour": nyc_iso(*hour)}
    if tool == "get_high_demand_zones":
        return tool, {"start_hour": nyc_iso(*start), "end_hour": nyc_iso(*end), "limit": int(limit)}
    if tool == "compare_zones":
        return tool, {"location_ids": [int(z) for z in zones],
                      "start_hour": nyc_iso(*start), "end_hour": nyc_iso(*end)}
    raise ValueError(f"Unknown tool: {tool}")


def _error(code: str, message: str) -> dict:
    return {"status": "error", "code": code, "answer": message, "results": []}


def run_query(tool: str, arguments: dict, historical_path: Path, forecast_path: Path) -> dict:
    """Call query_demand; never raises."""
    try:
        query_demand, _ = load_api()
    except AssistantUnavailable as exc:
        return {"status": "unavailable", "code": "assistant_unavailable",
                "answer": f"Assistant module not available: {exc}", "results": []}
    try:
        return query_demand(tool, arguments,
                            historical_path=historical_path, forecast_path=forecast_path)
    except Exception as exc:  # defensive: the API is documented not to raise
        return _error("dashboard_error", f"Lookup failed unexpectedly ({type(exc).__name__}).")


def run_question(question: str, historical_path: Path, forecast_path: Path) -> dict:
    """Call ask_assistant (optional OpenAI path); never raises."""
    try:
        _, ask_assistant = load_api()
    except AssistantUnavailable as exc:
        return {"status": "unavailable", "code": "assistant_unavailable",
                "answer": f"Assistant module not available: {exc}", "results": []}
    try:
        return ask_assistant(question, historical_path=historical_path, forecast_path=forecast_path)
    except Exception as exc:
        return _error("dashboard_error", f"Question failed unexpectedly ({type(exc).__name__}).")


def source_labels(response: dict) -> list[str]:
    """Human labels distinguishing observed data from model forecasts."""
    labels = []
    for result in response.get("results", []):
        source = result.get("source")
        if source == "model_forecast":
            kind = result.get("prediction_kind", "")
            label = "Model forecast"
            if kind == "future_from_data_cutoff":
                label += " (historical-cutoff scenario, not live)"
            if result.get("run_id"):
                label += f" · run {result['run_id']}"
        elif source:
            label = "Observed historical data (NYC TLC)"
        else:
            continue
        if label not in labels:
            labels.append(label)
    return labels
