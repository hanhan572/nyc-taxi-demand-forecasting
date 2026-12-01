
"""Join observed NYC taxi pickups with NOAA daily weather."""

import json
from datetime import date, timedelta
from pathlib import Path

import polars as pl

TAXI_PATH = Path(
    "data/processed/hourly_demand_2025-01_to_2025-03.parquet"
)
WEATHER_PATH = Path(
    "data/raw/noaa_central_park_2025_q1.csv"
)
OUTPUT_PATH = Path(
    "data/processed/weather_taxi_daily_2025_q1.csv"
)
REPORT_PATH = Path(
    "data/processed/weather_taxi_summary_2025_q1.json"
)

START = date(2025, 1, 1)
END = date(2025, 3, 31)


def analyze(taxi_path=TAXI_PATH, weather_path=WEATHER_PATH):
    taxi_path = Path(taxi_path)
    weather_path = Path(weather_path)

    if not taxi_path.is_file():
        raise FileNotFoundError(taxi_path)
    if not weather_path.is_file():
        raise FileNotFoundError(weather_path)

    taxi = pl.scan_parquet(taxi_path)
    required_taxi = {"location_id", "hour", "pickup_count"}
    if not required_taxi.issubset(taxi.collect_schema().names()):
        raise ValueError("Taxi schema is invalid")

    # Aggregate recorded taxi pickups across all zones by date.
    daily_taxi = (
        taxi.select("hour", "pickup_count")
        .with_columns(
            pl.col("hour").dt.date().alias("date")
        )
        .group_by("date")
        .agg(
            pl.col("pickup_count").sum().alias("daily_pickups")
        )
        .sort("date")
        .collect()
    )

    weather = pl.read_csv(
        weather_path,
        schema_overrides={
            "DATE": pl.String,
            "PRCP": pl.Float64,
            "TMAX": pl.Float64,
            "TMIN": pl.Float64,
        },
        null_values=["", "M"],
    )

    required_weather = {
    "STATION",
    "DATE",
    "PRCP",
    "PRCP_ATTRIBUTES",
    "TMAX",
    "TMIN",
    }
    if not required_weather.issubset(weather.collect_schema().names()):
        raise ValueError("Weather schema is invalid")

    if weather["DATE"].n_unique() != weather.height:
        raise ValueError("Duplicate NOAA dates")

    if not (weather["STATION"] == "USW00094728").all():
        raise ValueError("Unexpected weather station")

    if weather["DATE"].null_count():
        raise ValueError("NOAA contains missing dates")

    if weather["PRCP"].drop_nulls().min() is not None:
        if weather["PRCP"].drop_nulls().min() < 0:
            raise ValueError("Negative precipitation is invalid")

    if (weather["TMAX"].null_count() == 0 and weather["TMIN"].null_count() == 0 and (weather["TMAX"] < weather["TMIN"]).any()):
        raise ValueError("NOAA TMAX must not be below TMIN")

    weather = weather.select(
        pl.col("DATE")
        .str.strptime(pl.Date, "%Y-%m-%d")
        .alias("date"),
        pl.col("PRCP").alias("precipitation_mm"),
        pl.col("TMAX").alias("tmax_c"),
        pl.col("TMIN").alias("tmin_c"),
        pl.col("PRCP_ATTRIBUTES").alias("precipitation_attributes"),
    )

    # Left join: do not silently drop taxi days with missing weather.
    joined = daily_taxi.join(weather, on="date", how="left").sort("date")

    expected_days = (END - START).days + 1
    if joined.height != expected_days:
        raise ValueError("Unexpected number of taxi dates")

    if joined["date"].min() != START or joined["date"].max() != END:
        raise ValueError("Taxi date coverage is incomplete")

    if joined["daily_pickups"].null_count():
        raise ValueError("Missing daily taxi counts")

    # A missing precipitation value is unknown, not a dry day.
    usable = joined.filter(
        pl.col("precipitation_mm").is_not_null()
    ).with_columns(
        (pl.col("precipitation_mm") > 0).alias("rainy_day")
    )

    if usable.is_empty():
        raise ValueError("No usable NOAA precipitation observations")

    comparison = (
        usable.group_by("rainy_day")
        .agg(
            pl.len().alias("days"),
            pl.col("daily_pickups").mean().alias("mean_pickups"),
            pl.col("daily_pickups").sum().alias("total_pickups"),
        )
        .sort("rainy_day")
    )

    summary = {
        "sources": [
            "NYC TLC Yellow Taxi",
            "NOAA NCEI Daily Summaries, USW00094728",
        ],
        "period": "2025-01-01 to 2025-03-31",
        "joined_days": joined.height,
        "days_with_precipitation_data": usable.height,
        "days_missing_precipitation": joined.height - usable.height,
        "total_taxi_pickups": int(joined["daily_pickups"].sum()),
        "rainy_vs_dry": comparison.to_dicts(),
        "interpretation": (
            "Descriptive association only; a single weather station "
            "does not represent all NYC zones. A reported trace amount "
            "of precipitation may be classified as dry when PRCP is 0."
        ),
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    joined.write_csv(OUTPUT_PATH)
    REPORT_PATH.write_text(
        json.dumps(summary, indent=2, allow_nan=False),
        encoding="utf-8",
    )

    print("MULTI-SOURCE ANALYSIS COMPLETED")
    print("Joined days:", joined.height)
    print("Total pickups:", summary["total_taxi_pickups"])
    print("Weather comparison:")
    print(comparison)
    print("Dataset:", OUTPUT_PATH)
    print("Report:", REPORT_PATH)

    return joined, summary


if __name__ == "__main__":
    analyze()
