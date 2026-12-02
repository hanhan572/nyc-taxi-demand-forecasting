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
import os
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
from src.dashboard import assistant_client as ac  # noqa: E402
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


# Fixed styles so every chart uses the same visual language:
# observed data = grey, models = fixed colours, forecasts = dashed.
OBSERVED_COLOR = "#9e9e9e"
MODEL_COLORS = {
    "xgboost": "#e45756", "previous_week": "#4c78a8",
    "previous_day": "#f58518", "previous_hour": "#54a24b",
}
FALLBACK_COLORS = ["#b279a2", "#72b7b2", "#eeca3b", "#ff9da6"]


def model_color(name: str, index: int = 0) -> str:
    return MODEL_COLORS.get(name, FALLBACK_COLORS[index % len(FALLBACK_COLORS)])


def series_chart(data, styles: dict, x_title: str, y_title: str, rule=None):
    """Line chart with explicit colour/dash/width per series.

    styles: {series_name: (color, dash_pattern, stroke_width)}
    rule:   optional (timestamp, label) drawn as a vertical line, e.g. the data cutoff.
    """
    names = [n for n in styles if n in set(data["series"])]
    if not names:
        st.info("No data to chart for this selection.")
        return
    enc = dict(
        x=alt.X("time:T", title=x_title),
        y=alt.Y("pickups:Q", title=y_title),
        color=alt.Color("series:N", title="Series",
                        scale=alt.Scale(domain=names, range=[styles[n][0] for n in names])),
        strokeDash=alt.StrokeDash("series:N", title="Series",
                                  scale=alt.Scale(domain=names, range=[styles[n][1] for n in names])),
        strokeWidth=alt.StrokeWidth("series:N", legend=None,
                                    scale=alt.Scale(domain=names, range=[styles[n][2] for n in names])),
        tooltip=[alt.Tooltip("series:N", title="Series"), alt.Tooltip("time:T", title=x_title),
                 alt.Tooltip("pickups:Q", title=y_title, format=",.1f")],
    )
    chart = alt.Chart(data[data["series"].isin(names)]).mark_line().encode(**enc)
    if rule is not None:
        when, label = rule
        marker = pd.DataFrame({"time": [when], "label": [label]})
        line = alt.Chart(marker).mark_rule(color=OBSERVED_COLOR, strokeDash=[2, 2]).encode(x="time:T")
        text = alt.Chart(marker).mark_text(align="left", dx=4, dy=-6, color=OBSERVED_COLOR).encode(
            x="time:T", y=alt.value(0), text="label:N")
        chart = chart + line + text
    st.altair_chart(chart, **CHART_WIDTH)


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


def _fmt_time(value) -> str:
    return "unknown" if value is None or pd.isna(value) else f"{pd.Timestamp(value):%Y-%m-%d %H:%M}"


def render_provenance(prov: dict):
    with st.expander("Run provenance (from the forecasting module's metadata)"):
        periods = prov.get("periods") or {}
        rows = [
            ("Run ID", prov.get("run_id")),
            ("Model version", prov.get("model_version")),
            ("Artifact contract", prov.get("contract_version")),
            ("Forecast scope", prov.get("forecast_scope")),
            ("Training input file", prov.get("input_file")),
            ("Input SHA-256", (prov.get("input_sha256") or "")[:16] or None),
            ("Missing-hour policy", prov.get("missing_policy")),
            ("Run created (UTC)", prov.get("created_at_utc")),
        ] + [
            (f"{name.title()} period",
             f"{p.get('start', '?')} to {p.get('end_exclusive', '?')} (end exclusive)")
            for name, p in periods.items() if isinstance(p, dict)
        ]
        st.table(pd.DataFrame(
            [(k, str(v)) for k, v in rows if v not in (None, "")], columns=["Field", "Value"]
        ).set_index("Field"))
        for key, title in (("backtest_setting", "Backtest setting"),
                           ("future_setting", "Forecast setting"),
                           ("availability_assumption", "Availability assumption"),
                           ("zero_fill_assumption", "Zero-fill assumption")):
            if prov.get(key):
                st.caption(f"**{title}:** {prov[key]}")


