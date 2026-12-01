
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

---

## Week 3: Multi-Source Integration

### Independent Data Sources

**Source 1: NYC Taxi and Limousine Commission (TLC)**

- Yellow Taxi Trip Data: January–March 2025
- Taxi Zone Lookup
- https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page

**Source 2: NOAA National Centers for Environmental Information**

- Dataset: Daily Summaries
- Station: Central Park, USW00094728
- Period: January 1–March 31, 2025
- Variables: precipitation, maximum temperature,
  minimum temperature
- https://www.ncei.noaa.gov/access/services/data/v1

### Transformation

The existing taxi pipeline aggregates trip records
into hourly pickup counts by taxi zone.

The new weather pipeline downloads and validates
90 days of daily NOAA observations.

Using Polars, hourly taxi demand is aggregated
to daily demand and joined with NOAA weather
observations by calendar date.

The existing hourly demand schema remains unchanged.
Weather is used for descriptive analysis, not
for XGBoost model training.

### Verified Results

- Original taxi records: 11,198,026
- Valid taxi pickups: 11,197,642
- Excluded records: 384
- Zone-hour records: 321,886
- Daily taxi-weather records: 90
- Days with available precipitation data: 90
- Days with measurable precipitation: 25
- Days without measurable precipitation: 65
- Mean daily pickups when PRCP > 0: 128,211.28
- Mean daily pickups when PRCP = 0: 122,959.38

These findings are descriptive, not causal.
A zero-valued PRCP observation can also include
trace precipitation.

Central Park observations are not necessarily
representative of every NYC taxi zone.

### Airflow Orchestration

DAG ID: `nyc_taxi_multimonth_etl`

Five tasks:

1. download_data
2. transform_data
3. validate_data
4. download_weather
5. analyze_weather_taxi

Dependencies:

- download_data -> transform_data -> validate_data
- download_weather -> analyze_weather_taxi
- validate_data -> analyze_weather_taxi

The weather ingestion branch can execute in
parallel with the taxi ingestion pipeline.

### Verified DAG Execution

- Execution date (America/New_York): November 30, 2026
- Run type: Manual
- Final DAG state: Success
- Tasks succeeded: 5 of 5
- Duration: 14.988 seconds
- Import errors: None reported

Evidence:
`docs/evidence/01_week3_airflow_multisource_success.png`

This DAG orchestrates ingestion, transformation,
quality validation, and the multi-source analysis.

PostgreSQL loading and XGBoost training remain
separate components unless downstream orchestration
is implemented and independently verified.

### Reproduction

From the repository root:

    docker compose -f docker-compose.airflow.yml up -d --build

Open Airflow:

    http://localhost:8087

Manually trigger:

    nyc_taxi_multimonth_etl

Check DAG import errors:

    docker compose -f docker-compose.airflow.yml exec airflow airflow dags list-import-errors

Review the generated local output:

    data/processed/weather_taxi_summary_2025_q1.json

### Engineering Principles

- Scalability: Polars scans and Parquet storage.
- Modularity: Independent ingestion and analysis modules.
- Reusability: Python CLI entry points and configurable paths.
- Observability: Airflow task states and data-quality reports.
- Governance: Documented source, dates, grain, and units.
- Reliability: Input validation, automated tests, DAG retries.
- Efficiency: Aggregation before the cross-source join.
- Security: Source files and credentials are not committed.

The Airflow Compose configuration is intended
for local academic development, not production deployment.
