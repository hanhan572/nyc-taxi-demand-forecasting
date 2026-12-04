# Dashboard Deployment Guide

Owner: Haoyan Zhong (Streamlit dashboard, Docker, CI/CD, application integration)

## 1. Overview

The Streamlit dashboard (`src/dashboard/`) is the application layer of the
project. It reads the team's processed TLC data, the forecasting module's
artifacts, and the Assistant module's query API, and keeps three kinds of
numbers visibly separate:

| Kind | Where it comes from | How it is shown |
|---|---|---|
| **Observed demand** | `data/processed/hourly_demand_*.parquet` (Polars pipeline) | Grey lines, KPI tiles, tables |
| **Model backtest** | `backtest_predictions.parquet`: one-step-ahead predictions on the held-out test period | "1 · Backtest" section, coloured per model, grey "Actual" |
| **Historical-cutoff forecast** | `future_forecasts.parquet`: forecasts issued at the data cutoff | "2 · Historical-cutoff forecast" section, dashed line, cutoff marker, "not a live forecast" notice |

| Tab | Content |
|---|---|
| Overview | KPIs (total pickups, unique zones, avg pickups/day, busiest hour), top 10 zones, demand by borough |
| Historical Demand | Pickup trend for the selected zones (daily or hourly) |
| Zone Comparison | One line per selected zone + summary table (total, share, avg/day, peak hour) |
| Time Patterns | Avg pickups by hour of day, by day of week, and an hour × weekday heatmap |
| Forecast | Run provenance, model metrics, backtest, historical-cutoff forecast with later observations (if the selected dataset covers them) |
| Assistant | Real Assistant API: four verified demo questions, structured offline lookups, optional natural-language mode |

Sidebar filters (dataset, date range, zones up to 8, granularity) and the
**Forecast run** selector apply to all tabs, so the Forecast and Assistant tabs
always read the same run.

### Module layout

| File | Responsibility |
|---|---|
| `src/dashboard/data_loader.py` | Load and validate demand Parquet, zone lookup, and forecast runs (incl. `metadata.json` / `manifest.json` provenance). No Streamlit imports |
| `src/dashboard/analytics.py` | Pure pandas aggregations used by charts |
| `src/dashboard/assistant_client.py` | Adapter to the Assistant API: request building, NYC time conversion, never-raise wrappers |
| `src/dashboard/app.py` | Streamlit UI only |
| `src/dashboard/fixtures.py` | Tiny **synthetic** fixtures for tests and smoke checks only |
| `src/dashboard/smoke_check.py` | Headless check that every tab renders and one Assistant lookup succeeds (CI and Docker) |

## 2. Data and artifact expectations

| Path (relative to repo root) | Required | Produced by |
|---|---|---|
| `data/processed/hourly_demand_2025-01.parquet` | Yes (default dataset) | `src/transformation/clean_taxi_data.py` |
| `data/processed/hourly_demand_2025-01_to_2025-03.parquet` | Optional (selectable; needed for Assistant demo questions 1–2) | `src.transformation.process_multiple_months` |
| `data/raw/taxi_zone_lookup.csv` | Optional (zone names, boroughs) | `src/ingestion/download_data.py` |
| `artifacts/forecasting/<run>/future_forecasts.parquet` | Optional (enables Forecast tab and forecast lookups) | `src.forecasting.train` |
| `artifacts/forecasting/<run>/backtest_predictions.parquet` | Optional | same |
| `artifacts/forecasting/<run>/model_comparison.csv` | Optional | same |
| `artifacts/forecasting/<run>/metadata.json`, `manifest.json` | Optional (provenance panel) | same |

Demand schema (shared contract): `location_id` (int), `hour` (timezone-naive NYC
local datetime, whole hours), `pickup_count` (int ≥ 0). The loader rejects missing
columns, wrong types, nulls, negative counts, non-whole hours, timezone-aware
timestamps, and duplicate `(location_id, hour)` keys.

Forecast files are read, never modified. Required columns: `location_id`,
`forecast_hour`, `predicted_demand`, `model_name` (plus `actual_demand` for
backtests). When present, `prediction_kind` must be `future_from_data_cutoff`
for future forecasts and `rolling_one_step_backtest` for backtests, and the
`run_id` in predictions, `metadata.json` and `manifest.json` must agree. Invalid
runs are reported with an error and not displayed. The provenance panel shows
only the **file name** of the training input, never a local path.

Overrides: `DASHBOARD_DATA_DIR` (default `data`) and `DASHBOARD_FORECAST_DIR`
(default `artifacts/forecasting`).

Regenerate data (repository root):

