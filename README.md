# NYC Taxi Demand Forecasting & AI Driver Assistant

Duke University IDS706 final project. The repository turns NYC TLC Yellow Taxi
trip records from January–March 2025 into hourly pickup counts by taxi zone,
stores those aggregates for SQL analysis, evaluates baseline and XGBoost
forecasts on a January historical cutoff, and presents the results in a
Streamlit dashboard with a read-only driver assistant.

Recorded TLC pickups are the measured quantity. Unmet passenger demand, driver
earnings, and a live dispatch feed are outside this project. Forecasts are
historical-cutoff scenarios used to evaluate the models.

## Contents

- [Project overview](#project-overview)
- [Goals and key results](#project-goals-and-key-results)
- [System architecture](#system-architecture)
- [Technologies and engineering decisions](#technologies-and-engineering-decisions)
- [Data sources and data contracts](#data-sources-and-data-contracts)
- [Setup and reproduction](#setup-and-reproduction)
- [Demonstration walkthrough](#demonstration-walkthrough)
- [Eight data engineering principles](#eight-data-engineering-principles)
- [Project timeline](#project-timeline-and-milestones)
- [Team responsibilities](#team-responsibilities-and-shared-deliverables)
- [Testing and CI](#testing-and-ci)
- [Limitations and future work](#limitations-and-future-work)
- [Final deliverables](#final-deliverables)

## Project overview

Yellow-taxi activity in New York is uneven. A small set of Manhattan zones and
a few evening hours account for a large share of recorded pickups, while many
zone-hours have no row in the aggregate at all. A driver choosing where to
wait needs that geography and clock time, together with a forecast whose
cutoff and training window are visible.

The system analyzes three months of TLC Yellow Taxi trips, the official taxi
zone lookup, and an independent NOAA/NCEI daily weather series for Central
Park. It produces:

- hourly pickup Parquet at the grain `location_id`, `hour`, `pickup_count`
- a PostgreSQL copy of the zone lookup and the observed hourly aggregates, with six SQL analyses
- a January 2025 forecasting experiment: three persistence baselines and one XGBoost model
- a February 1, 2025 historical-cutoff forecast artifact
- a six-tab Streamlit dashboard and an assistant query API that read those files

Detail: [`docs/final_architecture.md`](docs/final_architecture.md).

## Project goals and key results

| Area | Verified result | Where to read it |
|---|---|---|
| Historical coverage | January–March 2025 Yellow Taxi trips. 11,198,026 raw records; 11,197,642 valid recorded pickups; 384 excluded source records; 321,886 observed zone-hour rows; 261 zones with pickups; 265 taxi-zone lookup rows | [`data/README.md`](data/README.md), [`docs/pipeline_runbook.md`](docs/pipeline_runbook.md) |
| Airflow | DAG `nyc_taxi_multimonth_etl`, five tasks, manual success on November 30, 2026 | [`docs/airflow_pipeline.md`](docs/airflow_pipeline.md) |
| PostgreSQL | Four tables. Real zone and hourly-demand load, transactional upserts, reconciliation, six SQL analyses. Forecast CSVs were mapped and were not loaded into the live database | [`docs/database_implementation.md`](docs/database_implementation.md) |
| Forecasting | January 2025 experiment. XGBoost test MAE 3.892264, RMSE 12.036415. Previous-week baseline test MAE 4.736512, RMSE 15.546248 | [`docs/forecasting_implementation.md`](docs/forecasting_implementation.md) |
| Dashboard and assistant | Six Streamlit tabs. Structured offline assistant queries run inside the dashboard. A live OpenAI call was not made | [`docs/dashboard_deployment.md`](docs/dashboard_deployment.md), [`docs/assistant_week3.md`](docs/assistant_week3.md) |
| CI | [Actions run 46902202239](https://github.com/hanhan572/nyc-taxi-demand-forecasting/actions/runs/46902202239) on `ed531bd11d13cf25a24734e7bdd7a088c7315e91` (December 2, 2026): both jobs succeeded. The pytest log reports 300 passed and 6 skipped | [Testing and CI](#testing-and-ci) |

The metrics above are prior executed results recorded in those documents and
in the Actions log.

## System architecture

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
    HOURLY --> ML["January baselines and XGBoost"]
    ML --> ART["Forecast artifacts"]
    HOURLY --> UI["Streamlit dashboard"]
    ART --> UI
    HOURLY --> AST["Assistant query API"]
    ART --> AST
    AST --> UI
```

Solid arrows are data dependencies. Airflow runs only the tasks inside the
box. The taxi ingestion and weather download branches can run independently.
The weather–taxi analysis starts after both the validated taxi data and
weather observations are available. PostgreSQL loading, model training, and
the dashboard are separate commands. The dashboard and assistant read the
hourly Parquet and the forecast artifacts.

Source: [`dags/taxi_demand_pipeline.py`](dags/taxi_demand_pipeline.py).

## Technologies and engineering decisions

| Technology | Role in this repository |
|---|---|
| Python 3.11 | Language for every module. GitHub Actions and the dashboard image use 3.11. |
| Polars | Lazy scans of the monthly trip Parquet files, filtering, and the zone-hour aggregation. |
| Parquet | Storage for raw TLC months and for the hourly demand contract. Files stay local and are gitignored. |
| PostgreSQL 16 | Four-table analytical store for the zone lookup and observed hourly counts, plus unused model tables kept for a later import. |
| SQL | Constraints, transactional upserts, and six descriptive analyses in [`sql/queries.sql`](sql/queries.sql). |
| Apache Airflow | Local manual DAG for the taxi ETL branch and the NOAA download. The diagram above shows how those branches meet. |
| XGBoost | One supervised hourly model, compared with three persistence baselines on a January holdout. |
| Streamlit | Six-tab local interface for observed demand, backtests, the historical-cutoff forecast, and assistant lookups. |
| Docker | Dashboard image (`Dockerfile`) and a separate Compose file for local Airflow. Data and models are mounted, not copied into the dashboard image. |
| GitHub Actions | On pushes to `main` and `feature/**`, and on pull requests to `main`: syntax check, pytest, dashboard smoke test, image build, in-image smoke test, and a container health check. |
| OpenAI Responses API | Optional natural-language path. The model may choose an allowlisted lookup. Counts still come from Parquet or forecast files. |

The root [`requirements.txt`](requirements.txt) names packages without pinned
versions. The dashboard image installs [`requirements-dashboard.txt`](requirements-dashboard.txt).
Forecasting verification notes also refer to [`src/forecasting/requirements.txt`](src/forecasting/requirements.txt).

## Data sources and data contracts

| Source | What is used | Coverage |
|---|---|---|
| [NYC TLC Yellow Taxi trip records](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) | Pickup time, dropoff time, pickup zone. Monthly Parquet | January 1–March 31, 2025 |
| TLC taxi zone lookup | `LocationID`, borough, zone name, service zone. 265 rows | Lookup accompanying the trip files |
| [NOAA/NCEI daily summaries](https://www.ncei.noaa.gov/access/services/data/v1) | Central Park station `USW00094728`: precipitation and temperature | Same 90 civil dates, daily grain |

Hourly output contract, written to `data/processed/`:

| Column | Type | Meaning |
|---|---|---|
| `location_id` | Int64 | NYC taxi pickup zone ID |
| `hour` | Datetime(us), timezone-naive | Start of the pickup hour in NYC local wall time |
| `pickup_count` | UInt32 | Valid recorded pickups in that zone-hour |

Timestamps are stored as naive civil times. They are not converted to UTC.
A later daylight-saving transition cannot be reconstructed from these values
alone.

The Parquet file contains observed zone-hours only. A missing zone-hour is an
absent row, which is different from an explicit zero. The January forecasting
run opts into `--missing-policy zero` inside its own training window. That
choice changes the reported MAE and RMSE. It is not applied when the ETL
writes Parquet or when PostgreSQL loads it. On the documented XGBoost test
split, 19,364 observed rows have MAE 7.004590 and 18,076 assumed-zero rows
have MAE 0.558169. The headline test MAE 3.892264 mixes both groups.

The NOAA join is daily and descriptive. It is not a feature of the XGBoost
model. A `PRCP = 0` day can still carry a trace-precipitation flag, and one
Central Park station does not describe every taxi zone.

Pipeline detail: [`data/README.md`](data/README.md),
[`docs/pipeline_runbook.md`](docs/pipeline_runbook.md),
[`docs/airflow_pipeline.md`](docs/airflow_pipeline.md).

## Setup and reproduction

Run these commands from the repository root. Raw TLC files, processed Parquet,
model artifacts, and credentials are not in Git. A fresh clone has the code
and the documentation only.

The commands match the current CLIs. Previously recorded outputs are cited in
the linked documents.

On macOS ARM64, XGBoost needs the OpenMP runtime (`brew install libomp`)
before `import xgboost` will succeed.

1. Clone the repository.

```bash
git clone https://github.com/hanhan572/nyc-taxi-demand-forecasting.git
cd nyc-taxi-demand-forecasting
```

2. Create a Python 3.11 environment for the model and dashboard workflow.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
```

3. Install dependencies.

```bash
python -m pip install -r requirements.txt
```

4. Download the January historical trips and the taxi zone lookup.
   `download_data.py` does not import the `src` package, so direct script
   execution is valid.

```bash
python src/ingestion/download_data.py --year 2025 --month 1
```

5. Download and transform January–March. These modules import `src`, so they
   must be run with `python -m` from the repository root. The transform writes
   `hourly_demand_2025-01.parquet`, the February and March monthly files, and
   `hourly_demand_2025-01_to_2025-03.parquet`.

```bash
python -m src.ingestion.download_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.process_multiple_months --year 2025 --months 1 2 3
```

6. Run the data-quality checks for those three months. A passing run writes
   `data/processed/data_quality_report_2025.json`.

```bash
python -m src.transformation.data_quality --year 2025 --months 1 2 3
```

Previously verified totals: 11,198,026 raw trips; 11,197,642 valid pickups;
384 exclusions; 321,886 observed zone-hour rows. Confirm the new report
before treating a fresh run as a match.

7. Reproduce the January historical forecasting run. `process_multiple_months`
   also writes the January file, and Polars thread count can change Parquet
   bytes. The recorded export regenerated January with
   `POLARS_MAX_THREADS=10` before training. The trainer refuses to overwrite a
   nonempty output directory; pick another `--output-dir` if
   `replay_january_2025` already exists.

```bash
POLARS_MAX_THREADS=10 python src/transformation/clean_taxi_data.py --year 2025 --month 1
python -m src.forecasting.train \
  --input data/processed/hourly_demand_2025-01.parquet \
  --missing-policy zero --validation-start 2025-01-22 --test-start 2025-01-26 \
  --horizon-hours 24 --output-dir artifacts/forecasting/replay_january_2025
```

The documented canonical directory is
`artifacts/forecasting/final_january_2025_r2` (run ID `dc7f1d96710596fd`).
That directory is a local artifact, not a Git object. A replay can match the
published metrics and still receive a new run ID, because the ID includes
source and environment hashes.

8. Verify the new run and exercise the dashboard and assistant readers.
   `--check-consumers` does not call OpenAI.

```bash
python -m src.forecasting.verify \
  --run-dir artifacts/forecasting/replay_january_2025 \
  --input data/processed/hourly_demand_2025-01.parquet \
  --report-dir artifacts/forecasting/replay_january_2025_verification \
  --check-consumers
```

9. Launch Streamlit locally.

```bash
streamlit run src/dashboard/app.py
```

Open http://localhost:8501. If that port is taken, Streamlit prints another
local URL.

10. Launch the Docker dashboard. The image does not contain data or model
    files. Mount them read-only.

```bash
docker build -t nyc-taxi-dashboard .
docker run --rm -p 8501:8501 \
  -v "$PWD/data:/app/data:ro" \
  -v "$PWD/artifacts/forecasting:/app/artifacts/forecasting:ro" \
  nyc-taxi-dashboard
```

Other runbooks, not repeated here:

- NOAA download and the five-task Airflow DAG: [`docs/pipeline_runbook.md`](docs/pipeline_runbook.md)
- PostgreSQL load and the six SQL queries: [`docs/database_implementation.md`](docs/database_implementation.md)
- Forecast contract and the canonical run: [`docs/forecasting_implementation.md`](docs/forecasting_implementation.md)

## Demonstration walkthrough

Use the January–March Parquet and a forecast directory produced in the steps
above. Counts below are the previously checked values for those files, from
[`docs/database_implementation.md`](docs/database_implementation.md) and
[`docs/assistant_week3.md`](docs/assistant_week3.md).

1. **Historical demand.** In the sidebar, select
   `hourly_demand_2025-01_to_2025-03.parquet` and keep the full date range.
   Open **Overview**. The verified file contains 11,197,642 pickups and 261
   zones. The page also shows the busiest hour in the selected range, the top
   zones, and the borough split of the selected file.
2. **Zone comparison.** In the sidebar zone list, include Midtown Center
   (161), Upper East Side South (237), Upper East Side North (236), and JFK
   Airport (132). Open **Zone Comparison** for each zone’s total, share,
   average per day, and peak hour. Open **Time Patterns** for hour-of-day,
   day-of-week, and the hour-by-weekday heatmap of the zones selected in the
   sidebar. Those charts follow the sidebar selection. The citywide SQL
   result is separate: 18:00 leads with 843,225 pickups, and the SQL ranking
   starts at 513,556 pickups in zone 161.
3. **Forecast backtest and historical cutoff.** In the sidebar, choose the
   forecast run. Open **Forecast**, then expand **Run provenance** for the
   run ID, model version, training input file name, and the train, validation,
   and test windows. **1 · Backtest** plots one-step predictions against
   held-out actuals. The metrics table is pickups per zone-hour. On the
   documented January test window, XGBoost MAE is 3.892264 and RMSE is
   12.036415; the previous-week baseline MAE is 4.736512 and RMSE is
   15.546248. **2 · Historical-cutoff forecast** is the scenario issued at
   2025-02-01 00:00 with data through 2025-01-31 23:00. Select zone 161. The
   canonical run `dc7f1d96710596fd` predicts 109.3299789428711 pickups at
   2025-02-01 00:00. With the three-month file selected, February 1
   observations can be drawn beside that forecast. They were not model inputs.
4. **Assistant.** Open **Assistant**. Under **Demo questions (one click, offline)**,
   click the four buttons. They call `query_demand` with no API key.
   - `Busiest zones on Mar 14, 2025, 6-7 p.m.` returns zones 161, 237, and 236 with 569, 489, and 448 pickups.
   - `Compare zones 161 and 236, Feb 28 11 p.m. to Mar 1 1 a.m.` returns 470 and 165 pickups.
   - `Model forecast for zone 161 at midnight, Feb 1, 2025` returns about 109.33 pickups, with the selected run ID. The canonical value is 109.3299789428711.
   - `Model forecast for zone 161 at 6 p.m., Mar 14, 2025 (expected: not found)` returns `not_found`. That hour exists in the historical file and is outside this forecast.
5. **Provenance and limits.** The provenance panel states the missing-hour
   policy. The headline error mixes observed rows and assumed zeros. The
   forecast is a February 1, 2025 scenario, not a live December 2026
   prediction. The optional natural-language box calls OpenAI only when
   `OPENAI_API_KEY` is set in the process environment. Without a key, the tab
   reports `unavailable` / `missing_api_key`, and the demo buttons still work.

## Eight data engineering principles

Each row is a decision in this repository. The longer discussion is
[`docs/data_engineering_principles.md`](docs/data_engineering_principles.md).

| Principle | Decision in this project | Why it matters | Evidence |
|---|---|---|---|
| Scalability | Polars scans monthly trip Parquet and writes compact zone-hour aggregates. The database load is 321,886 aggregate rows, not 11 million raw trips. | The heavy files stay columnar and local. Downstream tools share a small table. | [`src/transformation/process_multiple_months.py`](src/transformation/process_multiple_months.py) |
| Modularity | Ingestion, transformation, quality, database, forecasting, assistant, dashboard, and the DAG live in separate packages. | One owner can change a module without rewriting the others, as long as the hourly contract holds. | `src/`, [`dags/taxi_demand_pipeline.py`](dags/taxi_demand_pipeline.py) |
| Reusability | The same hourly schema feeds SQL, XGBoost, the dashboard, and the assistant. Cleaning for one month is reused by the multi-month job. | A new consumer does not invent a second aggregation. | [`data/README.md`](data/README.md) |
| Observability | Airflow records task state and logs. Quality and weather jobs write JSON reports. Forecast runs carry a run ID, input hash, and manifest. | A failed step or a mixed-up model file can be identified without guessing. | [`docs/airflow_pipeline.md`](docs/airflow_pipeline.md), [`docs/forecasting_implementation.md`](docs/forecasting_implementation.md) |
| Data governance | TLC and NOAA sources, station ID, date window, grain, and units are written down. Pickup counts stay distinct from unmet demand. | A reader can tell what was measured and what was not. | [`docs/final_architecture.md`](docs/final_architecture.md) |
| Reliability | Quality checks reconcile raw and valid counts. The database loader validates, upserts, and reconciles inside one transaction. Airflow retries a failed task twice. | A bad file or a partial load fails closed. | [`docs/database_implementation.md`](docs/database_implementation.md), `tests/` |
| Efficiency | Trips are aggregated to hours, and then to days, before the 90-row weather join. | The weather comparison does not attach a station row to every trip. | [`src/transformation/weather_taxi_analysis.py`](src/transformation/weather_taxi_analysis.py) |
| Security | Secrets stay in environment variables. Generated data and `.env` files are gitignored. Assistant lookups are read-only and cannot set file paths. The dashboard image runs as a non-root user. | A demo does not require committed credentials or a writable data mount. | [`.gitignore`](.gitignore), [`src/database/.env.example`](src/database/.env.example), [`Dockerfile`](Dockerfile) |

## Project timeline and milestones

Dates below are the Git author dates on `main` through
`ed531bd11d13cf25a24734e7bdd7a088c7315e91` (December 2, 2026). The course
weeks are the suggested review windows. Work is listed on the day it was
committed, not on an earlier planned day. Not every member committed in
every week.

| Phase | Planned focus | Commits and merges | Verified outcome |
|---|---|---|---|
| Week 1: November 16–22, 2026 | Repository, first ingestion path, and initial application modules | November 22: Evelyn Wang initialized the repo and added TLC download plus the Polars hourly transform (pull request #1). Haoyan Zhong added the first Streamlit app and CI workflow (pull request #2). Royce Zhang added the first assistant tools (pull request #3). Steven Xu has no commit in this window. Haoran Wang’s schema verification notes are dated November 22; the schema commit landed on November 23. | January 2025: 3,475,226 raw trips, 3,475,080 valid pickups, 96,989 zone-hour rows. Documented in [`data/README.md`](data/README.md) as Week 1 evidence. |
| Week 2: November 23–29, 2026 | Three-month ETL, database loading, forecasting, and a data-backed UI | November 23: Haoran Wang committed the four-table schema, ERD, constraints, and SQL tests (`d91fd40`). November 28: Evelyn Wang added multi-month ingestion, transformation, quality checks, and the three-task Airflow DAG (pull request #4). Steven Xu added persistence baselines and XGBoost (pull request #5). November 29: Haoyan Zhong’s real-data dashboard merged (pull request #6). Royce Zhang’s Parquet queries and function-calling path merged (pull request #7). Haoran Wang’s loader, idempotent upserts, reconciliation, and six-query verification merged in pull request #8, which also carries the November 23 schema work (`faacfbe`, `d7f35f7`, `18a27a2`). | Three-task Airflow success on November 28, 2026. PostgreSQL load on November 29, 2026: 321,886 demand rows and pickup sum 11,197,642, with a replay that changed zero rows. |
| Week 3 and final integration: November 30–December 4, 2026 | Second data source, forecast contract, and dashboard integration | November 30: Evelyn Wang added NOAA ingestion, the daily join, and the five-task DAG (pull request #10). Royce Zhang published the structured assistant API (pull request #9, merged December 1). December 1: Steven Xu published the forecast artifact contract and verification (pull request #12). Haoyan Zhong connected the assistant API, split backtests from cutoff forecasts, and updated the dashboard guide (pull request #13, merged December 2). December 2: Royce Zhang aligned the assistant demo with the canonical January forecast (pull request #14). No later implementation commit is on `main` as of December 4, 2026. | Five-task Airflow success on November 30, 2026 (14.988 seconds, 5 of 5 tasks). Forecast contract recorded December 1, 2026. Final main CI succeeded on December 2, 2026. |

## Team responsibilities and shared deliverables

| Component | Owner | Code | Documentation |
|---|---|---|---|
| Ingestion, Polars, NOAA, Airflow | Evelyn Wang | [`src/ingestion/`](src/ingestion/), [`src/transformation/`](src/transformation/), [`dags/`](dags/) | [`pipeline_runbook.md`](docs/pipeline_runbook.md), [`airflow_pipeline.md`](docs/airflow_pipeline.md) |
| PostgreSQL and SQL | Haoran Wang | [`src/database/`](src/database/), [`sql/`](sql/) | [`database_implementation.md`](docs/database_implementation.md), [`erd.md`](docs/erd.md) |
| Forecasting and XGBoost | Steven Xu | [`src/forecasting/`](src/forecasting/) | [`forecasting_implementation.md`](docs/forecasting_implementation.md) |
| AI Driver Assistant | Royce Zhang | [`src/assistant/`](src/assistant/) | [`assistant_week3.md`](docs/assistant_week3.md) |
| Streamlit, Docker, CI | Haoyan Zhong | [`src/dashboard/`](src/dashboard/), [`Dockerfile`](Dockerfile), [`.github/workflows/`](.github/workflows/) | [`dashboard_deployment.md`](docs/dashboard_deployment.md) |

| Member | Contribution |
|---|---|
| Evelyn Wang | Built the TLC downloaders, the Polars cleaning and hourly aggregation, the data-quality report, the NOAA daily ingest, and the Airflow DAG. Extended the pipeline from one month to January–March and from three tasks to the current five-task weather join. |
| Haoran Wang | Specified the four-table schema and ERD, relational constraints, and SQL tests. Wrote the transactional Parquet loader, idempotent upserts, and post-load reconciliation. Ran the real PostgreSQL load and the six analytical queries, and saved the verification snapshot. Pull request #8 is the merge that brought this body of work to `main`; the branch contains the schema commit and the later loader and test commits, so the contribution is larger than a single pull-request title. |
| Steven Xu | Defined the January experiment, three persistence baselines, and the XGBoost model. Published the artifact contract, manifests, and a verifier that checks metrics, hashes, and downstream readers. Documented the February 1, 2025 historical-cutoff scenario and the effect of zero-fill on the scores. |
| Royce Zhang | Implemented the assistant from early tool stubs to Parquet-backed queries and an allowlisted function-calling loop. Exposed `query_demand` for the dashboard, checked the four demo questions against the canonical forecast, and kept numerical answers in application code. |
| Haoyan Zhong | Built the six-tab Streamlit dashboard, wired it to real Parquet, forecast provenance, and the assistant API, and added the dashboard Docker image and GitHub Actions jobs. Separated observed series, backtests, and historical-cutoff forecasts in the interface. |

The Final Report is jointly written and reviewed by all five members. The
Final Presentation Video is jointly planned, produced, edited, and reviewed.
Each contributor prepares and narrates their own technical demonstration
segment. Those two course submissions are not files in this repository.

## Testing and CI

Local commands, from the repository root:

```bash
python -m compileall -q src tests dags
env -u OPENAI_API_KEY python -m pytest -q
env -u OPENAI_API_KEY python -m src.dashboard.smoke_check
```

Unset `OPENAI_API_KEY` so tests stay on the mocked provider path. PostgreSQL
integration tests run only when `TAXI_TEST_DATABASE_URL` points at the
disposable database `taxi_loader_test`. The default pytest run skips those
six tests. Instructions:
[`docs/database_implementation.md`](docs/database_implementation.md).

[GitHub Actions run 46902202239](https://github.com/hanhan572/nyc-taxi-demand-forecasting/actions/runs/46902202239)
is the successful CI run on final `main` commit
`ed531bd11d13cf25a24734e7bdd7a088c7315e91`, triggered by the pull request #14
merge on December 2, 2026. Both jobs succeeded:

- **Syntax, import check, and pytest.** Installs `requirements.txt`, runs `compileall` on `src`, `tests`, and `dags`, imports the dashboard modules, runs pytest, and runs the dashboard smoke check. The log reports `300 passed, 6 skipped in 15.51s` and `SMOKE CHECK PASSED: 6 tabs rendered, 4 metrics, assistant lookup ok` on a synthetic fixture.
- **Docker build and smoke test.** Builds `nyc-taxi-dashboard:ci`, runs the same smoke check inside the image, starts the container with synthetic fixtures, and records `ok` from `/_stcore/health`.

CI does not download TLC or NOAA data, train XGBoost, load PostgreSQL, or
call the OpenAI API. `OPENAI_API_KEY` and `DATABASE_URL` are empty in the
workflow. The six opt-in PostgreSQL tests are the skipped tests. An earlier
branch run (#49, commit `c5c7d3c`) also passed; the run above is the one on
the current `main` commit.

Workflow file: [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

## Limitations and future work

These boundaries are part of the project design or of what was actually
executed.

- Observations cover historical Q1 2025 only.
- There is no live taxi forecast. The published scenario uses a February 1, 2025 cutoff.
- Hourly Parquet omits unobserved zone-hours. The forecasting evaluation uses an explicit zero-fill policy, and that policy affects MAE and RMSE.
- The dashboard's Time Patterns view treats missing zone-hour combinations as zero when calculating calendar-day averages. The stored hourly Parquet and PostgreSQL tables retain only observed combinations.
- The NOAA comparison is descriptive. It is not a causal weather effect and it is not a model feature.
- Forecast CSV mappings exist. Loading them into live PostgreSQL was not confirmed.
- A live OpenAI API call was not verified. Offline structured queries were.
- Airflow orchestrates the five upstream ETL and weather tasks only.
- The root `requirements.txt` is not fully version-pinned.
- Timestamps are timezone-naive NYC wall times, so daylight-saving gaps and repeated hours are not represented.

## Final deliverables

| Deliverable | Status |
|---|---|
| Source repository | https://github.com/hanhan572/nyc-taxi-demand-forecasting at `ed531bd11d13cf25a24734e7bdd7a088c7315e91` |
| Final report | Written and reviewed by the team. Submitted separately through the course platform. No report file is stored in this repository. |
| Final presentation video | Planned, produced, edited, and reviewed by the team. Submitted separately through the course platform. No video file is stored in this repository. |
| Documentation and verification | This README, the `docs/` guides, `src/database/evidence/verification.json`, the Airflow screenshot [`docs/evidence/01_week3_airflow_multisource_success.png`](docs/evidence/01_week3_airflow_multisource_success.png), and [CI run 46902202239](https://github.com/hanhan572/nyc-taxi-demand-forecasting/actions/runs/46902202239). |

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
├── tests/
├── docs/
├── Dockerfile            # dashboard image
├── Dockerfile.airflow
├── docker-compose.airflow.yml
├── requirements.txt
├── requirements-dashboard.txt
└── .github/workflows/ci.yml
```
