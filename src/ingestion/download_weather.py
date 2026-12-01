
"""Download and validate NOAA Central Park daily weather data."""

import argparse
import csv
from datetime import date, timedelta
from io import StringIO
from pathlib import Path

import requests

NOAA_URL = "https://www.ncei.noaa.gov/access/services/data/v1"
STATION = "USW00094728"
START = date(2025, 1, 1)
END = date(2025, 3, 31)

REQUIRED_COLUMNS = {
    "STATION",
    "DATE",
    "PRCP",
    "PRCP_ATTRIBUTES",
    "TMAX",
    "TMIN",
}


def validate_weather_csv(content: str) -> int:
    reader = csv.DictReader(StringIO(content))
    if not REQUIRED_COLUMNS.issubset(reader.fieldnames or []):
        raise ValueError("NOAA CSV is missing required columns")

    rows = list(reader)
    dates = set()

    for row in rows:
        if row["STATION"] != STATION:
            raise ValueError("Unexpected weather station")

        day = date.fromisoformat(row["DATE"])
        if not START <= day <= END:
            raise ValueError(f"Unexpected weather date: {day}")
        if day in dates:
            raise ValueError(f"Duplicate weather date: {day}")
        dates.add(day)

        for field in ("PRCP", "TMAX", "TMIN"):
            value = row[field]
            if value not in ("", None):
                float(value)

    expected = {
        START + timedelta(days=i)
        for i in range((END - START).days + 1)
    }

    missing = expected - dates
    if missing:
        raise ValueError(
            f"Missing {len(missing)} NOAA dates; first: {min(missing)}"
        )

    return len(rows)


def download_weather(output: Path) -> int:
    params = {
        "dataset": "daily-summaries",
        "stations": STATION,
        "startDate": START.isoformat(),
        "endDate": END.isoformat(),
        "dataTypes": "TMAX,TMIN,PRCP",
        "units": "metric",
        "includeAttributes": "true",
        "format": "csv",
    }

    response = requests.get(
        NOAA_URL, params=params, timeout=60
    )
    response.raise_for_status()

    count = validate_weather_csv(response.text)

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(response.text, encoding="utf-8")

    print("NOAA weather download successful")
    print("Station:", STATION)
    print("Coverage:", START, "to", END)
    print("Rows:", count)
    print("Output:", output)
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/raw/noaa_central_park_2025_q1.csv"),
    )
    args = parser.parse_args()
    download_weather(args.output)
