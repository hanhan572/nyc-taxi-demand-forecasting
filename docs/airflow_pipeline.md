
# NYC Taxi Multi-Month ETL Pipeline

## Overview

This pipeline processes NYC TLC Yellow Taxi trip records for
January–March 2025 using Polars and Apache Airflow.

The workflow contains three sequential tasks:

1. download_data
2. transform_data
3. validate_data

Airflow DAG ID: `nyc_taxi_multimonth_etl`

## Dataset

Source: NYC Taxi and Limousine Commission (TLC)

Period: January 1 – March 31, 2025

Raw records: 11,198,026
Valid pickups: 11,197,642
Excluded records: 384
Aggregated zone-hour rows: 321,886
Unique pickup zones: 261

## Output Schema

- location_id: Int64
- hour: Datetime (microseconds)
- pickup_count: UInt32

Only observed zone-hour combinations are included.
Missing combinations are not automatically represented as zeros.

## Pipeline Components

### Ingestion
`src/ingestion/download_multiple_months.py`

Downloads monthly trip Parquet files, validates required
columns, and downloads the taxi zone lookup table.

### Transformation
`src/transformation/process_multiple_months.py`

Reuses the existing Week 1 Polars cleaning logic and
produces monthly and combined hourly pickup demand.

### Data Quality
`src/transformation/data_quality.py`

Checks the output schema, null values, duplicate keys,
date ranges, and record reconciliation.

The quality report is saved locally to:

`data/processed/data_quality_report_2025.json`

## Airflow

DAG: `dags/taxi_demand_pipeline.py`

Task dependencies:

download_data >> transform_data >> validate_data

The DAG uses a manual schedule and does not run automatically.

## Local Execution

Start Docker Desktop, then run from the project root:

```bash
docker compose -f docker-compose.airflow.yml up -d --build
```

Open Airflow at http://localhost:8087

Trigger the `nyc_taxi_multimonth_etl` DAG manually.

Stop the local Airflow environment:

```bash
docker compose -f docker-compose.airflow.yml down
```

Do not use `down -v` unless you intentionally want to remove
the local Airflow metadata volume.

## Testing

```bash
python -m pytest \
  tests/test_transformation.py \
  tests/test_multimonth_pipeline.py -v
```

Result: 11 tests passed during Week 2 validation.

## Verification

One manually triggered Airflow run completed successfully
on November 28, 2026 (America/New_York).

All three tasks reached Success.

The complete DAG Run duration was approximately 15.6 seconds.

## Notes

- Raw and processed Parquet data are not committed to Git.
- The JSON data quality report is generated locally.
- Record exclusions follow the existing cleaning criteria.
- The Airflow Compose setup is intended for local development.
- This workflow requires data access and Docker to reproduce.
```
