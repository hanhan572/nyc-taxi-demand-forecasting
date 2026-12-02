# NYC Taxi Demand Forecasting & AI Driver Assistant

Duke University IDS706 final project. An end-to-end data engineering and
machine learning platform that turns NYC TLC Yellow Taxi trip records
(January–March 2025) into hourly pickup demand by taxi zone, forecasts demand
with baseline and XGBoost models, and exposes the results through a Streamlit
dashboard and an AI driver assistant.

> **Scope.** All data is historical (Q1 2025). Forecasts are *historical-cutoff
> scenarios* used to evaluate the models, not live predictions. Pickup counts are
> recorded TLC pickups, not a measure of unmet passenger demand.

## Architecture

```mermaid
flowchart LR
    TLC[NYC TLC trip Parquet] --> ING[Ingestion]
    ZONE[Taxi zone lookup] --> ING
    NOAA[NOAA daily weather] --> WX[Weather ingestion]
    ING --> POL[Polars cleaning + hourly aggregation + quality checks]
    POL --> HOURLY[(Hourly demand Parquet)]
    WX --> JOIN[Weather–taxi analysis]
    HOURLY --> JOIN
    HOURLY --> DB[(PostgreSQL + SQL)]
    HOURLY --> ML[Baselines + XGBoost]
    ML --> ART[(Forecast artifacts)]
    HOURLY --> AST[Assistant query API]
    ART --> AST
    HOURLY --> UI[Streamlit dashboard]
    ART --> UI
    AST --> UI
    AF[Airflow] -. orchestrates ETL + analysis .-> JOIN
```

Detailed architecture and data lineage: [`docs/final_architecture.md`](docs/final_architecture.md).
Data engineering principles: [`docs/data_engineering_principles.md`](docs/data_engineering_principles.md).

## Team and components

| Component | Owner | Code | Documentation |
|---|---|---|---|
| Ingestion, Polars transformation, data quality, weather, Airflow | Evelyn Wang | `src/ingestion/`, `src/transformation/`, `dags/` | [`pipeline_runbook.md`](docs/pipeline_runbook.md), [`airflow_pipeline.md`](docs/airflow_pipeline.md) |
| PostgreSQL schema, ERD, loading, SQL queries | Haoran Wang | `src/database/`, `sql/` | [`database_implementation.md`](docs/database_implementation.md), [`erd.md`](docs/erd.md) |
| Baselines, XGBoost, forecast artifacts, verification | Steven Xu | `src/forecasting/` | [`forecasting_implementation.md`](docs/forecasting_implementation.md) |
| AI driver assistant, function calling, query API | Royce Zhang | `src/assistant/` | [`assistant_week3.md`](docs/assistant_week3.md) |
| Streamlit dashboard, Docker, CI/CD, integration | Haoyan Zhong | `src/dashboard/`, `Dockerfile`, `.github/workflows/` | [`dashboard_deployment.md`](docs/dashboard_deployment.md) |

## Quick start (reviewers)

Requires Python 3.11 and internet access for the first download of the TLC
Parquet files. Run everything from the repository root.

```bash
git clone https://github.com/hanhan572/nyc-taxi-demand-forecasting.git
cd nyc-taxi-demand-forecasting
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**1. Data** (January file for the model, January–March file for analysis):

```bash
python src/ingestion/download_data.py --year 2025 --month 1
python src/transformation/clean_taxi_data.py --year 2025 --month 1
python -m src.ingestion.download_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.process_multiple_months --year 2025 --months 1 2 3
```

**2. Forecast artifacts** (same parameters as the documented final run):

```bash
python -m src.forecasting.train \
  --input data/processed/hourly_demand_2025-01.parquet \
  --missing-policy zero --validation-start 2025-01-22 --test-start 2025-01-26 \
  --horizon-hours 24 --output-dir artifacts/forecasting/replay_january_2025
python -m src.forecasting.verify \
  --run-dir artifacts/forecasting/replay_january_2025 \
  --input data/processed/hourly_demand_2025-01.parquet \
  --report-dir artifacts/forecasting/replay_january_2025_verification \
  --check-consumers
```

On macOS ARM64, XGBoost may need `brew install libomp`.

**3. Dashboard**

```bash
streamlit run src/dashboard/app.py
```

**Or with Docker** (data and artifacts are mounted, not copied into the image):

```bash
docker build -t nyc-taxi-dashboard .
docker run --rm -p 8501:8501 \
  -v "$PWD/data:/app/data:ro" \
  -v "$PWD/artifacts/forecasting:/app/artifacts/forecasting:ro" \
  nyc-taxi-dashboard
