# Undercurrents of Data Engineering — Implemented Evidence and Limits

The following principles describe repository-specific implementations rather than generic definitions. Links and filenames identify where a reviewer can verify each example. Boundaries that were not executed, including a live PostgreSQL import of forecast CSVs and a live OpenAI call, stay explicit.

| Principle | Implemented project example | Evidence and limitations |
|---|---|---|
| **Scalability** | Polars lazy `scan_parquet` for raw trips and aggregation to compact zone-hour Parquet | `src/transformation/process_multiple_months.py`; January–March totals in `data_quality_report_2025.json`. Local execution is **not** a distributed Spark cluster. |
| **Modularity** | Separate ingestion, transformation, quality, database, forecasting, Assistant, dashboard and orchestration modules | `src/` directories and `dags/taxi_demand_pipeline.py`; downstream interfaces are independently versioned/tested. |
| **Reusability** | Command-line entry points, reusable Python functions, and shared `location_id`/`hour`/`pickup_count` contract | `src/ingestion/download_multiple_months.py`, `src/ingestion/download_weather.py`, `src/transformation/weather_taxi_analysis.py`, and `pipeline_runbook.md`. |
| **Observability** | Airflow task status, individual task logs, retry configuration and generated JSON quality reports | Five-task successful DAG screenshot in `evidence/`, `data/processed/data_quality_report_2025.json` and `weather_taxi_summary_2025_q1.json`. Generated reports are local, not committed by default. |
| **Data governance** | NYC TLC and NOAA/NCEI provenance, station ID, 2025 observation coverage, distinct hourly/daily grains and explicit caveats | `final_architecture.md`, `airflow_pipeline.md`, ingestion code and weather attribute handling. A Central Park station does not represent all zones. |
| **Reliability** | Schema, date/station coverage, duplicates, numeric validation, quality reconciliation and Airflow retries | `tests/test_transformation.py`, `tests/test_multimonth_pipeline.py`, `tests/test_weather_pipeline.py` (19 focused ETL/weather tests at module verification). Database transaction guarantees are documented by Haoran. Final `main` CI on December 2, 2026 reported 300 passed and 6 skipped. |
| **Efficiency** | Select/aggregate hourly pickup counts before a small 90-day weather join, instead of joining each taxi trip to weather | Polars transform modules and `weather_taxi_analysis.py`; no unverified speedup factor is claimed. |
| **Security** | No credentials needed for the public TLC/NOAA APIs; ignore generated datasets and local secrets; local Airflow is development-only | `.gitignore`, `docker-compose.airflow.yml`, database `.env.example`, and Assistant documentation. Local standalone Airflow is **not** production-hardened. |

## Concrete decisions and trade-offs

### Observed versus assumed zeroes

The hourly Parquet stores **observed zone-hour combinations**. Absence of a row is not proof of zero pickups. The historical forecasting module makes its own documented missing-hour assumptions; those assumptions must not be applied silently during ingestion or PostgreSQL loading.

### Multiple source integration

Two independent publishers are used: NYC TLC (trip and zone data) and NOAA/NCEI (Central Park daily weather). The daily join preserves taxi counts and records weather measurements by calendar date. The descriptive precipitation comparison should not be interpreted as causal evidence. NOAA attributes can indicate trace precipitation even when numeric `PRCP = 0`.

### Temporal validity

Hourly trip outputs use NYC local naive datetimes. Applications working with longer time ranges or model forecasts must handle ambiguous or missing DST clock hours explicitly. We do not claim that converting naive timestamps to UTC is lossless without extra timezone information.

### Reliability and data governance boundaries

The `PASS` data quality report establishes the stated schema and consistency checks; it does not certify complete public source coverage or the accuracy of every raw observation. Production-grade monitoring, data lineage and access control would require more infrastructure than the local academic demonstration.

### End-to-end evidence boundary

The five-task Airflow TLC and NOAA pipeline was verified on November 30, 2026. Separate module evidence now also covers the PostgreSQL zone and hourly-demand load (November 29, 2026), the January forecast contract (December 1, 2026), structured assistant queries, and the dashboard that calls those queries. [Actions run 46902202239](https://github.com/hanhan572/nyc-taxi-demand-forecasting/actions/runs/46902202239) on commit `ed531bd11d13cf25a24734e7bdd7a088c7315e91` succeeded on December 2, 2026: pytest reported 300 passed and 6 skipped, and the Docker health check returned ok. CI uses synthetic fixtures.

Still unverified as live integrations: importing the forecast CSVs into PostgreSQL, and an authenticated OpenAI request. Airflow does not run the loader, the trainer, the dashboard, or the assistant. See [architecture](final_architecture.md) and [runbook](pipeline_runbook.md).

## Rubric evidence pointers

- **Ingestion/transformation/orchestration:** `src/ingestion/`, `src/transformation/`, `dags/taxi_demand_pipeline.py`, [Airflow execution](evidence/01_week3_airflow_multisource_success.png)
- **Storage/querying:** `sql/schema.sql`, `sql/queries.sql`, [database documentation](database_implementation.md), [ERD](erd.md)
- **ML analysis:** `src/forecasting/`, [model documentation](forecasting_implementation.md)
- **Additional component:** `src/dashboard/`, `src/assistant/`, [dashboard documentation](dashboard_deployment.md)
- **Containers/CI/testing:** `Dockerfile`, `Dockerfile.airflow`, `docker-compose.airflow.yml`, `.github/workflows/ci.yml`, `tests/`

Final `main` after the Week 3 pull requests is `ed531bd11d13cf25a24734e7bdd7a088c7315e91`. Its GitHub Actions run is [46902202239](https://github.com/hanhan572/nyc-taxi-demand-forecasting/actions/runs/46902202239). That run does not import model rows into PostgreSQL and does not call the live OpenAI API.
