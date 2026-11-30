"""Load validated zone/hour aggregates into the existing PostgreSQL schema.

Run from the repository root with ``python -m src.database.load_data --help``.
Connection settings come from DATABASE_URL or PostgreSQL's PG* environment.
"""

import argparse
from contextlib import closing
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import sys
from time import perf_counter

import polars as pl
import psycopg2
from psycopg2 import sql


ROOT = Path(__file__).resolve().parents[2]
DEMAND_COLUMNS = ["location_id", "hour", "pickup_count"]
ZONE_COLUMNS = ["location_id", "borough", "zone", "service_zone"]


def _require_columns(frame, columns, label):
    missing = set(columns) - set(frame.columns)
    if missing:
        raise ValueError(f"{label}: missing columns {sorted(missing)}")
    if frame.is_empty():
        raise ValueError(f"{label}: input is empty")


def _integer_column(frame, name, minimum, maximum):
    column = frame[name]
    if not column.dtype.is_integer():
        raise ValueError(f"{name}: an integer type is required (no silent rounding)")
    if column.null_count() or column.min() < minimum or column.max() > maximum:
        raise ValueError(f"{name}: values must be non-null and in [{minimum}, {maximum}]")


def validate_zones(zones):
    """Normalize the TLC lookup without silently discarding invalid rows."""
    _require_columns(zones, ["LocationID", "Borough", "Zone"], "zones")
    _integer_column(zones, "LocationID", 1, 2**31 - 1)
    if zones["LocationID"].n_unique() != zones.height:
        raise ValueError("zones: duplicate LocationID values")
    if "service_zone" not in zones.columns:
        zones = zones.with_columns(pl.lit(None, dtype=pl.String).alias("service_zone"))
    for column in ["Borough", "Zone"]:
        if zones[column].null_count():
            raise ValueError(f"zones: {column} must be nonblank")
    for column in ["Borough", "Zone", "service_zone"]:
        if zones[column].dtype not in (pl.String, pl.Null):
            raise ValueError(f"zones: {column} must be text")
    zones = zones.select(
        pl.col("LocationID").cast(pl.Int32).alias("location_id"),
        pl.col("Borough").str.strip_chars().alias("borough"),
        pl.col("Zone").str.strip_chars().alias("zone"),
        pl.col("service_zone").cast(pl.String).str.strip_chars(),
    ).with_columns(
        pl.when(pl.col("service_zone") == "")
        .then(None).otherwise(pl.col("service_zone")).alias("service_zone")
    )
    for name in ["borough", "zone"]:
        if zones[name].null_count() or (zones[name] == "").any():
            raise ValueError(f"zones: {name} must be nonblank")
    for name in ["borough", "zone", "service_zone"]:
        if zones[name].str.contains("\x00", literal=True).any():
            raise ValueError(f"zones: {name} contains an unsupported NUL character")
    return zones.sort("location_id")


def validate_demand(demand, zones):
    """Enforce the Week 1 database grain and upstream timestamp convention."""
    _require_columns(demand, DEMAND_COLUMNS, "hourly demand")
    demand = demand.select(DEMAND_COLUMNS)
    _integer_column(demand, "location_id", 1, 2**31 - 1)
    _integer_column(demand, "pickup_count", 0, 2**63 - 1)
    hour_type = demand.schema["hour"]
    if not isinstance(hour_type, pl.Datetime) or hour_type.time_zone is not None:
        raise ValueError("hour: timezone-naive Datetime is required; timestamps are NYC local")
    if demand["hour"].null_count():
        raise ValueError("hour: null values are not allowed")
    if demand.filter(pl.col("hour") != pl.col("hour").dt.truncate("1h")).height:
        raise ValueError("hour: timestamps must fall exactly on an hour boundary")
    if demand.filter(~pl.col("hour").dt.year().is_between(1, 9999)).height:
        raise ValueError("hour: supported years are 1 through 9999")
    if demand.select(["location_id", "hour"]).is_duplicated().any():
        raise ValueError("hourly demand: duplicate (location_id, hour) keys")
    demand = demand.with_columns(
        pl.col("location_id").cast(pl.Int32),
        pl.col("pickup_count").cast(pl.Int64),
        pl.col("hour").cast(pl.Datetime("us")),
    )
    unknown = demand.select("location_id").unique().join(
        zones.select("location_id"), on="location_id", how="anti"
    )
    if unknown.height:
        raise ValueError(f"hourly demand: {unknown.height} location IDs are absent from the supplied lookup")
    return demand.sort(["location_id", "hour"])


def read_inputs(hourly_path, zones_path):
    for path in [hourly_path, zones_path]:
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"Missing or empty input file: {path}")
    try:
        raw_zones = pl.read_csv(zones_path, schema_overrides={
            "LocationID": pl.Int64, "Borough": pl.String,
            "Zone": pl.String, "service_zone": pl.String,
        })
        raw_demand = pl.read_parquet(hourly_path)
    except (pl.exceptions.PolarsError, OSError) as exc:
        raise ValueError("Cannot parse the zone CSV or hourly Parquet; check file formats") from exc
    zones = validate_zones(raw_zones)
    return zones, validate_demand(raw_demand, zones)


def connect_database():
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn and not os.environ.get("PGDATABASE"):
        raise ValueError("Set DATABASE_URL or the PG* environment variables, including PGDATABASE")
    return psycopg2.connect(dsn, connect_timeout=10, application_name="taxi_aggregate_loader")


def initialize_schema(connection):
    """Run the existing transaction-owning DDL before the separate data load."""
    connection.autocommit = True
    try:
        with connection.cursor() as cursor:
            cursor.execute((ROOT / "sql/schema.sql").read_text())
    finally:
        connection.autocommit = False