```

Open http://localhost:8501 (use `-p 8502:8501` if the port is busy).

The PostgreSQL load (PostgreSQL container, credentials via environment
variables), the NOAA weather analysis, and the Airflow DAG (Docker Compose) are
run separately; follow the owners' documentation linked above.

## Demo walkthrough

1. **Overview**: in the sidebar, select `hourly_demand_2025-01_to_2025-03.parquet`.
   KPIs show 11,197,642 pickups across 261 zones, with the top zones and the
   borough split (in January 2025, Manhattan accounted for 88.9% of pickups).
2. **Zone Comparison / Time Patterns**: compare Midtown Center (161), the Upper
   East Side (236, 237) and JFK (132) by day, hour of day, and weekday.
3. **Forecast → Run provenance**: run ID, model version, training input file,
   and train/validation/test periods from the forecasting module's metadata.
4. **Forecast → 1 · Backtest**: XGBoost vs the previous-week baseline against
   actual pickups on the held-out test period. The metrics table shows XGBoost
   test MAE 3.89 vs 4.74 for the best baseline.
5. **Forecast → 2 · Historical-cutoff forecast**: forecast issued 2025-02-01 00:00
   with data through 2025-01-31 23:00 (dashed), next to February 1 pickups
   that the model never saw (dotted grey).
6. **Assistant**: click the demo questions. Observed answers come from the TLC
   data; forecast answers come from the selected run and carry its run ID.

## Testing and CI

```bash
env -u OPENAI_API_KEY python -m pytest -q
python -m compileall -q src tests dags
env -u OPENAI_API_KEY python -m src.dashboard.smoke_check
```

GitHub Actions (`.github/workflows/ci.yml`) runs on every push to `main` /
`feature/**` and on pull requests: dependency install, syntax and import
checks, the full pytest suite, a dashboard smoke check, and a Docker job that
builds the image, renders every tab plus one Assistant lookup inside it, and
health-checks the running container. CI needs no API keys, database, or
network data downloads. PostgreSQL integration tests are opt-in
(`TAXI_TEST_DATABASE_URL`) and are skipped in CI.

## Verified results

Results reproduced on December 1, 2026 (macOS, Python 3.11.18) unless a
document is cited:

| Item | Result |
|---|---|
| Processed data, January–March 2025 | 321,886 zone-hour rows; 11,197,642 valid pickups; 261 zones (matches [`pipeline_runbook.md`](docs/pipeline_runbook.md) and [`database_implementation.md`](docs/database_implementation.md)) |
| XGBoost vs baselines (test period) | XGBoost MAE 3.892 / RMSE 12.036; best baseline (previous week) MAE 4.737 / RMSE 15.546 |
| Reproducibility | A fresh run reproduced the documented model file hash and all metrics to six decimals; forecast for zone 161 at 2025-02-01 00:00 = 109.33 pickups, equal to [`forecasting_implementation.md`](docs/forecasting_implementation.md) |
| Assistant demo questions | Busiest zones Mar 14 18:00–19:00: 161, 237, 236 (569, 489, 448); identical to [`assistant_week3.md`](docs/assistant_week3.md) |
| Test suite | 300 passed, 6 skipped (PostgreSQL opt-in) |
| Docker | Image built; container healthy with mounted real data |
| GitHub Actions | Run #49 (commit `c5c7d3c`) passed |

Component-level evidence is in each owner's document. Dashboard details:
[`docs/dashboard_deployment.md`](docs/dashboard_deployment.md).

## Security

- No credentials are committed. The OpenAI key (optional natural-language
  assistant mode) and database URLs are read from environment variables only;
  see [`src/database/.env.example`](src/database/.env.example) for the variable names.
- The dashboard and assistant default to offline, read-only lookups. The
  language model only selects a lookup; numbers always come from validated
  data or model artifacts.
- Data files, model artifacts, and `.env` files are excluded from Git and from
  the Docker image.

## Limitations

- Historical data only (Q1 2025); forecasts are historical scenarios, not live.
- Hourly demand includes only observed zone-hours; modelling and per-day
  averages treat missing zone-hours as zero recorded pickups.
- The weather analysis is descriptive (daily precipitation vs pickups), not causal.
- `requirements.txt` is not fully version-pinned.

## Repository structure

```text
nyc-taxi-demand-forecasting/
├── src/
│   ├── ingestion/        # TLC, zone lookup, NOAA downloads
│   ├── transformation/   # Polars cleaning, hourly aggregation, quality, weather analysis
│   ├── database/         # PostgreSQL loader
│   ├── forecasting/      # baselines, XGBoost, artifacts, verification
│   ├── assistant/        # function-calling assistant and query API
│   └── dashboard/        # Streamlit app
├── sql/                  # schema, queries, test data
├── dags/                 # Airflow DAG
├── tests/                # pytest suites
├── docs/                 # component documentation and evidence
├── Dockerfile            # dashboard image
├── Dockerfile.airflow, docker-compose.airflow.yml
├── requirements.txt, requirements-dashboard.txt
└── .github/workflows/ci.yml
```
