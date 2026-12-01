# Dashboard Deployment Guide

Owner: Haoyan Zhong (Streamlit dashboard, Docker, CI/CD)

## 1. Overview

The Streamlit dashboard (`src/dashboard/`) visualizes **observed** hourly NYC
TLC yellow taxi pickups produced by the team's Polars pipeline, and displays
**model output** from the forecasting module when it is available. Observed
data and predictions are always shown as separate, labeled series.

| Tab | Content |
|---|---|
| Overview | KPIs (total pickups, unique zones, avg pickups/day, busiest hour), top 10 zones, demand by borough |
| Historical Demand | Pickup trend for the selected zones (daily or hourly) |
| Zone Comparison | One line per selected zone + summary table (total, share, avg/day, peak hour) |
| Time Patterns | Avg pickups by hour of day, by day of week, and an hour × weekday heatmap |
| Forecast | Model metrics, holdout backtest (actual vs predicted), and forecasts after the data cutoff; "Forecasts unavailable" when no model output exists |
| Assistant | Clearly labeled placeholder; offline preview of the assistant's **mock** tools; no API calls |

Sidebar filters (dataset, date range, zones up to 8, granularity) apply to all tabs.

### Module layout

| File | Responsibility |
|---|---|
| `src/dashboard/data_loader.py` | Load and validate Parquet / zone lookup / forecast files (no Streamlit imports) |
| `src/dashboard/analytics.py` | Pure pandas aggregations used by charts |
| `src/dashboard/app.py` | Streamlit UI only |
| `src/dashboard/fixtures.py` | Tiny **synthetic** fixtures for tests and smoke checks only |
| `src/dashboard/smoke_check.py` | Headless check that every tab renders (used in CI and Docker) |

## 2. Data file expectations

| Path (relative to repo root) | Required | Produced by |
|---|---|---|
| `data/processed/hourly_demand_2025-01.parquet` | Yes (default dataset) | `src/transformation/clean_taxi_data.py` |
| `data/processed/hourly_demand_YYYY-MM_to_YYYY-MM.parquet` | Optional (selectable) | `src/transformation/process_multiple_months.py` |
| `data/raw/taxi_zone_lookup.csv` | Optional (zone names, boroughs) | `src/ingestion/download_data.py` |
| `artifacts/forecasting/<run>/future_forecasts.parquet` | Optional | `src/forecasting/train.py` (on `feature/xgboost-forecasting`) |
| `artifacts/forecasting/<run>/backtest_predictions.parquet` | Optional | same |
| `artifacts/forecasting/<run>/model_comparison.csv` | Optional | same |

Demand schema (shared contract): `location_id` (int), `hour` (timezone-naive NYC
local datetime, whole hours), `pickup_count` (int ≥ 0). The loader rejects missing
columns, wrong types, nulls, negative counts, non-whole hours, timezone-aware
timestamps, and duplicate `(location_id, hour)` keys.

Forecast files are read, never modified. Required columns: `location_id`,
`forecast_hour`, `predicted_demand`, `model_name` (plus `actual_demand` for
backtests). Invalid files are reported with an error and not displayed.

Overrides: `DASHBOARD_DATA_DIR` (default `data`) and `DASHBOARD_FORECAST_DIR`
(default `artifacts/forecasting`).

If the data is missing, the dashboard shows the commands to regenerate it:

```bash
python src/ingestion/download_data.py --year 2025 --month 1
python src/transformation/clean_taxi_data.py --year 2025 --month 1
```

Optional multi-month file:

```bash
python -m src.ingestion.download_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.process_multiple_months --year 2025 --months 1 2 3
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

Open http://localhost:8501. If conda is active, run `conda deactivate` first so
`python` resolves to `.venv/bin/python`.

## 4. Docker

The image installs only `requirements-dashboard.txt` (streamlit, pandas, numpy,
pyarrow; altair comes with streamlit) and copies only `src/dashboard` and
`src/assistant`. Data, model artifacts, and `.env` files are excluded by
`.dockerignore` and must be mounted at runtime. No secrets are needed.

```bash
docker build -t nyc-taxi-dashboard .

