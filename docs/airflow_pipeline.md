# NYC Taxi and NOAA ETL Pipeline

## Current DAG

The pipeline that is in the repository now processes NYC TLC Yellow Taxi
records for January–March 2025 and joins daily NOAA weather. Apache Airflow
orchestrates five tasks and nothing downstream of them.

DAG file: `dags/taxi_demand_pipeline.py`

DAG ID: `nyc_taxi_multimonth_etl`

Schedule: manual (`schedule=None`). The DAG does not run on a clock.

Tasks:

1. `download_data`
2. `transform_data`
3. `validate_data`
4. `download_weather`
5. `analyze_weather_taxi`

Dependencies in the DAG source:

```text
download_data >> transform_data >> validate_data
download_weather >> analyze_weather_taxi
validate_data >> analyze_weather_taxi
```

`download_weather` can run beside the taxi branch. The analysis task waits
until both the taxi validation and the weather download have succeeded.

```mermaid
flowchart TD
    D[download_data] --> T[transform_data]
    T --> V[validate_data]
    W[download_weather] --> A[analyze_weather_taxi]
    V --> A
```

This DAG ingests TLC trips, builds the hourly demand Parquet, checks that
file, downloads Central Park daily weather, and writes the descriptive daily
join. It does not load PostgreSQL, train XGBoost, start Streamlit, or call
the assistant.

A manual run on November 30, 2026 (America/New_York) finished with all five
tasks and the DAG run in the success state. Elapsed time was about 14.988
seconds. No import errors were reported. Screenshot:
[`evidence/01_week3_airflow_multisource_success.png`](evidence/01_week3_airflow_multisource_success.png).

## Dataset

Source: NYC Taxi and Limousine Commission (TLC) Yellow Taxi trips, plus the
taxi zone lookup.

Period: January 1–March 31, 2025.

| Metric | Value |
|---|---:|
| Raw records | 11,198,026 |
| Valid pickups | 11,197,642 |
| Excluded records | 384 |
| Aggregated zone-hour rows | 321,886 |
| Unique pickup zones | 261 |

## Output schema

Hourly demand:

- `location_id`: Int64
- `hour`: Datetime (microseconds), timezone-naive NYC local wall time
- `pickup_count`: UInt32

Only observed zone-hour combinations are included. Missing combinations are
not written as zeros.

Weather analysis outputs, separate from the hourly contract:

- `data/raw/noaa_central_park_2025_q1.csv`
- `data/processed/weather_taxi_daily_2025_q1.csv`
- `data/processed/weather_taxi_summary_2025_q1.json`

## Pipeline components

### Ingestion

`src/ingestion/download_multiple_months.py`

Downloads the monthly trip Parquet files, checks required columns, and
downloads the taxi zone lookup.

### Transformation

`src/transformation/process_multiple_months.py`

Reuses the Week 1 Polars cleaning function and writes monthly hourly files
plus `data/processed/hourly_demand_2025-01_to_2025-03.parquet`.

### Data quality

`src/transformation/data_quality.py`

Checks schema, nulls, duplicate keys, date range, and raw-to-valid
reconciliation. The report is saved locally to
`data/processed/data_quality_report_2025.json`.

### Weather

`src/ingestion/download_weather.py` requests NOAA/NCEI daily summaries for
station `USW00094728` (Central Park) from January 1 through March 31, 2025.
Variables include precipitation, maximum temperature, and minimum temperature.

`src/transformation/weather_taxi_analysis.py` sums hourly pickups to the
civil date and joins that daily series to NOAA. The hourly demand schema is
unchanged. Weather is not an XGBoost feature.

Verified descriptive results:

| Item | Value |
|---|---:|
| Daily taxi-weather rows | 90 |
| Days with precipitation data | 90 |
| Days with measurable precipitation (`PRCP > 0`) | 25 |
| Days without measurable precipitation (`PRCP = 0`) | 65 |
| Mean daily pickups when `PRCP > 0` | 128,211.28 |
| Mean daily pickups when `PRCP = 0` | 122,959.38 |

These figures describe an association. They are not a causal weather effect.
A zero `PRCP` value can still mark trace precipitation. One Central Park
station does not represent every taxi zone.

## Local execution

Start Docker Desktop, then run from the repository root:

```bash
docker compose -f docker-compose.airflow.yml up -d --build
```

Open Airflow at http://localhost:8087 and trigger `nyc_taxi_multimonth_etl`
manually. The runbook lists import-error and task-list checks:
[`pipeline_runbook.md`](pipeline_runbook.md).

Stop the local Airflow environment:

```bash
docker compose -f docker-compose.airflow.yml down
```

Do not use `down -v` unless you intend to remove the local Airflow metadata
volume.

The Compose file is for local coursework. It is not a production deployment.
Raw and processed Parquet files are not committed. Reproducing the DAG
requires network access to TLC and NOAA, plus Docker.

## Testing

```bash
python -m pytest \
  tests/test_transformation.py \
  tests/test_multimonth_pipeline.py \
  tests/test_weather_pipeline.py -v
```

The focused ETL and weather suite was 19 passed when those modules were
verified (4 transformation + 7 multi-month + 8 weather). That count is not
the full repository suite. The final `main` CI run is recorded in the root
README.

## Historical Week 2 DAG (three tasks)

On November 28, 2026 the same DAG ID contained only the taxi branch:

1. `download_data`
2. `transform_data`
3. `validate_data`

with `download_data >> transform_data >> validate_data`.

A manual run that day succeeded for those three tasks in about 15.6 seconds.
That run is the Week 2 milestone. The file in the repository today is the
five-task DAG described at the top of this document. Do not use the
three-task list as the current pipeline.

## Notes

- Record exclusions follow the cleaning rules in `clean_taxi_data.py`.
- The quality JSON and the weather summary are generated locally.
- PostgreSQL loading and XGBoost training remain separate commands.