```bash
python src/ingestion/download_data.py --year 2025 --month 1
python src/transformation/clean_taxi_data.py --year 2025 --month 1
python -m src.ingestion.download_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.process_multiple_months --year 2025 --months 1 2 3
```

The multi-month scripts import `src.*`, so they must be run with `python -m`.

Generate a forecast run (parameters from `docs/forecasting_implementation.md`):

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

Synthetic data is used **only** in automated tests and smoke checks; the app
never falls back to it.

## 3. Local setup

Python **3.11** is required for the full test suite (CI uses 3.11).
`src/assistant/agent.py` uses `str | None` syntax, which fails on Python 3.9.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run src/dashboard/app.py
```

Open http://localhost:8501 (Streamlit picks the next free port if 8501 is busy).
If conda is active, run `conda deactivate` first so `python` resolves to
`.venv/bin/python`.

### Assistant tab

- **Demo questions** and **Structured lookup** call
  `src.assistant.agent.query_demand` offline. No API key is needed.
- **Ask in natural language** calls `ask_assistant`, which uses the OpenAI API
  only if `OPENAI_API_KEY` is set in the shell that starts Streamlit
  (`export OPENAI_API_KEY=...`). Without it the tab shows
  `unavailable / missing_api_key`. Never put keys in files, the repository,
  or screenshots.
- `historical_path` is the dataset selected in the sidebar;
  `forecast_path` is the selected run's `future_forecasts.parquet`.
- Every answer shows its status, the Assistant's text, and a source label
  ("Observed historical data" or "Model forecast (historical-cutoff scenario,
  not live) · run …").

## 4. Docker

The image installs only `requirements-dashboard.txt` (streamlit, pandas, numpy,
pyarrow, polars, openai; altair comes with streamlit) and copies only
`src/dashboard` and `src/assistant`. XGBoost is not needed: the dashboard reads
forecast files, it does not run the model. Data, model artifacts, and `.env`
files are excluded by `.dockerignore` and must be mounted at runtime.

```bash
docker build -t nyc-taxi-dashboard .

docker run --rm -d --name dashboard -p 8501:8501 \
  -v "$PWD/data:/app/data:ro" \
  -v "$PWD/artifacts/forecasting:/app/artifacts/forecasting:ro" \
  nyc-taxi-dashboard
