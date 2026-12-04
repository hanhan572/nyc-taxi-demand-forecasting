# Streamlit Dashboard

Dashboard for observed NYC taxi pickup demand, with optional forecasting results.

Full guide (data files, Docker, CI, verified results, limitations):
[`docs/dashboard_deployment.md`](../../docs/dashboard_deployment.md)

## Quick start

From the repository root, with Python 3.11:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python src/ingestion/download_data.py --year 2025 --month 1
python src/transformation/clean_taxi_data.py --year 2025 --month 1
streamlit run src/dashboard/app.py
```

Docker (mount local data and, when present, forecast artifacts read-only):

```bash
docker build -t nyc-taxi-dashboard .
docker run --rm -p 8501:8501 \
  -v "$PWD/data:/app/data:ro" \
  -v "$PWD/artifacts/forecasting:/app/artifacts/forecasting:ro" \
  nyc-taxi-dashboard
```

Tests:

```bash
python -m pytest tests/test_dashboard*.py -v
python -m src.dashboard.smoke_check
```

## Files

| File | Purpose |
|---|---|
| `app.py` | Streamlit UI (6 tabs) |
| `data_loader.py` | Load and validate demand, zone lookup, and forecast runs (with provenance) |
| `analytics.py` | Aggregations used by charts |
| `assistant_client.py` | Adapter to the Assistant API (`src/assistant`) used by the Assistant tab |
| `fixtures.py` | Synthetic test fixtures (never shown as real data) |
| `smoke_check.py` | Headless render check of every tab |
