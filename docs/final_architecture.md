# Final System Architecture — NYC Taxi Demand Forecasting

## Scope and provenance

This project integrates historical NYC TLC Yellow Taxi trip records (January–March 2025), the NYC TLC taxi-zone lookup, and independently published NOAA/NCEI daily weather observations from station `USW00094728` (Central Park). Its purpose is to produce reproducible hourly pickup aggregates, SQL analytics, historical forecasting artifacts, and interactive application components. Forecasts should not be interpreted as live 2026 predictions or as measures of unmet passenger demand.

Sources:
- [NYC TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page)
- [NOAA/NCEI Daily Summaries API](https://www.ncei.noaa.gov/access/services/data/v1)

## System component map

```mermaid
flowchart TB
    TLC["NYC TLC Yellow Taxi Parquet"] --> DL
    ZONE["Taxi zone lookup"] --> DL
    NOAA["NOAA Central Park daily weather"] --> DW

    subgraph AF["Airflow DAG nyc_taxi_multimonth_etl"]
        DL[download_data] --> TR[transform_data]
        TR --> VAL[validate_data]
        DW[download_weather] --> AN[analyze_weather_taxi]
        VAL --> AN
    end

    TR --> HOURLY["Hourly demand Parquet"]
    HOURLY --> VAL
    AN --> WXOUT["Daily weather-taxi summary"]

    HOURLY --> DB["PostgreSQL analytical store"]
    DB --> SQL["Six SQL analyses"]
    HOURLY --> MODEL["January baselines and XGBoost"]
    MODEL --> ARTIFACTS["Forecast artifacts"]
    HOURLY --> UI["Streamlit dashboard"]
    ARTIFACTS --> UI
    HOURLY --> ASSIST["Assistant query API"]
    ARTIFACTS --> ASSIST
    ASSIST --> UI
```

Solid arrows are data dependencies. The subgraph is what Airflow runs.
PostgreSQL, model training, the dashboard, and the assistant are separate
commands. The dashboard and assistant read Parquet and forecast artifacts.
They do not query PostgreSQL. Forecast CSV files were mapped to the model
tables and were not loaded into a live database. The optional OpenAI call
inside the assistant was not executed against the live API.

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
| PostgreSQL schema, zone and hourly demand loading | Haoran | [`database_implementation.md`](database_implementation.md), [`erd.md`](erd.md), `sql/schema.sql` | Verified November 29, 2026: 265 lookup zones, 321,886 observed demand rows, pickup sum 11,197,642, idempotent replay. Forecast CSV rows were not loaded into `model_metrics` or `model_forecasts`. |
| SQL analyses | Haoran | `sql/queries.sql`, `src/database/evidence/verification.json` | Six queries executed on the loaded January–March aggregates. |
| Baselines and XGBoost | Steven | [`forecasting_implementation.md`](forecasting_implementation.md) | January 2025 historical experiment verified December 1, 2026. Artifact contract `taxi-forecast-artifacts-v1`. Dashboard and assistant readers were checked against the files. |
| Assistant query API | Royce | [`assistant_week3.md`](assistant_week3.md), [`assistant_implementation.md`](assistant_implementation.md) | Structured offline queries verified, including from the Streamlit Assistant tab. A live OpenAI request was not made. |
| Streamlit, Docker, CI | Haoyan | [`dashboard_deployment.md`](dashboard_deployment.md), `.github/workflows/ci.yml` | Six tabs read Parquet and forecast artifacts. [Actions run 46902202239](https://github.com/hanhan572/nyc-taxi-demand-forecasting/actions/runs/46902202239) on `ed531bd` succeeded December 2, 2026 (pytest 300 passed, 6 skipped; Docker health check ok). CI uses synthetic fixtures. |

## Design constraints and limits

- The source window spans three historical months, not a live stream.
- Local Airflow standalone/Compose is for demonstration, not production deployment.
- Model training and DB loading require their own dependencies and execution commands.
- Recorded pickups are not interchangeable with rider demand, supply shortages, or revenue.
- Historical timestamps are timezone-naive NYC wall times; DST and missing-hour semantics must be handled explicitly by consumers.
- Secrets, database passwords, and large generated files must remain outside Git.

See [`pipeline_runbook.md`](pipeline_runbook.md) for reproducibility and [`data_engineering_principles.md`](data_engineering_principles.md) for rubric-specific engineering trade-offs.