def render_forecast(demand: pd.DataFrame, zone_ids, labels, dataset_name: str, run_dir):
    if run_dir is None:
        st.info(
            "**Forecasts unavailable.** No model output found in "
            f"`{get_forecast_dir()}`, so no predictions are shown. "
            "Generate it with the forecasting module (`src/forecasting`):"
        )
        st.code(FORECAST_COMMAND, language="bash")
        return

    run, error = get_forecast_run(run_dir)
    if error:
        st.error(error)
        return
    prov = run["provenance"]
    issue, through = prov["forecast_issue_time"], prov["available_through"]
    st.caption(
        f"Model output from run `{prov['run_id'] or run_dir.name}`"
        + (f" · {prov['model_version']}" if prov.get("model_version") else "")
        + (f" · trained on `{prov['input_file']}`" if prov.get("input_file") else "")
        + ". Predictions are model estimates, not observed demand."
    )
    render_provenance(prov)

    # --- Model performance ---
    st.subheader("Model performance (held-out periods)")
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

    # --- 1) Backtest ---
    if run["backtest"] is not None:
        st.subheader("1 · Backtest: actual vs predicted (held-out test period)")
        st.info(
            "**Model backtest.** One-step-ahead predictions on the held-out test period: "
            "for each hour the model had the actual previous hour available. "
            "This is how the metrics above were computed."
        )
        models = sorted(run["backtest"]["model_name"].unique())
        default = [m for m in ("xgboost", "previous_week") if m in models] or models[:1]
        chosen = st.multiselect("Models", models, default=default, key="backtest_models")
        data = analytics.backtest_actual_vs_predicted(run["backtest"], zone, chosen)
        styles = {"Actual": (OBSERVED_COLOR, [1, 0], 3)}
        styles.update({m: (model_color(m, i), [1, 0], 1.5) for i, m in enumerate(models)})
        series_chart(data, styles, "Hour", "Pickups per hour")
        zero_filled = 0
        if "actual_was_missing" in run["backtest"].columns:
            sub = run["backtest"][run["backtest"]["location_id"] == zone]
            zero_filled = int(sub.drop_duplicates("forecast_hour")["actual_was_missing"].fillna(False).sum())
        st.caption(
            "Grey 'Actual' is the observed count stored with each backtest row."
            + (f" {zero_filled} hour(s) in this zone had no recorded pickups and were "
               "zero-filled by the forecasting module." if zero_filled else "")
        )

    # --- 2) Historical-cutoff forecast ---
    st.subheader("2 · Historical-cutoff forecast")
    st.info(
        f"**Forecast issued {_fmt_time(issue)}** using data through the hour starting "
        f"{_fmt_time(through)}. Horizon {prov.get('horizon_min')}–{prov.get('horizon_max')} h "
        f"({_fmt_time(prov['forecast_start'])} to {_fmt_time(prov['forecast_end'])}). "
        "This is a historical scenario, **not a live forecast**."
    )
    future_models = sorted(run["future"]["model_name"].unique())
    model = st.selectbox("Forecast model", future_models, key="future_model")
    data = analytics.observed_vs_forecast(demand, run["future"], zone, model)
    styles = {
        analytics.OBSERVED_SERIES: (OBSERVED_COLOR, [1, 0], 2),
        f"Forecast ({model})": (model_color(model), [6, 4], 2.5),
        analytics.LATER_OBSERVED_SERIES: (OBSERVED_COLOR, [2, 3], 2),
    }
    cutoff_rule = (prov["forecast_start"], "forecast issued") if prov.get("forecast_start") is not None else None
    series_chart(data, styles, "Hour", "Pickups per hour", rule=cutoff_rule)
    has_before = (data["series"] == analytics.OBSERVED_SERIES).any()
    has_after = (data["series"] == analytics.LATER_OBSERVED_SERIES).any()
    notes = ["Solid grey = observed pickups before the cutoff (model input period).",
             "Dashed colour = model forecast."]
    if has_after:
        notes.append(f"Dotted grey = pickups later observed in `{dataset_name}`; "
                     "the model never saw them. Shown for comparison only.")
    else:
        notes.append("Select a dataset covering the forecast window to compare with later observations.")
    if not has_before:
        notes.append(f"No observed history from `{dataset_name}` in the 7 days before the cutoff.")
    st.caption(" ".join(notes))


STATUS_BOX = {
    "ok": st.success, "not_found": st.info, "clarification": st.info,
    "unavailable": st.warning, "error": st.error,
}


def show_assistant_response(response: dict):
    box = STATUS_BOX.get(response.get("status"), st.info)
    code = f" · `{response['code']}`" if response.get("code") else ""
    box(f"Status: **{response.get('status')}**{code}")
    st.text(response.get("answer", ""))
    labels = ac.source_labels(response)
    if labels:
        st.caption("Source: " + " · ".join(labels))
    if response.get("results"):
        with st.expander("Structured result (JSON)"):
            st.json(response["results"])