```

Omit the second `-v` if no forecasting artifacts exist. If host port 8501 is
already in use, map another host port, e.g. `-p 8502:8501`, and open
http://localhost:8502. For the optional natural-language mode, add
`-e OPENAI_API_KEY` (passes the value from your shell without writing it
anywhere); this path was not verified, see §7.

Verify:

```bash
docker ps --filter name=dashboard
curl -fsS http://localhost:8501/_stcore/health
docker run --rm nyc-taxi-dashboard python -m src.dashboard.smoke_check
docker stop dashboard
```

Expected: container status `(healthy)`, health endpoint returns `ok`, smoke
check prints `SMOKE CHECK PASSED: ... assistant lookup ok ...`.

## 5. CI workflow (`.github/workflows/ci.yml`)

Runs on pushes to `main` / `feature/**` and on PRs to `main`. No network data
downloads, database, or API keys (`OPENAI_API_KEY` and `DATABASE_URL` are set
to empty strings).

**Job `test`** (Python 3.11):
1. `pip install -r requirements.txt`
2. `python -m compileall -q src tests dags`
3. Import check of dashboard modules
4. `python -m pytest -v` (whole project)
5. `python -m src.dashboard.smoke_check`

**Job `docker`** (after `test`):
1. `docker build`
2. Smoke check of all tabs and one Assistant lookup **inside the image**
   (fails if, for example, `polars` is missing from the image)
3. Write synthetic fixtures, run the container with them mounted, and poll
   `/_stcore/health`

Any failing test, render exception, `st.error`, failed Assistant lookup, or
failed health check fails the workflow.

## 6. Testing

```bash
env -u OPENAI_API_KEY python -m pytest tests/test_dashboard*.py -v
env -u OPENAI_API_KEY python -m pytest -q
env -u OPENAI_API_KEY python -m src.dashboard.smoke_check
```

Use `python -m pytest`, not bare `pytest`, so `src.*` imports resolve.

Coverage: Parquet loading (including a file written by the real
`build_hourly_demand`), missing and empty inputs, invalid schemas and values,
zone lookup (including literal `N/A` values), all chart aggregations with
hand-checked numbers, zone selection and comparison, forecast run discovery,
`prediction_kind` and `run_id` consistency, provenance (file name only),
separation of observed / forecast / later-observed series, NYC time conversion
across DST changes, Assistant requests against the real `query_demand`,
missing API key, missing Assistant module, unexpected exceptions, and
Streamlit `AppTest` runs of every tab.

## 7. Verified outcomes

### Week 3 (December 1, 2026; macOS, Python 3.11.18)

| Check | Result |
|---|---|
| Full test suite on `feature/dashboard-final` | 300 passed, 6 skipped (PostgreSQL opt-in tests) |
| Smoke check (local and inside the Docker image) | `SMOKE CHECK PASSED: 6 tabs rendered, 4 metrics, assistant lookup ok` |
| Real January–March 2025 data | 321,886 zone-hour rows; 11,197,642 pickups; 261 zones; 2025-01-01 00:00 to 2025-03-31 23:00. Matches `docs/pipeline_runbook.md` and `docs/database_implementation.md` |
| Forecast run `replay_january_2025` | `src.forecasting.verify`: `passed`; consumers dashboard and assistant `passed`; run `0fdfdaa7c6133e4b`; 6,240 future rows |
| Reproduction of the forecasting module's final run | Input SHA-256 `61e196c2…` and model SHA-256 `9376620f…` equal the values in `docs/forecasting_implementation.md`; XGBoost validation MAE 3.671328 / RMSE 11.408004 and test MAE 3.892264 / RMSE 12.036415 match to six decimals |
| Assistant demo 1 (busiest zones, Mar 14 2025 18:00–19:00) | 161, 237, 236 with 569, 489, 448 pickups. Matches `docs/assistant_week3.md` |
| Assistant demo 2 (zones 161 vs 236, Feb 28 23:00 – Mar 1 01:00) | 470 and 165 pickups. Matches `docs/assistant_week3.md` |
| Assistant demo 3 (forecast, zone 161, 2025-02-01 00:00) | 109.3299789428711, run `0fdfdaa7c6133e4b`. Equals the expected value for the final run in `docs/forecasting_implementation.md` |
| Assistant demo 4 (forecast, zone 161, Mar 14 18:00) | `not_found` |
| Docker image with mounted real data and artifacts | Container `(healthy)` on http://localhost:8502; demo 3 showed 109.3299789428711 |
| GitHub Actions on this branch | Run #49, commit `c5c7d3c`: test and Docker jobs passed (2m 12s) |
| Final `main` CI | [Run 46902202239](https://github.com/hanhan572/nyc-taxi-demand-forecasting/actions/runs/46902202239), commit `ed531bd`, December 2, 2026: both jobs succeeded. Pytest log: 300 passed, 6 skipped. In-image smoke check passed. Container health returned `ok`. Synthetic fixtures only. |

Not verified:
- The natural-language (OpenAI) path: no API key was used; the tab's
  `missing_api_key` handling was verified instead.
- PostgreSQL as a dashboard data source (the dashboard reads Parquet).

### Week 2 (November 28, 2026; history)

| Check | Result |
|---|---|
| Full test suite | 90 passed |
| Real January 2025 data | 96,989 rows; 3,475,080 pickups; 261 zones; busiest hour 2025-01-16 18:00 (13,288) |
| Borough split (January 2025) | Manhattan 88.90%, Queens 8.49%, Brooklyn 1.90%, Bronx 0.42%, Unknown (zone 264) 0.23%, N/A / Outside of NYC (zone 265) 0.04%, EWR 0.01%, Staten Island 0.01% |
| Docker + GitHub Actions | Container healthy; runs #17 and #18 passed |

## 8. Known limitations

- The data contains only observed zone-hours. Per-day averages (Time Patterns)
  divide by calendar days, so a zone-hour with no rows counts as 0 pickups.
- Forecasts are **historical-cutoff scenarios** (issued 2025-02-01 00:00 for the
  documented run), not live predictions. Later observations are shown only
  when the selected dataset covers the forecast window, and only for comparison.
- The forecast file layout follows contract `taxi-forecast-artifacts-v1`
  (`src/forecasting/artifacts.py`). If it changes, update
  `data_loader.FORECAST_COLUMNS` and the related tests.
- Run IDs include source and environment hashes, so a reproduction on another
  machine gets a different run ID even when the model file is identical.
- PostgreSQL is not used by the dashboard; `load_hourly_demand("postgres")`
  raises `NotImplementedError`.
- The Assistant's answer text prints raw floats (e.g. `109.3299789428711`);
  formatting is owned by the Assistant module.
- `requirements.txt` is unpinned, so CI can break when an upstream package changes.
- On narrow windows, Streamlit can truncate long KPI values; widen the window.
