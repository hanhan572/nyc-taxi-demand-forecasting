
"""Generate data-quality reports for monthly NYC taxi demand."""

import argparse
import json
from datetime import datetime
from pathlib import Path

import polars as pl

from src.transformation.process_multiple_months import (
    validate_hourly_data,
)


def check_month(
    year: int,
    month: int,
    raw_dir: Path = Path("data/raw"),
    processed_dir: Path = Path("data/processed"),
) -> dict:
    """Validate one month and return a quality summary."""

    if not 1 <= month <= 12:
        raise ValueError("Month must be between 1 and 12")

    raw_path = Path(raw_dir) / (
        f"yellow_tripdata_{year}-{month:02d}.parquet"
    )
    processed_path = Path(processed_dir) / (
        f"hourly_demand_{year}-{month:02d}.parquet"
    )

    if not raw_path.is_file():
        raise FileNotFoundError(raw_path)

    if not processed_path.is_file():
        raise FileNotFoundError(processed_path)

    raw_count = (
        pl.scan_parquet(raw_path)
        .select(pl.len())
        .collect()
        .item()
    )

    hourly = pl.read_parquet(processed_path)
    validate_hourly_data(hourly)

    valid_count = int(hourly["pickup_count"].sum())
    excluded_count = int(raw_count - valid_count)

    if excluded_count < 0:
        raise ValueError(
            "Processed pickup total exceeds raw records"
        )

    start = datetime(year, month, 1)
    end = (
        datetime(year + 1, 1, 1)
        if month == 12
        else datetime(year, month + 1, 1)
    )

    min_hour = hourly["hour"].min()
    max_hour = hourly["hour"].max()

    if min_hour < start or max_hour >= end:
        raise ValueError(
            f"Unexpected timestamp range for {year}-{month:02d}"
        )

    return {
        "year": year,
        "month": month,
        "raw_records": int(raw_count),
        "valid_pickups": valid_count,
        "excluded_records": excluded_count,
        "zone_hour_rows": int(hourly.height),
        "unique_zones": int(hourly["location_id"].n_unique()),
        "null_values": 0,
        "duplicate_zone_hour_keys": 0,
        "min_hour": min_hour.isoformat(),
        "max_hour": max_hour.isoformat(),
        "status": "PASS",
    }


def generate_report(
    year: int = 2025,
    months: tuple[int, ...] = (1, 2, 3),
    raw_dir: Path = Path("data/raw"),
    processed_dir: Path = Path("data/processed"),
    output_path: Path = Path(
        "data/processed/data_quality_report_2025.json"
    ),
) -> dict:
    """Generate a machine-readable multi-month report."""

    if not months:
        raise ValueError("At least one month is required")

    if any(not 1 <= month <= 12 for month in months):
        raise ValueError("Months must be between 1 and 12")

    selected_months = sorted(set(months))

    results = [
        check_month(
            year=year,
            month=month,
            raw_dir=raw_dir,
            processed_dir=processed_dir,
        )
        for month in selected_months
    ]

    summary = {
        "total_raw_records": sum(
            row["raw_records"] for row in results
        ),
        "total_valid_pickups": sum(
            row["valid_pickups"] for row in results
        ),
        "total_excluded_records": sum(
            row["excluded_records"] for row in results
        ),
        "total_zone_hour_rows": sum(
            row["zone_hour_rows"] for row in results
        ),
    }

    if (
        summary["total_raw_records"]
        != summary["total_valid_pickups"]
        + summary["total_excluded_records"]
    ):
        raise ValueError("Data reconciliation failed")

    report = {
        "dataset": "NYC TLC Yellow Taxi",
        "year": year,
        "months": selected_months,
        "status": "PASS",
        "summary": summary,
        "monthly_results": results,
        "notes": [
            "Counts are based on the existing cleaning pipeline.",
            "Excluded records are raw minus valid pickups.",
            "Exclusion reasons are not separately categorized.",
            "Only observed zone-hour combinations are stored.",
            "PASS checks structural consistency, not source completeness.",
        ],
    }

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    output_path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )

    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--year", type=int, default=2025)
    parser.add_argument(
        "--months",
        nargs="+",
        type=int,
        default=[1, 2, 3],
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "data/processed/data_quality_report_2025.json"
        ),
    )
    args = parser.parse_args()

    report = generate_report(
        year=args.year,
        months=tuple(args.months),
        output_path=args.output,
    )

    print(json.dumps(report["summary"], indent=2))
    print("DATA QUALITY CHECKS PASSED")
    print(f"Report saved: {args.output}")


if __name__ == "__main__":
    main()
