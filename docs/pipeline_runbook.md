# Reproduction Runbook — NYC Taxi + NOAA Pipeline

This runbook covers the **verified five-task ingestion/transformation/analysis pipeline**. PostgreSQL, forecasting, Streamlit, and Assistant execution instructions are maintained by their respective owners; they are not automatically part of this Airflow DAG.

## Prerequisites

- Python 3.12, Docker Desktop and Docker Compose
- Internet access to NYC TLC and NOAA/NCEI sources for a fresh download
- Sufficient local disk space for three monthly trip Parquet files
- Commands issued from the project repository root

Create the environment and install repository dependencies (the project's root requirements are currently not fully version-pinned):

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## 1. Ingest and transform TLC taxi records

```bash
python -m src.ingestion.download_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.process_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.data_quality --year 2025 --months 1 2 3
```

Expected **previously verified** counts: 11,198,026 raw trips; 11,197,642 valid pickups; 384 exclusions; 321,886 observed zone-hour aggregates; `PASS` quality status. Actual results of a fresh run must be checked before claiming success.

Relevant outputs:
- `data/processed/hourly_demand_2025-01_to_2025-03.parquet`
- `data/processed/data_quality_report_2025.json`

## 2. Ingest NOAA and analyze two independent sources

```bash
python -m src.ingestion.download_weather
python -m src.transformation.weather_taxi_analysis
python -m json.tool data/processed/weather_taxi_summary_2025_q1.json
```

The weather module requests NOAA NCEI daily summaries from Central Park station `USW00094728` for January 1–March 31, 2025. The analytical join uses **daily** NYC calendar dates, not individual trip timestamps. Previously verified: 90 joined days; 90 days with usable precipitation values; 11,197,642 valid recorded pickups.

## 3. Run focused Python tests

```bash
python -m pytest tests/test_transformation.py tests/test_multimonth_pipeline.py tests/test_weather_pipeline.py -v
```

Previous observed result: **19 passed** (4 transformation + 7 multi-month + 8 weather tests). This is the focused ETL/weather suite, not the entire repository's unit/integration suite.

## 4. Run the five-task Airflow DAG

```bash
docker compose -f docker-compose.airflow.yml up -d --build
docker compose -f docker-compose.airflow.yml ps
docker compose -f docker-compose.airflow.yml exec airflow airflow dags list-import-errors
docker compose -f docker-compose.airflow.yml exec airflow airflow tasks list nyc_taxi_multimonth_etl
```

Open [Airflow at localhost:8087](http://localhost:8087) and manually trigger `nyc_taxi_multimonth_etl`. Confirm success for **all five**: `download_data`, `transform_data`, `validate_data`, `download_weather`, and `analyze_weather_taxi`, together with a successful overall DAG run.

Inspect the generated output **inside the container**:

```bash
docker compose -f docker-compose.airflow.yml exec airflow python -m json.tool /opt/airflow/project/data/processed/weather_taxi_summary_2025_q1.json
```

Do not use `docker compose down -v` to stop Airflow unless deleting its persistent metadata volume is intentional. The existing screenshot of the successful local manual run is at [`evidence/01_week3_airflow_multisource_success.png`](evidence/01_week3_airflow_multisource_success.png).

## 5. Downstream handoff checklist

The upstream output contract is `location_id: Int64`, `hour: Datetime(us)` (NYC local timezone-naive), `pickup_count: UInt32`; the file contains only observed zone-hour pairs. The weather daily CSV/summary are separate analysis artifacts. Do **not** silently append weather columns to forecasting inputs or change the database schema without agreement.

Refer to the module owners' definitive commands:
- [PostgreSQL and schema](database_implementation.md)
- [Forecasting and model artifacts](forecasting_implementation.md)
- [Assistant](assistant_implementation.md)
- [Dashboard, Docker, CI](dashboard_deployment.md)

Record final evidence for database-row reconciliation, model metrics, Assistant integration, dashboard runtime, and all CI jobs before declaring full end-to-end completion.

## 6. Debugging and security

| Failure | First check |
|---|---|
| NOAA API failure | HTTP response, source availability, connection and request parameters; never fabricate weather observations |
| Missing taxi file | The `data/raw` directory and re-execution of ingestion |
| Quality assertion failure | Actual source and cleaning rules; never bypass validation |
| Airflow DAG not shown | `airflow dags list-import-errors`, mounts and container status |
| Failed Airflow task | Specific task log, rather than deleting Airflow state |
| Unexpected downstream results | Schema/grain, local clock-time semantics, output provenance and run IDs |

Never paste credentials into issue descriptions, screenshots, final reports, or tracked files. `.env` and generated Parquet/CSV/JSON files remain local unless intentionally published as small non-sensitive verification summaries.
