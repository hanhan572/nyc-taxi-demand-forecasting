
"""Download and validate multiple months of NYC TLC taxi data."""

import argparse
import logging
from pathlib import Path

import polars as pl

from src.ingestion.download_data import BASE_URL, download_file


logger = logging.getLogger(__name__)

REQUIRED_TRIP_COLUMNS = {
    "tpep_pickup_datetime",
    "tpep_dropoff_datetime",
    "PULocationID",
}

REQUIRED_ZONE_COLUMNS = {
    "LocationID",
    "Borough",
    "Zone",
}


def validate_taxi_file(path: Path) -> int:
    """Check that the Parquet file is readable and has required columns."""

    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Missing or empty Parquet file: {path}")

    try:
        trips = pl.scan_parquet(path)
        schema = trips.collect_schema()

        missing = REQUIRED_TRIP_COLUMNS - set(schema.names())

        if missing:
            raise ValueError(
                f"Missing columns in {path}: {sorted(missing)}"
            )

        rows = trips.select(pl.len()).collect().item()

    except (ValueError, OSError):
        raise
    except Exception as exc:
        raise ValueError(
            f"Cannot read taxi Parquet file: {path}"
        ) from exc

    if rows <= 0:
        raise ValueError(f"No trip records in {path}")

    logger.info("Validated %s: %s records", path.name, f"{rows:,}")

    return rows


def validate_zone_file(path: Path) -> int:
    """Check that the taxi zone lookup file is valid."""

    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Missing or empty zone lookup: {path}")

    try:
        zones = pl.read_csv(path)
    except Exception as exc:
        raise ValueError(
            f"Cannot read taxi zone lookup: {path}"
        ) from exc

    missing = REQUIRED_ZONE_COLUMNS - set(zones.columns)

    if missing:
        raise ValueError(
            f"Missing zone columns: {sorted(missing)}"
        )

    if zones.is_empty():
        raise ValueError("Taxi zone lookup contains no records")

    logger.info("Validated zone lookup: %d zones", zones.height)

    return zones.height


def download_months(
    year: int = 2025,
    months: tuple[int, ...] = (1, 2, 3),
    output_dir: Path = Path("data/raw"),
) -> list[Path]:
    """Download and validate several monthly taxi Parquet files."""

    if not months:
        raise ValueError("At least one month is required")

    if any(not 1 <= month <= 12 for month in months):
        raise ValueError("Months must be between 1 and 12")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    paths = []

    for month in sorted(set(months)):
        filename = f"yellow_tripdata_{year}-{month:02d}.parquet"
        destination = output_dir / filename

        url = f"{BASE_URL}/trip-data/{filename}"

        logger.info("Preparing %s", filename)

        download_file(url, destination)

        validate_taxi_file(destination)

        paths.append(destination)

    zones_path = output_dir / "taxi_zone_lookup.csv"

    download_file(
        f"{BASE_URL}/misc/taxi_zone_lookup.csv",
        zones_path,
    )

    validate_zone_file(zones_path)

    logger.info(
        "All %d monthly datasets are ready",
        len(paths),
    )

    return paths


def main():
    parser = argparse.ArgumentParser(
        description="Download multiple months of NYC taxi data"
    )

    parser.add_argument(
        "--year",
        type=int,
        default=2025,
    )

    parser.add_argument(
        "--months",
        type=int,
        nargs="+",
        default=[1, 2, 3],
    )

    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/raw"),
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )

    paths = download_months(
        year=args.year,
        months=tuple(args.months),
        output_dir=args.output_dir,
    )

    print("\n=== DOWNLOAD SUMMARY ===")

    for path in paths:
        print(f"Ready: {path}")

    print(f"\nTotal months: {len(paths)}")


if __name__ == "__main__":
    main()
