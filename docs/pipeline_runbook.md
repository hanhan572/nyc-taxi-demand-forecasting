# Reproduction Runbook — NYC Taxi + NOAA Pipeline

This runbook covers the **verified five-task ingestion/transformation/analysis pipeline**. PostgreSQL, forecasting, Streamlit, and Assistant execution instructions are maintained by their respective owners; they are not automatically part of this Airflow DAG.

## Prerequisites

- Python 3.11, Docker Desktop, and Docker Compose. GitHub Actions and the dashboard image use 3.11.
- Internet access to NYC TLC and NOAA/NCEI sources for a fresh download
- Sufficient local disk space for three monthly trip Parquet files
- Commands issued from the project repository root

Create the environment and install repository dependencies (the project's root requirements are currently not fully version-pinned):

```bash
python3.11 -m venv .venv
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

## 5. Downstream handoff

The upstream output contract is `location_id: Int64`, `hour: Datetime(us)` (NYC local timezone-naive), `pickup_count: UInt32`. The file contains only observed zone-hour pairs. The weather daily CSV and summary are separate analysis artifacts. Leave weather columns off the forecasting inputs, and leave the database schema unchanged unless the team agrees to a new contract.

Completed in their own modules, outside this DAG:

- PostgreSQL zone and hourly-demand load, reconciliation, and six SQL analyses: [database implementation](database_implementation.md). The forecast CSV mapping was not loaded into a live database.
- January historical forecast, metrics, and artifact verification: [forecasting implementation](forecasting_implementation.md).
- Structured offline assistant queries, including the dashboard calls: [Week 3 assistant guide](assistant_week3.md). A live OpenAI request was not verified. Earlier assistant notes remain in [assistant implementation](assistant_implementation.md).
- Dashboard runtime, Docker, and CI: [dashboard deployment](dashboard_deployment.md). Final `main` CI is [Actions run 46902202239](https://github.com/hanhan572/nyc-taxi-demand-forecasting/actions/runs/46902202239) on `ed531bd`.

Still separate from this DAG: Airflow does not execute the database loader, model training, Streamlit, or the assistant. CI does not repeat the real-data download or the opt-in PostgreSQL tests.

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
