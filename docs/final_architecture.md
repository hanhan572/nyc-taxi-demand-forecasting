# Final System Architecture — NYC Taxi Demand Forecasting

## Scope and provenance

This project integrates historical NYC TLC Yellow Taxi trip records (January–March 2025), the NYC TLC taxi-zone lookup, and independently published NOAA/NCEI daily weather observations from station `USW00094728` (Central Park). Its purpose is to produce reproducible hourly pickup aggregates, SQL analytics, historical forecasting artifacts, and interactive application components. Forecasts should not be interpreted as live 2026 predictions or as measures of unmet passenger demand.

Sources:
- [NYC TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page)
- [NOAA/NCEI Daily Summaries API](https://www.ncei.noaa.gov/access/services/data/v1)

## System component map

```mermaid
flowchart TD
    TLC[NYC TLC Yellow Taxi Parquet] --> ING[Taxi ingestion]
    ZONE[TLC taxi zone lookup] --> ING
    ING --> POL[Polars cleaning and hourly aggregation]
    POL --> DQ[Data quality and reconciliation]
    DQ --> HOURLY[Hourly Parquet]
    NOAA[NOAA Central Park daily weather] --> WX[Weather download and validation]
    HOURLY --> DAILY[Aggregate pickups to day]
    DAILY --> JOIN[Daily weather–taxi join]
    WX --> JOIN
    JOIN --> ANALYSIS[Descriptive precipitation comparison]
    HOURLY --> DB[(PostgreSQL)]
    DB --> SQL[SQL insights]
    HOURLY --> MODEL[Historical baseline / XGBoost evaluation]
    MODEL --> ARTIFACTS[Forecast and metric artifacts]
    HOURLY --> UI[Streamlit dashboard]
    ARTIFACTS --> UI
    HOURLY --> ASSIST[Assistant query backend]
    ARTIFACTS --> ASSIST
    ASSIST -. final UI integration to verify .-> UI
    AF[Airflow local standalone] -. schedules five ETL and analysis tasks .-> JOIN
    CI[GitHub Actions and pytest] -. validates code .-> UI
    DOCKER[Docker / Compose] -. hosts development services .-> AF
```

Arrows show implementation-level data dependencies, **not proof that every component-to-component connection has passed an end-to-end integration test**. Database model-result loading and the final Assistant UI integration require separate acceptance evidence from their module owners.

## Verified Airflow orchestration boundary

The existing DAG ID is `nyc_taxi_multimonth_etl`. Its successful five-task manual execution was observed on **November 30, 2026 (America/New_York)**:

```mermaid
flowchart TD
    D[download_data] --> T[transform_data]
    T --> V[validate_data]
    W[download_weather] --> A[analyze_weather_taxi]
    V --> A
```

Evidence: [`01_week3_airflow_multisource_success.png`](evidence/01_week3_airflow_multisource_success.png). All five tasks and the overall DAG run were successful; elapsed time was approximately 14.988 seconds. This DAG **does not currently establish** that PostgreSQL loading, XGBoost training, Streamlit serving, or Assistant requests are executed by Airflow.

## Validated hourly taxi data contract

Generated path: `data/processed/hourly_demand_2025-01_to_2025-03.parquet`.

| Field | Type | Meaning |
|---|---|---|
| `location_id` | `Int64` | NYC taxi zone ID |
| `hour` | `Datetime(us)`, timezone-naive NYC local wall time | Hour beginning at pickup |
| `pickup_count` | `UInt32` | Valid recorded pickups within that zone-hour |

Grain: an **observed** zone-hour pair. Missing pairs are not automatically zero-demand observations. The validated January–March 2025 outputs contain 11,198,026 original trips; 11,197,642 valid pickups; 384 excluded records; and 321,886 observed zone-hour rows. These counts are structural validation results, not an independent guarantee of source completeness.

## Independent-source weather analysis

NOAA daily observations (`2025-01-01` through `2025-03-31`) were downloaded and validated. Taxi pickups are first aggregated by local calendar date, then joined to NOAA by date. Result paths:

- `data/raw/noaa_central_park_2025_q1.csv`
- `data/processed/weather_taxi_daily_2025_q1.csv`
- `data/processed/weather_taxi_summary_2025_q1.json`

The verified 90-day result contains 25 days with measurable precipitation (`PRCP > 0`) and 65 with `PRCP = 0`, with respective mean recorded pickups of approximately 128,211.28 and 122,959.38. These figures describe **association only**, not a weather-related causal effect. A `PRCP = 0` day can have a trace-precipitation attribute, and one Central Park station is not necessarily representative of all NYC zones. This analysis is a separate branch, **not** an additional model feature.

## Downstream module boundaries

| Component | Producer or owner | Contract / implementation reference | Validation status |
|---|---|---|---|
| PostgreSQL schema, zone and hourly demand loading | Haoran | [`database_implementation.md`](database_implementation.md), [`erd.md`](erd.md), `sql/schema.sql` | Week 2 component documented; final multi-month/model-result integration awaits owner confirmation |
| SQL analyses | Haoran | `sql/queries.sql` | Documented SQL queries; record final executed query evidence separately |
| Baselines and XGBoost | Steven | [`forecasting_implementation.md`](forecasting_implementation.md) | Historical January modeling described; downstream artifact contract needs final acceptance |
| Assistant backend | Royce | [`assistant_implementation.md`](assistant_implementation.md) | Backend implemented; final dashboard integration and optional live API are separate checks |
| Streamlit, Docker, CI | Haoyan | [`dashboard_deployment.md`](dashboard_deployment.md), `.github/workflows/ci.yml` | Week 2 implementation documented; final combined-system runtime must be verified |

## Design constraints and limits

- The source window spans three historical months, not a live stream.
- Local Airflow standalone/Compose is for demonstration, not production deployment.
- Model training and DB loading require their own dependencies and execution commands.
- Recorded pickups are not interchangeable with rider demand, supply shortages, or revenue.
- Historical timestamps are timezone-naive NYC wall times; DST and missing-hour semantics must be handled explicitly by consumers.
- Secrets, database passwords, and large generated files must remain outside Git.

See [`pipeline_runbook.md`](pipeline_runbook.md) for reproducibility and [`data_engineering_principles.md`](data_engineering_principles.md) for rubric-specific engineering trade-offs.
