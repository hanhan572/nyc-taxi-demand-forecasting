
"""Process multiple months of NYC taxi data using Polars."""

import argparse
import logging
from pathlib import Path

import polars as pl

from src.transformation.clean_taxi_data import build_hourly_demand


logger = logging.getLogger(__name__)


def validate_hourly_data(df: pl.DataFrame) -> None:
    """Check the expected demand schema and data quality."""

    expected_columns = ["location_id", "hour", "pickup_count"]

    if df.columns != expected_columns:
        raise ValueError(f"Unexpected columns: {df.columns}")

    if df.is_empty():
        raise ValueError("Hourly demand dataset is empty")

    if df.null_count().to_numpy().sum() != 0:
        raise ValueError("Hourly demand contains null values")

    if df["pickup_count"].min() <= 0:
        raise ValueError("Pickup counts must be positive")

    duplicate_count = (
        df.group_by(["location_id", "hour"])
        .len()
        .filter(pl.col("len") > 1)
        .height
    )

    if duplicate_count > 0:
        raise ValueError(
            f"Found {duplicate_count} duplicate zone-hour keys"
        )


def process_months(
    year: int = 2025,
    months: tuple[int, ...] = (1, 2, 3),
    raw_dir: Path = Path("data/raw"),
    output_dir: Path = Path("data/processed"),
) -> pl.DataFrame:
    """Generate monthly and combined hourly pickup demand."""

    if not months:
        raise ValueError("At least one month is required")

    if any(not 1 <= month <= 12 for month in months):
        raise ValueError("Months must be between 1 and 12")

    raw_dir = Path(raw_dir)
    output_dir = Path(output_dir)

    zone_path = raw_dir / "taxi_zone_lookup.csv"

    if not zone_path.is_file():
        raise FileNotFoundError(zone_path)

    zones = pl.read_csv(zone_path)
    selected_months = sorted(set(months))

    # Check all inputs before processing.
    for month in selected_months:
        path = (
            raw_dir / f"yellow_tripdata_{year}-{month:02d}.parquet"
        )

        if not path.is_file():
            raise FileNotFoundError(path)

    output_dir.mkdir(parents=True, exist_ok=True)

    monthly_outputs = []

    for month in selected_months:
        input_path = (
            raw_dir / f"yellow_tripdata_{year}-{month:02d}.parquet"
        )

        logger.info("Processing %s", input_path.name)

        trips = pl.scan_parquet(input_path)

        result = build_hourly_demand(
            trips=trips,
            zones=zones,
            year=year,
            month=month,
        )

        validate_hourly_data(result)

        output_path = (
            output_dir
            / f"hourly_demand_{year}-{month:02d}.parquet"
        )

        result.write_parquet(output_path)

        logger.info(
            "Month %02d: %s rows, %s pickups",
            month,
            f"{result.height:,}",
            f"{result['pickup_count'].sum():,}",
        )

        monthly_outputs.append(result)

    combined = (
        pl.concat(monthly_outputs)
        .sort(["hour", "location_id"])
    )

    validate_hourly_data(combined)

    first_month = selected_months[0]
    last_month = selected_months[-1]

    combined_path = (
        output_dir
        / (
            f"hourly_demand_{year}-{first_month:02d}"
            f"_to_{year}-{last_month:02d}.parquet"
        )
    )

    combined.write_parquet(combined_path)

    logger.info("Combined file: %s", combined_path)
    logger.info("Combined rows: %s", f"{combined.height:,}")
    logger.info(
        "Total valid pickups: %s",
        f"{combined['pickup_count'].sum():,}",
    )

    return combined


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--year", type=int, default=2025)

    parser.add_argument(
        "--months",
        type=int,
        nargs="+",
        default=[1, 2, 3],
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )

    result = process_months(
        year=args.year,
        months=tuple(args.months),
    )

    print("\n=== COMBINED DATASET ===")
    print("Rows:", result.height)
    print("Total pickups:", result["pickup_count"].sum())
    print("Unique zones:", result["location_id"].n_unique())
    print("Schema:", result.schema)
    print(result.head(10))


if __name__ == "__main__":
    main()
