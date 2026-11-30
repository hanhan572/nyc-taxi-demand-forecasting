"""NYC Taxi Demand Forecasting dashboard.

Run from the repository root:
    streamlit run src/dashboard/app.py

Data is read from $DASHBOARD_DATA_DIR (default: ./data):
    processed/hourly_demand_*.parquet   (required, real processed TLC data)
    raw/taxi_zone_lookup.csv            (optional, zone names + boroughs)
Model output is read from $DASHBOARD_FORECAST_DIR (default: ./artifacts/forecasting):
    <run>/future_forecasts.parquet      (optional, written by src/forecasting)
    <run>/backtest_predictions.parquet  (optional)
    <run>/model_comparison.csv          (optional)
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

# Make `src.*` importable however the script is launched
# (streamlit run, Docker, or Streamlit's AppTest in CI).
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.dashboard import analytics  # noqa: E402
from src.dashboard.data_loader import (  # noqa: E402
    BACKTEST_FILE,
    COMPARISON_FILE,
    FUTURE_FORECAST_FILE,
    REGENERATE_INSTRUCTIONS,
    ZONE_LOOKUP_RELATIVE,
    file_signature,
    get_data_dir,
    get_forecast_dir,
    list_demand_files,
    list_forecast_runs,
    load_demand_parquet,
    load_forecast_run,
    load_zone_lookup,
    zone_label_map,
)

alt.data_transformers.disable_max_rows()


def _full_width(func) -> dict:
    """Full-width kwargs that work on older and newer Streamlit versions."""
    if "width" in inspect.signature(func).parameters:
        return {"width": "stretch"}
    return {"use_container_width": True}


CHART_WIDTH = _full_width(st.altair_chart)
TABLE_WIDTH = _full_width(st.dataframe)

DEFAULT_ZONE_COUNT = 3
MAX_COMPARE_ZONES = 8


# ---------------------------------------------------------------------------
# Cached loading (re-reads only when the file changes)
# ---------------------------------------------------------------------------


@st.cache_data(show_spinner="Loading taxi demand data...")
def _cached_demand(path_str: str, _sig: tuple) -> pd.DataFrame:
    return load_demand_parquet(Path(path_str))


@st.cache_data
def _cached_zones(path_str: str, _sig: tuple):
    return load_zone_lookup(Path(path_str))


@st.cache_data(show_spinner="Loading model output...")
def _cached_forecast_run(dir_str: str, _sig: tuple) -> dict:
    return load_forecast_run(Path(dir_str))


def get_demand(path: Path) -> pd.DataFrame:
    return _cached_demand(str(path), file_signature(path))


def get_zones():
    path = get_data_dir() / ZONE_LOOKUP_RELATIVE
    if not path.is_file():
        return None
    return _cached_zones(str(path), file_signature(path))


def get_forecast_run(run_dir: Path):
    """Return (run dict or None, error message or None)."""
    sig = tuple(
        file_signature(run_dir / name)
        for name in (FUTURE_FORECAST_FILE, BACKTEST_FILE, COMPARISON_FILE)
        if (run_dir / name).is_file()
    )
    try:
        return _cached_forecast_run(str(run_dir), sig), None
    except Exception as exc:
        return None, f"Model output in `{run_dir}` is invalid and was not displayed: {exc}"


# ---------------------------------------------------------------------------
# Small chart helpers
# ---------------------------------------------------------------------------


def line_chart(data, x, y, x_title, y_title, color=None, color_title=None, dash=None,
               dash_map=None):
    enc = {
        "x": alt.X(x, title=x_title),
        "y": alt.Y(y, title=y_title),
        "tooltip": [alt.Tooltip(x, title=x_title), alt.Tooltip(y, title=y_title, format=",.1f")],
    }
    if color:
        enc["color"] = alt.Color(color, title=color_title)
        enc["tooltip"].insert(0, alt.Tooltip(color, title=color_title))
    if dash:
        # dash_map pins styles explicitly, e.g. {"Observed": [1, 0], "Forecast": [6, 4]}
        scale = (alt.Scale(domain=list(dash_map), range=list(dash_map.values()))
                 if dash_map else alt.Undefined)
        enc["strokeDash"] = alt.StrokeDash(dash, title=color_title, scale=scale)
    st.altair_chart(alt.Chart(data).mark_line().encode(**enc), **CHART_WIDTH)


def bar_chart(data, x, y, x_title, y_title, sort=None, horizontal=False):
    x_enc = alt.X(x, title=x_title, sort=sort)
    y_enc = alt.Y(y, title=y_title, sort=sort if horizontal else None)
    if horizontal:
        x_enc = alt.X(x, title=x_title)
    chart = alt.Chart(data).mark_bar().encode(
        x=x_enc, y=y_enc, tooltip=list(data.columns)
    )
    st.altair_chart(chart, **CHART_WIDTH)


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


def render_overview(df_all_zones: pd.DataFrame, zones, labels):
    st.caption("All taxi zones within the selected date range (observed data).")
    k = analytics.compute_kpis(df_all_zones)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total pickups", f"{k['total_pickups']:,}")
    c2.metric("Unique taxi zones", f"{k['unique_zones']:,}")
    c3.metric("Avg pickups / day", f"{k['avg_daily_pickups']:,.0f}")
    c4.metric(
        "Busiest single hour",
        f"{k['peak_hour_pickups']:,}",
        help=f"Citywide peak hour: {k['peak_hour']:%Y-%m-%d %H:00}",
    )

    st.subheader("Top 10 pickup zones")
    top = analytics.zone_comparison_table(
        df_all_zones, analytics.top_zones(df_all_zones, 10), labels
    )
    bar_chart(top, "total_pickups:Q", "zone:N", "Total pickups", "Taxi zone",
              sort="-x", horizontal=True)

    st.subheader("Demand by borough")
    boroughs = analytics.borough_demand(df_all_zones, zones)
    if boroughs is None:
        st.info(
            "Borough analysis needs the zone lookup file "
            f"`{ZONE_LOOKUP_RELATIVE}` in the data directory. "
            "Run `python src/ingestion/download_data.py` to download it."
        )
    else:
        col_a, col_b = st.columns([2, 1])
        with col_a:
            bar_chart(boroughs, "borough:N", "total_pickups:Q", "Borough",
                      "Total pickups", sort="-y")
        with col_b:
            st.dataframe(boroughs, hide_index=True, **TABLE_WIDTH)


def render_historical(df_selected: pd.DataFrame, freq: str, freq_label: str):
    st.caption("Observed pickups summed across the zones selected in the sidebar.")
    trend = analytics.demand_trend(df_selected, freq)
    line_chart(trend, "time:T", "pickups:Q", "Time", f"Pickups per {freq_label}")


def render_comparison(df_range: pd.DataFrame, zone_ids, labels, freq, freq_label):
    st.caption("Each line is one selected zone. Periods with no observed rows are shown as 0.")
    trend = analytics.zone_trend(df_range, zone_ids, labels, freq)
    line_chart(trend, "time:T", "pickups:Q", "Time", f"Pickups per {freq_label}",
               color="zone:N", color_title="Zone")
    table = analytics.zone_comparison_table(df_range, zone_ids, labels)
    st.dataframe(
        table, hide_index=True, **TABLE_WIDTH,
        column_config={
            "zone": "Zone", "total_pickups": "Total pickups",
            "share_pct": "Share of all pickups (%)",
            "avg_daily_pickups": "Avg pickups / day",
            "peak_hour": st.column_config.DatetimeColumn("Peak hour", format="YYYY-MM-DD HH:00"),
            "peak_hour_pickups": "Pickups in peak hour",
        },
    )


def render_patterns(df_selected: pd.DataFrame):
    st.caption(
        "Averages per calendar day in the selected range, for the selected zones. "
        "Zone-hours with no observed rows count as 0."
    )
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("By hour of day")
        bar_chart(analytics.demand_by_hour_of_day(df_selected),
                  "hour_of_day:O", "avg_pickups:Q", "Hour of day (0-23)", "Avg pickups per day")
    with c2:
        st.subheader("By day of week")
        bar_chart(analytics.demand_by_day_of_week(df_selected),
                  "day_of_week:N", "avg_pickups:Q", "Day of week", "Avg pickups per day",
                  sort=analytics.WEEKDAY_ORDER)

    st.subheader("Hour x weekday heatmap")
    heat = analytics.hour_weekday_heatmap(df_selected)
    chart = alt.Chart(heat).mark_rect().encode(
        x=alt.X("hour_of_day:O", title="Hour of day"),
        y=alt.Y("day_of_week:N", title="Day of week", sort=analytics.WEEKDAY_ORDER),
        color=alt.Color("avg_pickups:Q", title="Avg pickups"),
        tooltip=["day_of_week", "hour_of_day", "avg_pickups"],
    )
    st.altair_chart(chart, **CHART_WIDTH)


FORECAST_COMMAND = """\
python -m src.forecasting.train \\
  --input data/processed/hourly_demand_2025-01.parquet \\
  --output-dir artifacts/forecasting/january_2025"""


def render_forecast(demand: pd.DataFrame, zone_ids, labels, dataset_name: str):
    runs = list_forecast_runs()
    if not runs:
        st.info(
            "**Forecasts unavailable.** No model output found in "
            f"`{get_forecast_dir()}`, so no predictions are shown. "
            "Generate it with the forecasting module (`src/forecasting`):"
        )
        st.code(FORECAST_COMMAND, language="bash")
        return

    run_dir = st.selectbox("Forecast run", runs, format_func=lambda p: p.name or str(p),
                           index=len(runs) - 1)
    run, error = get_forecast_run(run_dir)
    if error:
        st.error(error)
        return
    st.caption(
        f"Model output from `{run_dir}`"
        + (f" · run ID `{run['run_id']}`" if run["run_id"] else "")
        + ". Predictions are model estimates, not observed demand."
    )

    # --- Model performance ---
    st.subheader("Model performance")
    if run["comparison"] is None:
        st.info(f"No `{COMPARISON_FILE}` in this run.")
    else:
        st.dataframe(analytics.model_metrics_table(run["comparison"]),
                     hide_index=True, **TABLE_WIDTH)
        st.caption("MAE / RMSE in pickups per zone-hour, as computed by the forecasting module.")

    forecast_zones = set(run["future"]["location_id"])
    available = [z for z in zone_ids if z in forecast_zones]
    if not available:
        st.warning("This forecast run has no predictions for the zones selected in the sidebar.")
        return
    zone = st.selectbox("Zone", available, format_func=lambda z: labels.get(z, str(z)),
                        key="forecast_zone")

    # --- Backtest: actual vs predicted on the holdout period ---
    if run["backtest"] is not None:
        st.subheader("Holdout backtest: actual vs predicted")
        models = sorted(run["backtest"]["model_name"].unique())
        default = [m for m in ("xgboost", "previous_week") if m in models] or models[:1]
        chosen = st.multiselect("Models", models, default=default, key="backtest_models")
        data = analytics.backtest_actual_vs_predicted(run["backtest"], zone, chosen)
        if data.empty:
            st.info("No backtest rows for this zone.")
        else:
            line_chart(data, "time:T", "pickups:Q", "Hour", "Pickups per hour",
                       color="series:N", color_title="Series")
            st.caption("'Actual' is the observed count stored with each backtest row "
                       "(missing hours were zero-filled by the forecasting module).")

    # --- Future forecast after the data cutoff ---
    st.subheader("Forecast after the data cutoff")
    future_models = sorted(run["future"]["model_name"].unique())
    model = st.selectbox("Forecast model", future_models, key="future_model")
    data = analytics.observed_vs_forecast(demand, run["future"], zone, model)
    line_chart(data, "time:T", "pickups:Q", "Hour", "Pickups per hour",
               color="series:N", color_title="Series", dash="series:N",
               dash_map={"Observed": [1, 0], f"Forecast ({model})": [6, 4]})
    if not (data["series"] == "Observed").any():
        st.caption(f"No observed history from `{dataset_name}` in the 7 days before this "
                   "forecast; pick the dataset the model was trained on.")
    st.caption("Solid = observed pickups. Dashed = model forecast. "
               "No actual values exist yet for future hours.")


def render_assistant():
    st.markdown("### 🤖 LLM Driver Assistant")
    st.info(
        "**Live LLM chat is not connected to the dashboard yet.** "
        "The dashboard does not call any external API and needs no API key."
    )
    try:
        from src.assistant.tools import get_high_demand_zones
    except Exception as exc:  # module missing in image, or import error
        st.warning(f"Assistant module not available in this environment ({type(exc).__name__}).")
        return

    st.markdown("**Offline tool preview** (from `src/assistant/tools.py`)")
    st.warning(
        "These numbers are **MOCK values** hard-coded in the assistant module for testing. "
        "They are NOT model predictions and NOT real demand."
    )
    hour = st.selectbox(
        "Mock forecast hour",
        ["2026-11-23T18:00:00-05:00", "2026-11-23T19:00:00-05:00"],
    )
    try:
        result = get_high_demand_zones(hour, 3)
    except Exception as exc:
        st.error(f"Assistant tool error: {exc}")
        return
    if result.get("status") == "ok":
        st.dataframe(pd.DataFrame(result["zones"]), hide_index=True, **TABLE_WIDTH)
    else:
        st.write(result)


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------


def main():
    st.set_page_config(page_title="NYC Taxi Demand Forecasting", layout="wide")
    st.title("NYC Taxi Demand Forecasting")

    data_dir = get_data_dir()
    files = list_demand_files(data_dir)
    if not files:
        st.error(
            f"No processed demand data found in `{data_dir / 'processed'}`. "
            "The dashboard only displays real processed data."
        )
        st.code(REGENERATE_INSTRUCTIONS, language="bash")
        st.stop()

    # ---- Sidebar filters (shared by all sections) ----
    st.sidebar.header("Filters")
    path = st.sidebar.selectbox("Dataset", files, format_func=lambda p: p.name)
    try:
        demand = get_demand(path)
    except Exception as exc:
        st.error(f"Could not load `{path.name}`: {exc}")
        st.stop()

    zones = get_zones()
    labels = zone_label_map(demand["location_id"].unique(), zones)

    min_day, max_day = demand["hour"].min().date(), demand["hour"].max().date()
    picked = st.sidebar.date_input(
        "Date range", value=(min_day, max_day), min_value=min_day, max_value=max_day
    )
    if not isinstance(picked, (list, tuple)) or len(picked) != 2:
        st.info("Select both a start and an end date in the sidebar.")
        st.stop()
    start, end = picked

    df_range = analytics.filter_demand(demand, start, end)
    if df_range.empty:
        st.warning("No observed pickups in the selected date range.")
        st.stop()

    default_zones = analytics.top_zones(df_range, DEFAULT_ZONE_COUNT)
    zone_ids = st.sidebar.multiselect(
        f"Taxi zones (up to {MAX_COMPARE_ZONES})",
        options=sorted(labels),
        default=default_zones,
        format_func=lambda z: labels[z],
        max_selections=MAX_COMPARE_ZONES,
    )
    freq_label = st.sidebar.radio("Time granularity", ["day", "hour"], horizontal=True)
    freq = "D" if freq_label == "day" else "h"

    st.caption(
        f"Observed NYC TLC yellow taxi pickups · dataset `{path.name}` · "
        f"{start} to {end}"
        + ("" if zones is not None else " · zone names unavailable (lookup file missing)")
    )

    tabs = st.tabs([
        "Overview", "Historical Demand", "Zone Comparison",
        "Time Patterns", "Forecast", "Assistant",
    ])

    with tabs[0]:
        render_overview(df_range, zones, labels)

    df_selected = analytics.filter_demand(df_range, zone_ids=zone_ids)
    for i, renderer in ((1, "historical"), (2, "comparison"), (3, "patterns"), (4, "forecast")):
        with tabs[i]:
            if not zone_ids:
                st.info("Select at least one taxi zone in the sidebar.")
                continue
            if renderer == "historical":
                render_historical(df_selected, freq, freq_label)
            elif renderer == "comparison":
                render_comparison(df_range, zone_ids, labels, freq, freq_label)
            elif renderer == "patterns":
                render_patterns(df_selected)
            else:
                render_forecast(demand, zone_ids, labels, path.name)

    with tabs[5]:
        render_assistant()


main()
