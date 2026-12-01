"""Tests for dashboard aggregations (tiny hand-checked SYNTHETIC fixtures)."""

from datetime import date

import pandas as pd
import pytest

from src.dashboard import analytics


@pytest.fixture
def demand():
    # 2025-01-06 is a Monday, 2025-01-07 a Tuesday.
    rows = [
        (161, "2025-01-06 08:00", 10),
        (161, "2025-01-06 09:00", 20),
        (161, "2025-01-07 08:00", 30),
        (237, "2025-01-06 08:00", 5),
        (237, "2025-01-07 18:00", 15),
        (132, "2025-01-07 18:00", 40),
    ]
    df = pd.DataFrame(rows, columns=["location_id", "hour", "pickup_count"])
    df["hour"] = pd.to_datetime(df["hour"])
    return df


LABELS = {161: "161 - Midtown", 237: "237 - UES South", 132: "132 - JFK"}


def test_filter_by_inclusive_dates_and_zones(demand):
    out = analytics.filter_demand(demand, date(2025, 1, 7), date(2025, 1, 7), [161, 237])
    assert sorted(out["pickup_count"]) == [15, 30]
    assert len(analytics.filter_demand(demand, zone_ids=[])) == 0


def test_kpis(demand):
    k = analytics.compute_kpis(demand)
    assert k["total_pickups"] == 120
    assert k["unique_zones"] == 3
    assert k["days"] == 2
    assert k["avg_daily_pickups"] == 60
    assert k["peak_hour"] == pd.Timestamp("2025-01-07 18:00")
    assert k["peak_hour_pickups"] == 55


def test_kpis_empty(demand):
    k = analytics.compute_kpis(demand.iloc[0:0])
    assert k["total_pickups"] == 0 and k["peak_hour"] is None


def test_daily_trend(demand):
    trend = analytics.demand_trend(demand, "D")
    assert trend["pickups"].tolist() == [35, 85]


def test_hourly_trend_fills_gaps_with_zero(demand):
    trend = analytics.demand_trend(demand[demand["location_id"] == 161], "h")
    assert trend["pickups"].sum() == 60
    assert len(trend) == 25  # 06 08:00 .. 07 08:00 inclusive


def test_zone_trend_long_format(demand):
    trend = analytics.zone_trend(demand, [161, 237], LABELS, "D")
    assert set(trend["zone"]) == {"161 - Midtown", "237 - UES South"}
    mid = trend[trend["zone"] == "161 - Midtown"]["pickups"].tolist()
    assert mid == [30, 30]
    assert analytics.zone_trend(demand, [999], LABELS).empty


def test_zone_comparison_table(demand):
    table = analytics.zone_comparison_table(demand, [161, 132], LABELS)
    assert table["zone"].tolist() == ["161 - Midtown", "132 - JFK"]
    assert table["total_pickups"].tolist() == [60, 40]
    assert table["share_pct"].tolist() == [50.0, 33.33]
    assert table.loc[0, "avg_daily_pickups"] == 30.0
    assert table.loc[1, "peak_hour"] == pd.Timestamp("2025-01-07 18:00")


def test_top_zones(demand):
    assert analytics.top_zones(demand, 2) == [161, 132]
    assert analytics.top_zones(demand.iloc[0:0]) == []


def test_hour_of_day_average_per_calendar_day(demand):
    by_hour = analytics.demand_by_hour_of_day(demand)
    assert len(by_hour) == 24
    lookup = dict(zip(by_hour["hour_of_day"], by_hour["avg_pickups"]))
    assert lookup[8] == 22.5      # (10 + 30 + 5) / 2 days
    assert lookup[18] == 27.5     # (15 + 40) / 2 days
    assert lookup[3] == 0.0


def test_day_of_week_normalized_by_occurrences():
    # Jan 1-14 2025: Wednesday occurs twice, Tuesday twice.
    df = pd.DataFrame({
        "location_id": [1, 1, 1],
        "hour": pd.to_datetime(["2025-01-01 10:00", "2025-01-08 10:00", "2025-01-14 10:00"]),
        "pickup_count": [10, 30, 8],
    })
    out = analytics.demand_by_day_of_week(df).set_index("day_of_week")
    assert out.loc["Wednesday", "avg_pickups"] == 20.0
    assert out.loc["Wednesday", "days_in_range"] == 2
    assert out.loc["Tuesday", "avg_pickups"] == 4.0
    assert list(out.index) == analytics.WEEKDAY_ORDER  # all 7 days, in order


def test_heatmap(demand):
    heat = analytics.hour_weekday_heatmap(demand)
    row = heat[(heat["day_of_week"] == "Tuesday") & (heat["hour_of_day"] == 18)]
    assert row["avg_pickups"].iloc[0] == 55.0


def test_borough_demand(demand):
    zones = pd.DataFrame({
        "location_id": [161, 237, 132],
        "borough": ["Manhattan", "Manhattan", "Queens"],
        "zone": ["a", "b", "c"],
    })
    out = analytics.borough_demand(demand, zones)
    assert out["borough"].tolist() == ["Manhattan", "Queens"]
    assert out["total_pickups"].tolist() == [80, 40]
    assert out["zones"].tolist() == [2, 1]
    assert analytics.borough_demand(demand, None) is None


def test_borough_keeps_outside_nyc_separate_from_unknown(demand, tmp_path):
    from src.dashboard.data_loader import load_zone_lookup
    path = tmp_path / "lookup.csv"
    path.write_text(
        "LocationID,Borough,Zone,service_zone\n"
        '161,"Manhattan","Midtown Center","Yellow Zone"\n'
        '237,"Unknown","N/A","N/A"\n'
        '132,"N/A","Outside of NYC","N/A"\n'
    )
    out = analytics.borough_demand(demand, load_zone_lookup(path)).set_index("borough")
    assert out.loc["N/A", "total_pickups"] == 40
    assert out.loc["Unknown", "total_pickups"] == 20


