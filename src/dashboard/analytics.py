"""Pure pandas aggregations used by the dashboard charts.

No Streamlit imports here, so everything is unit-testable.

Note on missing rows: the processed data contains only *observed*
zone-hour combinations. Totals are exact. Per-day averages divide by the
number of calendar days in the selected range, which treats a zone-day with
no rows as zero pickups. This is stated on the dashboard.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

WEEKDAY_ORDER = [
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
]


def filter_demand(
    df: pd.DataFrame,
    start: date | None = None,
    end: date | None = None,
    zone_ids: list[int] | None = None,
) -> pd.DataFrame:
    """Filter by inclusive calendar-date range and optional zone list."""
    mask = pd.Series(True, index=df.index)
    if start is not None:
        mask &= df["hour"] >= pd.Timestamp(start)
    if end is not None:
        mask &= df["hour"] < pd.Timestamp(end) + pd.Timedelta(days=1)
    if zone_ids is not None:
        mask &= df["location_id"].isin(list(zone_ids))
    return df.loc[mask]


def compute_kpis(df: pd.DataFrame) -> dict:
    """Headline numbers for the overview section."""
    if df.empty:
        return {
            "total_pickups": 0, "unique_zones": 0, "start": None, "end": None,
            "days": 0, "avg_daily_pickups": 0.0, "peak_hour": None, "peak_hour_pickups": 0,
        }
    by_hour = df.groupby("hour")["pickup_count"].sum()
    days = int(df["hour"].dt.normalize().nunique())
    total = int(df["pickup_count"].sum())
    return {
        "total_pickups": total,
        "unique_zones": int(df["location_id"].nunique()),
        "start": df["hour"].min(),
        "end": df["hour"].max(),
        "days": days,
        "avg_daily_pickups": total / days if days else 0.0,
        "peak_hour": by_hour.idxmax(),
        "peak_hour_pickups": int(by_hour.max()),
    }


def demand_trend(df: pd.DataFrame, freq: str = "h") -> pd.DataFrame:
    """Total pickups over time for all rows in df (freq 'h' or 'D')."""
    if df.empty:
        return pd.DataFrame(columns=["time", "pickups"])
    out = (
        df.set_index("hour")["pickup_count"]
        .resample(freq).sum()
        .rename("pickups").reset_index()
        .rename(columns={"hour": "time"})
    )
    return out


def zone_trend(
    df: pd.DataFrame, zone_ids: list[int], labels: dict[int, str], freq: str = "D"
) -> pd.DataFrame:
    """Long-format time series per zone for comparison charts.

    Periods with no rows for a zone are filled with 0 so lines are continuous.
    """
    cols = ["time", "zone", "pickups"]
    sub = df[df["location_id"].isin(zone_ids)]
    if sub.empty:
        return pd.DataFrame(columns=cols)
    wide = (
        sub.groupby([pd.Grouper(key="hour", freq=freq), "location_id"])["pickup_count"]
        .sum().unstack("location_id")
    )
    full_index = pd.date_range(wide.index.min(), wide.index.max(), freq=freq)
    wide = wide.reindex(full_index).fillna(0)
    wide.index.name = "time"
    long = wide.reset_index().melt(id_vars="time", var_name="location_id", value_name="pickups")
    long["zone"] = long["location_id"].map(lambda z: labels.get(int(z), str(z)))
    long["pickups"] = long["pickups"].astype("int64")
    return long[cols]


def zone_comparison_table(
    df: pd.DataFrame, zone_ids: list[int], labels: dict[int, str]
) -> pd.DataFrame:
    """Summary table for selected zones, sorted by total pickups."""
    cols = ["zone", "total_pickups", "share_pct", "avg_daily_pickups",
            "peak_hour", "peak_hour_pickups"]
    sub = df[df["location_id"].isin(zone_ids)]
    if sub.empty:
        return pd.DataFrame(columns=cols)
    days = max(int(df["hour"].dt.normalize().nunique()), 1)
    grand_total = df["pickup_count"].sum()
    rows = []
    for zone_id, grp in sub.groupby("location_id"):
        peak = grp.loc[grp["pickup_count"].idxmax()]
        total = int(grp["pickup_count"].sum())
        rows.append({
            "zone": labels.get(int(zone_id), str(zone_id)),
            "total_pickups": total,
            "share_pct": round(100 * total / grand_total, 2) if grand_total else 0.0,
            "avg_daily_pickups": round(total / days, 1),
            "peak_hour": peak["hour"],
            "peak_hour_pickups": int(peak["pickup_count"]),
        })
    return (
        pd.DataFrame(rows, columns=cols)
        .sort_values("total_pickups", ascending=False)
        .reset_index(drop=True)
    )


def top_zones(df: pd.DataFrame, n: int = 10) -> list[int]:
    """Zone IDs with the most pickups."""
    if df.empty:
        return []
    totals = df.groupby("location_id")["pickup_count"].sum()
    return [int(z) for z in totals.sort_values(ascending=False).head(n).index]


def _calendar_days(df: pd.DataFrame) -> pd.DatetimeIndex:
    return pd.date_range(df["hour"].min().normalize(), df["hour"].max().normalize(), freq="D")


def demand_by_hour_of_day(df: pd.DataFrame) -> pd.DataFrame:
    """Average pickups per calendar day for each hour 0-23."""
    cols = ["hour_of_day", "avg_pickups"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    n_days = len(_calendar_days(df))
    totals = df.groupby(df["hour"].dt.hour)["pickup_count"].sum()
    totals = totals.reindex(range(24), fill_value=0)
    return pd.DataFrame({
        "hour_of_day": range(24),
        "avg_pickups": (totals.to_numpy() / n_days).round(1),
    })[cols]


def demand_by_day_of_week(df: pd.DataFrame) -> pd.DataFrame:
    """Average pickups per day for each weekday.

    Divides by how many times each weekday occurs in the date range, so
    months with five Fridays do not inflate Friday.
    """
    cols = ["day_of_week", "avg_pickups", "days_in_range"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    day_counts = pd.Series(_calendar_days(df).day_name()).value_counts()
    totals = df.groupby(df["hour"].dt.day_name())["pickup_count"].sum()
    rows = []
    for day in WEEKDAY_ORDER:
        n = int(day_counts.get(day, 0))
        if n == 0:
            continue
        rows.append({
            "day_of_week": day,
            "avg_pickups": round(float(totals.get(day, 0)) / n, 1),
            "days_in_range": n,
        })
    return pd.DataFrame(rows, columns=cols)


def hour_weekday_heatmap(df: pd.DataFrame) -> pd.DataFrame:
    """Average pickups by (weekday, hour) for a heatmap."""
    cols = ["day_of_week", "hour_of_day", "avg_pickups"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    day_counts = pd.Series(_calendar_days(df).day_name()).value_counts()
    totals = (
        df.groupby([df["hour"].dt.day_name().rename("day_of_week"),
                    df["hour"].dt.hour.rename("hour_of_day")])["pickup_count"]
        .sum().reset_index()
    )
    totals["avg_pickups"] = (
        totals["pickup_count"] / totals["day_of_week"].map(day_counts)
    ).round(1)
    return totals[cols]


def borough_demand(df: pd.DataFrame, zones: pd.DataFrame | None) -> pd.DataFrame | None:
    """Total pickups by borough; None if no zone lookup is available."""
    if zones is None:
        return None
    cols = ["borough", "total_pickups", "zones", "share_pct"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    merged = df.merge(zones[["location_id", "borough"]], on="location_id", how="left")
    merged["borough"] = merged["borough"].fillna("Unknown")
    out = (
        merged.groupby("borough")
        .agg(total_pickups=("pickup_count", "sum"), zones=("location_id", "nunique"))
        .reset_index()
        .sort_values("total_pickups", ascending=False)
    )
    total = out["total_pickups"].sum()
    out["share_pct"] = (100 * out["total_pickups"] / total).round(2) if total else 0.0
    return out[cols].reset_index(drop=True)


OBSERVED_SERIES = "Observed"
LATER_OBSERVED_SERIES = "Observed after cutoff (not used by model)"


def observed_vs_forecast(
    demand: pd.DataFrame,
    forecasts: pd.DataFrame,
    zone_id: int,
    model_name: str,
    history_days: int = 7,
    include_later_actuals: bool = True,
) -> pd.DataFrame:
    """Long table with separate observed, forecast and later-observed series.

    - "Observed": recorded pickups before the first forecast hour (model input period).
    - "Forecast (<model>)": model output only.
    - "Observed after cutoff (not used by model)": recorded pickups inside the
      forecast window, if the selected dataset covers it. Shown for comparison;
      the model never saw these values.
    Series are never merged; hours without recorded rows are not invented.
    """
    cols = ["time", "series", "pickups"]
    fc = forecasts[
        (forecasts["location_id"] == zone_id) & (forecasts["model_name"] == model_name)
    ][["forecast_hour", "predicted_demand"]]
    if fc.empty:
        return pd.DataFrame(columns=cols)
    fc = fc.rename(columns={"forecast_hour": "time", "predicted_demand": "pickups"})
    fc["series"] = f"Forecast ({model_name})"
    cutoff, window_end = fc["time"].min(), fc["time"].max()

    obs = demand[demand["location_id"] == zone_id][["hour", "pickup_count"]]
    obs = obs.rename(columns={"hour": "time", "pickup_count": "pickups"})
    window_start = cutoff - pd.Timedelta(days=history_days)
    before = obs[(obs["time"] >= window_start) & (obs["time"] < cutoff)].copy()
    before["series"] = OBSERVED_SERIES
    parts = [before, fc]
    if include_later_actuals:
        later = obs[(obs["time"] >= cutoff) & (obs["time"] <= window_end)].copy()
        later["series"] = LATER_OBSERVED_SERIES
        parts.append(later)

    out = pd.concat(parts, ignore_index=True)
    out["pickups"] = out["pickups"].astype("float64")
    return out[cols].sort_values(["series", "time"]).reset_index(drop=True)


def backtest_actual_vs_predicted(
    backtest: pd.DataFrame, zone_id: int, model_names: list[str]
) -> pd.DataFrame:
    """Long table: one 'Actual' series plus one series per selected model."""
    cols = ["time", "series", "pickups"]
    sub = backtest[backtest["location_id"] == zone_id]
    if sub.empty:
        return pd.DataFrame(columns=cols)
    actual = (
        sub.groupby("forecast_hour")["actual_demand"].first()
        .rename("pickups").reset_index().rename(columns={"forecast_hour": "time"})
    )
    actual["series"] = "Actual"
    preds = sub[sub["model_name"].isin(model_names)][
        ["forecast_hour", "model_name", "predicted_demand"]
    ].rename(columns={"forecast_hour": "time", "model_name": "series",
                      "predicted_demand": "pickups"})
    out = pd.concat([actual, preds], ignore_index=True)
    out["pickups"] = out["pickups"].astype("float64")
    return out[cols].sort_values(["series", "time"]).reset_index(drop=True)


def model_metrics_table(comparison: pd.DataFrame) -> pd.DataFrame:
    """Wide table: one row per model, MAE/RMSE per partition, sorted by test MAE."""
    wide = comparison.pivot_table(
        index="model_name", columns="partition", values=["mae", "rmse"], aggfunc="first"
    )
    wide.columns = [f"{part}_{metric}" for metric, part in wide.columns]
    order = [c for c in ("validation_mae", "validation_rmse", "test_mae", "test_rmse")
             if c in wide.columns]
    wide = wide[order + [c for c in wide.columns if c not in order]].round(3)
    sort_col = "test_mae" if "test_mae" in wide.columns else wide.columns[0]
    return wide.sort_values(sort_col).reset_index()