def _copy_frame(cursor, name, frame):
    # Identifiers are quoted by psycopg; CSV data is never concatenated into SQL.
    statement = sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT CSV)").format(
        sql.Identifier(name), sql.SQL(", ").join(map(sql.Identifier, frame.columns))
    )
    buffer = StringIO(frame.write_csv(include_header=False, datetime_format="%Y-%m-%d %H:%M:%S"))
    cursor.copy_expert(statement.as_string(cursor), buffer)


def _verify_batch(cursor, expected_rows, expected_pickups):
    # Check the supplied keys, not just whole-table totals (other months can exist).
    cursor.execute("""
        SELECT COUNT(d.location_id), COALESCE(SUM(d.pickup_count), 0),
               COUNT(*) FILTER (WHERE d.pickup_count IS DISTINCT FROM s.pickup_count)
        FROM demand_stage s
        LEFT JOIN public.hourly_demand d USING (location_id, hour)
    """)
    rows, pickups, mismatches = cursor.fetchone()
    if rows != expected_rows or int(pickups) != expected_pickups or mismatches:
        raise RuntimeError("Post-load row/count reconciliation failed; transaction rolled back")
    cursor.execute("SELECT COUNT(*), COALESCE(SUM(pickup_count), 0) FROM public.hourly_demand")
    total_rows, total_pickups = cursor.fetchone()
    return {"verified_input_rows": rows, "verified_input_pickups": int(pickups),
            "database_demand_rows": total_rows, "database_total_pickups": int(total_pickups)}


def _write_batch(connection, zones, demand):
    # Python integers avoid overflow when summing otherwise valid BIGINT counts.
    expected_pickups = sum(demand["pickup_count"])
    with connection:
        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE TEMP TABLE zones_stage (LIKE public.taxi_zones INCLUDING DEFAULTS) ON COMMIT DROP;
                CREATE TEMP TABLE demand_stage (LIKE public.hourly_demand INCLUDING DEFAULTS) ON COMMIT DROP;
            """)
            _copy_frame(cursor, "zones_stage", zones)
            _copy_frame(cursor, "demand_stage", demand)
            cursor.execute("""
                INSERT INTO public.taxi_zones AS z (location_id, borough, zone, service_zone)
                SELECT location_id, borough, zone, service_zone FROM zones_stage ORDER BY location_id
                ON CONFLICT (location_id) DO UPDATE
                SET borough = EXCLUDED.borough, zone = EXCLUDED.zone, service_zone = EXCLUDED.service_zone
                WHERE (z.borough, z.zone, z.service_zone)
                      IS DISTINCT FROM (EXCLUDED.borough, EXCLUDED.zone, EXCLUDED.service_zone)
            """)
            zones_changed = cursor.rowcount
            cursor.execute("""
                INSERT INTO public.hourly_demand AS d (location_id, hour, pickup_count)
                SELECT location_id, hour, pickup_count FROM demand_stage ORDER BY location_id, hour
                ON CONFLICT (location_id, hour) DO UPDATE SET pickup_count = EXCLUDED.pickup_count
                WHERE d.pickup_count IS DISTINCT FROM EXCLUDED.pickup_count
            """)
            demand_changed = cursor.rowcount
            report = _verify_batch(cursor, demand.height, expected_pickups)
            cursor.execute("SELECT COUNT(*) FROM public.taxi_zones")
            report["database_zone_rows"] = cursor.fetchone()[0]
    return {**report, "zones_inserted_or_updated": zones_changed,
            "demand_inserted_or_updated": demand_changed}


def _file_record(path):
    with path.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    return {"name": path.name, "bytes": path.stat().st_size, "sha256": checksum}


def load_data(hourly_path, zones_path, init_schema=False):
    """Validate first, then atomically upsert both inputs and reconcile counts."""
    started = perf_counter()
    hourly_path, zones_path = Path(hourly_path), Path(zones_path)
    zones, demand = read_inputs(hourly_path, zones_path)
    input_files = {"hourly": _file_record(hourly_path), "zones": _file_record(zones_path)}
    with closing(connect_database()) as connection:
        if init_schema:
            initialize_schema(connection)
        result = _write_batch(connection, zones, demand)
        version = connection.server_version
    return {**result, "input_files": input_files, "input_zone_rows": zones.height,
            "input_hour_min": demand["hour"].min().isoformat(),
            "input_hour_max": demand["hour"].max().isoformat(),
            "postgres_server_version": version, "elapsed_seconds": round(perf_counter() - started, 3)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Processed hourly-demand Parquet")
    parser.add_argument("--zones", type=Path, default=Path("data/raw/taxi_zone_lookup.csv"))
    parser.add_argument("--init-schema", action="store_true", help="Initialize the existing four-table schema")
    parser.add_argument("--report", type=Path, help="Optional JSON verification report (use artifacts/database/)")
    args = parser.parse_args(argv)
    try:
        result = load_data(args.input, args.zones, args.init_schema)
    except psycopg2.Error as exc:
        # Driver messages can include connection secrets or input data; do not echo them.
        print(f"Database operation failed ({type(exc).__name__}, SQLSTATE {exc.pgcode or 'unavailable'}). "
              "Check connection settings, schema, permissions, and server logs.", file=sys.stderr)
        return 1
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"Load failed: {exc}", file=sys.stderr)
        return 1
    report = json.dumps(result, indent=2)
    print(report)
    if args.report:
        try:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(report + "\n")
        except OSError:
            print("Database load committed, but the report file could not be saved.", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