docker run --rm -d --name dashboard -p 8501:8501 \
  -v "$PWD/data:/app/data:ro" \
  -v "$PWD/artifacts/forecasting:/app/artifacts/forecasting:ro" \
  nyc-taxi-dashboard
```

Omit the second `-v` if no forecasting artifacts exist. If port 8501 is already
in use on the host, map another host port, e.g. `-p 8502:8501`, and open
http://localhost:8502.

Verify:

```bash
docker ps --filter name=dashboard
curl -fsS http://localhost:8501/_stcore/health
docker run --rm nyc-taxi-dashboard python -m src.dashboard.smoke_check
docker stop dashboard
```

Expected: container status `(healthy)`, health endpoint returns `ok`, smoke
check prints `SMOKE CHECK PASSED`.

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
2. Smoke check of all tabs **inside the image**
3. Write synthetic fixtures, run the container with them mounted, and poll
   `/_stcore/health`

Any failing test, render exception, `st.error`, or failed health check fails
the workflow.

## 6. Testing

```bash
python -m pytest tests/test_dashboard.py tests/test_dashboard_data.py tests/test_dashboard_analytics.py -v
python -m pytest -q
python -m src.dashboard.smoke_check
```

Use `python -m pytest`, not bare `pytest`, so `src.*` imports resolve.

Coverage: Parquet loading (including a file written by the real
`build_hourly_demand`), missing and empty inputs, invalid schemas and values,
zone lookup (including literal `N/A` values), all chart aggregations with
hand-checked numbers, zone selection and comparison, forecast discovery,
validation and display, and Streamlit `AppTest` runs of every tab.

## 7. Verified outcomes (Week 2, November 28, 2026)

| Check | Environment | Result |
|---|---|---|
| Full test suite | macOS, Python 3.11.18 | 90 passed |
| Smoke check | macOS, Python 3.11.18 | `SMOKE CHECK PASSED` (6 tabs) |
| Real January 2025 data in dashboard | macOS | 96,989 zone-hour rows; 3,475,080 pickups; 261 zones; 2025-01-01 00:00 to 2025-01-31 23:00; avg 112,099 pickups/day; busiest hour 2025-01-16 18:00 with 13,288 pickups. Matches `data/README.md`. |
| Borough split (January 2025) | macOS | Manhattan 88.90%, Queens 8.49%, Brooklyn 1.90%, Bronx 0.42%, Unknown (zone 264) 0.23%, N/A / Outside of NYC (zone 265) 0.04%, EWR 0.01%, Staten Island 0.01% |
| `docker build` + container with mounted real data | macOS, Docker | Container `(healthy)`; dashboard showed the same KPIs on http://localhost:8502 |
| Smoke check inside image | macOS, Docker | `SMOKE CHECK PASSED` |
| GitHub Actions | Run #17, commit `39ac754` | Both jobs passed (1m 45s) |

Not yet verified:
- Forecast tab with **real** model output: the forecasting module is not merged
  into `main`. The tab was tested with synthetic fixtures and with the file
  format produced by `src/forecasting/train.py`, but not with a real model run.
- Live LLM assistant: not connected to the dashboard by design.

## 8. Known limitations

- The data contains only observed zone-hours. Per-day averages (Time Patterns)
  divide by calendar days, so a zone-hour with no rows counts as 0 pickups.
- The forecast file layout follows the forecasting module's current exports
  (`artifacts/forecasting/<run>/`). If that contract changes, update
  `data_loader.FORECAST_COLUMNS` and the related tests.
- PostgreSQL is not used yet; `load_hourly_demand("postgres")` raises
  `NotImplementedError`.
- The Assistant tab shows only the assistant module's hard-coded **mock** values.
- `requirements.txt` is unpinned, so CI can break when an upstream package changes.
- On narrow windows, Streamlit can truncate long KPI values; widen the window.