def test_borough_unknown_zone(demand):
    zones = pd.DataFrame({"location_id": [161], "borough": ["Manhattan"], "zone": ["a"]})
    out = analytics.borough_demand(demand, zones)
    assert "Unknown" in out["borough"].tolist()


@pytest.mark.parametrize("func", [
    analytics.demand_by_hour_of_day, analytics.demand_by_day_of_week,
    analytics.hour_weekday_heatmap, analytics.demand_trend,
])
def test_empty_inputs_return_empty_frames(demand, func):
    assert func(demand.iloc[0:0]).empty


def test_observed_vs_forecast_keeps_series_separate(demand):
    forecasts = pd.DataFrame({
        "location_id": [161, 161, 161],
        "forecast_hour": pd.to_datetime(["2025-01-07 09:00", "2025-01-07 10:00",
                                         "2025-01-07 09:00"]),
        "predicted_demand": [25.5, 12.0, 99.0],
        "model_name": ["xgboost", "xgboost", "previous_week"],
    })
    out = analytics.observed_vs_forecast(demand, forecasts, 161, "xgboost")
    assert set(out["series"]) == {"Observed", "Forecast (xgboost)"}
    assert out[out["series"] == "Forecast (xgboost)"]["pickups"].tolist() == [25.5, 12.0]
    # Only history strictly before the first forecast hour is shown as observed.
    assert out[out["series"] == "Observed"]["pickups"].tolist() == [10.0, 20.0, 30.0]
    assert analytics.observed_vs_forecast(demand, forecasts, 237, "xgboost").empty


def test_backtest_actual_vs_predicted():
    backtest = pd.DataFrame({
        "location_id": [161] * 4,
        "forecast_hour": pd.to_datetime(["2025-01-07 09:00"] * 2 + ["2025-01-07 10:00"] * 2),
        "predicted_demand": [8.0, 9.5, 4.0, 6.0],
        "model_name": ["previous_week", "xgboost"] * 2,
        "actual_demand": [10.0, 10.0, 5.0, 5.0],
    })
    out = analytics.backtest_actual_vs_predicted(backtest, 161, ["xgboost"])
    assert out[out["series"] == "Actual"]["pickups"].tolist() == [10.0, 5.0]
    assert out[out["series"] == "xgboost"]["pickups"].tolist() == [9.5, 6.0]
    assert "previous_week" not in set(out["series"])
    assert analytics.backtest_actual_vs_predicted(backtest, 999, ["xgboost"]).empty


def test_model_metrics_table_sorted_by_test_mae():
    comparison = pd.DataFrame({
        "partition": ["validation", "validation", "test", "test"],
        "model_name": ["previous_week", "xgboost"] * 2,
        "n": [5] * 4,
        "mae": [4.15, 3.67, 4.74, 3.89],
        "rmse": [13.56, 11.41, 15.55, 12.04],
    })
    table = analytics.model_metrics_table(comparison)
    assert table["model_name"].tolist() == ["xgboost", "previous_week"]
    assert list(table.columns) == ["model_name", "validation_mae", "validation_rmse",
                                   "test_mae", "test_rmse"]
    assert table.loc[0, "test_rmse"] == 12.04


def test_observed_never_overlaps_forecast_window():
    """An observed row at a forecast hour must not appear in the 'Observed' series."""
    demand = pd.DataFrame({
        "location_id": [161, 161, 161],
        "hour": pd.to_datetime(["2025-01-07 08:00", "2025-01-07 09:00", "2025-01-07 10:00"]),
        "pickup_count": [7, 8, 9],
    })
    forecasts = pd.DataFrame({
        "location_id": [161, 161],
        "forecast_hour": pd.to_datetime(["2025-01-07 09:00", "2025-01-07 10:00"]),
        "predicted_demand": [1.0, 2.0],
        "model_name": ["xgboost", "xgboost"],
    })
    out = analytics.observed_vs_forecast(demand, forecasts, 161, "xgboost")
    observed = out[out["series"] == "Observed"]
    assert observed["time"].tolist() == [pd.Timestamp("2025-01-07 08:00")]



def test_later_observations_are_a_separate_series():
    demand = pd.DataFrame({
        "location_id": [161] * 4,
        "hour": pd.to_datetime(["2025-01-31 22:00", "2025-01-31 23:00",
                                "2025-02-01 00:00", "2025-02-01 01:00"]),
        "pickup_count": [5, 6, 7, 8],
    })
    forecasts = pd.DataFrame({
        "location_id": [161, 161],
        "forecast_hour": pd.to_datetime(["2025-02-01 00:00", "2025-02-01 01:00"]),
        "predicted_demand": [6.5, 7.5],
        "model_name": ["xgboost", "xgboost"],
    })
    out = analytics.observed_vs_forecast(demand, forecasts, 161, "xgboost")
    by = {name: grp["pickups"].tolist() for name, grp in out.groupby("series")}
    assert by[analytics.OBSERVED_SERIES] == [5.0, 6.0]
    assert by[analytics.LATER_OBSERVED_SERIES] == [7.0, 8.0]
    assert by["Forecast (xgboost)"] == [6.5, 7.5]
    hidden = analytics.observed_vs_forecast(demand, forecasts, 161, "xgboost",
                                            include_later_actuals=False)
    assert analytics.LATER_OBSERVED_SERIES not in set(hidden["series"])