def _hour_picker(key: str, label: str, default_day, default_hour: int):
    c1, c2 = st.columns([2, 1])
    day = c1.date_input(f"{label} date", value=default_day, key=f"{key}_day")
    hour = c2.selectbox(f"{label} hour (NYC)", list(range(24)), index=default_hour,
                        key=f"{key}_hour", format_func=lambda h: f"{h:02d}:00")
    return day, hour


def render_assistant(dataset_path: Path, run_dir, zone_ids, labels, default_day):
    st.markdown("### 🤖 LLM Driver Assistant")
    st.caption(
        "Answers come from the Assistant module (`src/assistant`). Numbers are read from the "
        f"selected dataset `{dataset_path.name}` and, for forecasts, from the selected run"
        + (f" `{run_dir.name}`" if run_dir is not None else " (none selected)")
        + ". The language model only chooses which lookup to run; it never produces the numbers."
    )
    historical_path = dataset_path
    forecast_path = (run_dir / FUTURE_FORECAST_FILE) if run_dir is not None \
        else get_forecast_dir() / FUTURE_FORECAST_FILE

    # --- Demo questions (verified in docs/assistant_week3.md) ---
    st.markdown("**Demo questions** (one click, offline)")
    cols = st.columns(2)
    for i, demo in enumerate(ac.DEMO_QUESTIONS):
        if cols[i % 2].button(demo["label"], key=f"demo_{i}"):
            st.session_state["assistant_response"] = ac.run_query(
                demo["tool"], demo["arguments"], historical_path, forecast_path)

    # --- Structured lookup ---
    with st.expander("Structured lookup (offline, no API key)", expanded=False):
        tool = st.selectbox("Lookup", list(ac.TOOL_LABELS), format_func=ac.TOOL_LABELS.get,
                            key="assistant_tool")
        zone_options = sorted(labels)
        default_zone = zone_ids[0] if zone_ids else zone_options[0]
        try:
            if tool in ("get_hourly_demand", "get_forecast"):
                zone = st.selectbox("Zone", zone_options, index=zone_options.index(default_zone),
                                    format_func=lambda z: labels[z], key="assistant_zone")
                hour = _hour_picker("assistant_hour", "Hour", default_day, 18)
                request = ac.build_request(tool, zone=zone, hour=hour)
            else:
                window_start = _hour_picker("assistant_start", "Start", default_day, 18)
                window_end = _hour_picker("assistant_end", "End (exclusive)", default_day, 19)
                if tool == "compare_zones":
                    zones = st.multiselect("Zones", zone_options, default=zone_ids[:3],
                                           format_func=lambda z: labels[z], key="assistant_zones")
                    request = ac.build_request(tool, zones=zones, start=window_start, end=window_end)
                else:
                    limit = st.number_input("Number of zones", 1, 10, 3, key="assistant_limit")
                    request = ac.build_request(tool, start=window_start, end=window_end, limit=limit)
        except ValueError as exc:
            request = None
            st.warning(str(exc))
        if st.button("Run lookup", key="assistant_run", disabled=request is None):
            st.session_state["assistant_response"] = ac.run_query(
                *request, historical_path, forecast_path)

    # --- Optional natural-language mode ---
    with st.expander("Ask in natural language (optional, uses the OpenAI API)", expanded=False):
        if not os.getenv("OPENAI_API_KEY"):
            st.caption("`OPENAI_API_KEY` is not set in this environment, so this mode will report "
                       "itself unavailable. Set it in your shell before starting Streamlit; never "
                       "put keys in files or the repository.")
        question = st.text_input("Question", key="assistant_question",
                                 placeholder="Which zones were busiest on March 14 from 6 to 7 p.m.?")
        if st.button("Ask", key="assistant_ask"):
            st.session_state["assistant_response"] = ac.run_question(
                question, historical_path, forecast_path)

    response = st.session_state.get("assistant_response")
    if response:
        st.markdown("**Answer**")
        show_assistant_response(response)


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

    st.sidebar.header("Model output")
    runs = list_forecast_runs()
    run_dir = None
    if runs:
        run_dir = st.sidebar.selectbox("Forecast run", runs, index=len(runs) - 1,
                                       format_func=lambda p: p.name or str(p))
    else:
        st.sidebar.caption("No forecast runs found.")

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
                render_forecast(demand, zone_ids, labels, path.name, run_dir)

    with tabs[5]:
        render_assistant(path, run_dir, zone_ids, labels, end)


main()
