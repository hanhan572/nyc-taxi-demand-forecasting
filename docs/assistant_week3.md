# Driver Assistant integration

Royce Zhang · Duke IDS706 · Week 3

## Streamlit handoff

Import the two public functions from `src.assistant.agent`. `query_demand` runs
locally with Polars. `ask_assistant` makes an OpenAI Responses API request.

```python
from src.assistant.agent import ask_assistant, query_demand

result = query_demand(
    "compare_zones",
    {
        "location_ids": [161, 236],
        "start_hour": "2025-02-28T23:00:00-05:00",
        "end_hour": "2025-03-01T01:00:00-05:00",
    },
    historical_path="data/processed/hourly_demand_2025-01_to_2025-03.parquet",
)

# Streamlit can display result["answer"] and use result["results"] for tables.
```

```python
query_demand(tool, arguments, *, historical_path=None, forecast_path=None)
ask_assistant(question, *, historical_path=None, forecast_path=None)
```

- `tool` is a case-sensitive name from the table below. `arguments` is a Python
  `dict` with exactly the listed keys. Supply `limit` explicitly for rankings.
- `question` is a string of 1–2,000 characters containing non-whitespace text.
  The live tool loop can request missing dates, hours, or TLC IDs.
- Both paths are keyword-only application settings and accept `str`, `Path` or
  `None`. Pass the Dashboard's selected processed Parquet and the selected
  run's `future_forecasts.parquet` when available. `None` resolves through
  `TAXI_ASSISTANT_HISTORICAL_PATH` or `TAXI_ASSISTANT_FORECAST_PATH`, then
  defaults to `data/processed/hourly_demand_2025-01.parquet` or
  `artifacts/forecasting/future_forecasts.parquet`, respectively. Paths are
  trusted app configuration and belong outside query arguments and widgets.
- Install `polars` in the Dashboard runtime, including its Docker image, to
  import the Assistant and run local lookups. Install `openai` for the optional
  natural-language mode. Set `OPENAI_API_KEY` in the process environment and
  optionally set `OPENAI_MODEL` (default `gpt-4.1-mini`). Application code
  can call `ask_assistant(question, historical_path=path, forecast_path=path)`
  on submission. Use `st.text(result["answer"])` for plain text.

| `tool` | Required `arguments` | Successful result fields besides shared fields |
|---|---|---|
| `get_hourly_demand` | `location_id`, `hour` | `location_id`, `hour`, `pickup_count` |
| `get_high_demand_zones` | `start_hour`, `end_hour`, `limit` | `start_hour`, `end_hour`, `zones` |
| `compare_zones` | `location_ids`, `start_hour`, `end_hour` | `start_hour`, `end_hour`, `zones`, `missing_location_ids` |
| `get_forecast` | `location_id`, `forecast_hour` | `location_id`, `forecast_hour`, `predicted_pickups`, `model_name`, `model_version`, `run_id`, `prediction_kind`, `forecast_issue_time`, optional `available_through` and `horizon_hours` |

The exact response has four keys. `status` and `code` are machine-readable,
`answer` is display-ready plain text, and `results` is a JSON-serializable list
of the query dictionaries. `query_demand` yields one result. `ask_assistant`
yields up to three results in execution order. A query dictionary with a known
source includes `status`, `source` (`historical` or `model_forecast`),
`timezone` (`America/New_York`), and the normalized selectors. Failed lookups
contain `message` and omit the count. Window results retain their list fields.
Dispatch errors contain `status` and `message`.

| `status` | `code` | Meaning |
|---|---|---|
| `ok` | `None` | At least one lookup succeeded. Inspect each result for partial answers. |
| `not_found` | `not_found` | No matching observation or prediction in the readable source. |
| `unavailable` | `unavailable` | Configured Parquet is missing. |
| `unavailable` | `missing_api_key`, `missing_sdk` | Live mode needs configuration. Offline lookup remains available. |
| `clarification` | `zone`, `time`, `zone_and_time`, `unsupported` | The router returned no tool calls. Use `answer` for the next prompt. |
| `error` | `invalid_request`, `invalid_data` | Invalid question or tool input, or an unreadable or invalid artifact. |
| `error` | `api_error`, `tool_call_limit` | Provider request failure or bounded tool loop. The latter can include partial results. |

For multiple results, precedence is `ok`, `error`, `unavailable`, `not_found`.
When several lookups fail, `invalid_data` takes precedence over a dispatcher
validation error. Setup and provider errors return an empty `results` list.
The Week 2 CLI still emits the individual query dictionaries in offline mode.

## Data and time semantics

- TLC location IDs are integers from 1 to 265. Comparisons require a list of
  two to five distinct IDs, and rankings require an integer `limit` from 1 to
  10. Queries accept whole NYC hours in ISO-8601 with `Z` or an explicit
  offset. Windows are half-open. The query layer rejects ambiguous endpoints
  during the repeated fall hour.
- Observations count recorded TLC pickups. Each zone entry in a window
  contains `location_id`, `pickup_count`, and `observed_hours`. Missing buckets
  are excluded, and explicit zero counts are preserved. Rankings sort by
  decreasing pickups and increasing location ID on ties.
- Forecasts read the [team's final exporter contract](forecasting_implementation.md#consumer-handoff).
  Lookup requires a unique `future_from_data_cutoff`
  row for the zone and target. It preserves the run ID, model version, and
  forecast issue time. The `forecast_hour` selector carries an offset.
  `forecast_issue_time` and `available_through` are offset-free NYC wall-clock
  labels as exported. `available_through` is the start of the latest completed
  input hour. `horizon_hours` measures from issue to target interval end, so
  a target starting at issue time has `horizon_hours=1`. When the provenance
  pair is present, both fields must agree with those semantics. Older minimal
  exports can omit the pair.
- The model forecast is a historical-cutoff demonstration. The assistant
  reads a precomputed output and reports its coverage as provided. Backtest rows
  and historical observations are ineligible as forecasts. The demo uses
  Steven's `final_january_2025_r2` run from [handoff issue #11](https://github.com/hanhan572/nyc-taxi-demand-forecasting/issues/11).
  Point both consumers at that run using `TAXI_ASSISTANT_FORECAST_PATH` and
  `DASHBOARD_FORECAST_DIR`, respectively.

## Security and limitations

The CLI and live path use the same allowlisted, read-only queries. User and
model fields cannot set file paths or execute SQL or code. Function arguments
are size-bounded JSON with duplicate keys rejected and typed validation in the
application. OpenAI receives the submitted question and the selected structured
tool results. The Responses request uses `store=False`, one tool per turn,
and a three-lookup limit. Numerical answers come from the result dictionaries.
Provider failures are returned without upstream error details. The offline
query path uses no provider credentials or network calls. TLC pickup counts are
limited to recorded yellow-taxi trips and do not measure passenger intent or
earnings. Use TLC IDs for deterministic lookups.

[OpenAI Docs on function calling](https://developers.openai.com/api/docs/guides/function-calling)

## Reproduce the real-data demo

Run from the repository root with Python 3.11.16 and the pinned forecasting
dependencies. The January–March historical Parquet contains 321,886 zone-hour
rows and 11,197,642 valid recorded pickups. Generate the canonical January
forecast input after the multi-month ETL. Polars thread count affects Parquet
bytes, so use 10 threads for this export and check the full input hash before
training. The model run covers the first 24 hours of February 1, 2025, NYC time.

```bash
python -m pip install -r requirements.txt -r src/forecasting/requirements.txt
python -m src.ingestion.download_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.process_multiple_months --year 2025 --months 1 2 3
POLARS_MAX_THREADS=10 python -m src.transformation.clean_taxi_data --year 2025 --month 1
printf '%s  %s\n' \
  61e196c260c4be6a05d544e826ecca0b503ca48aaaa36adc65cb407fc7950011 \
  data/processed/hourly_demand_2025-01.parquet | shasum -a 256 -c - && \
python -m src.forecasting.train \
  --input data/processed/hourly_demand_2025-01.parquet \
  --missing-policy zero --validation-start 2025-01-22 --test-start 2025-01-26 \
  --horizon-hours 24 --output-dir artifacts/forecasting/final_january_2025_r2

python -m src.forecasting.verify \
  --run-dir artifacts/forecasting/final_january_2025_r2 \
  --input data/processed/hourly_demand_2025-01.parquet \
  --report-dir artifacts/forecasting/assistant_january_2025_verification --check-consumers
```

The output paths above assume a fresh checkout with no local run or report at
those locations. For a new replay, choose new paths and point the consumers at
the replay. An existing verified `final_january_2025_r2` bundle can be reused.

```bash
export TAXI_ASSISTANT_HISTORICAL_PATH=data/processed/hourly_demand_2025-01_to_2025-03.parquet
export TAXI_ASSISTANT_FORECAST_PATH=artifacts/forecasting/final_january_2025_r2/future_forecasts.parquet
export DASHBOARD_FORECAST_DIR=artifacts/forecasting/final_january_2025_r2

python -m src.assistant.agent --query get_high_demand_zones \
  '{"start_hour":"2025-03-14T18:00:00-04:00","end_hour":"2025-03-14T19:00:00-04:00","limit":3}'
python -m src.assistant.agent --query compare_zones \
  '{"location_ids":[161,236],"start_hour":"2025-02-28T23:00:00-05:00","end_hour":"2025-03-01T01:00:00-05:00"}'
python -m src.assistant.agent --query get_forecast \
  '{"location_id":161,"forecast_hour":"2025-02-01T00:00:00-05:00"}'
python -m src.assistant.agent --query get_forecast \
  '{"location_id":161,"forecast_hour":"2025-03-14T18:00:00-04:00"}'
```

`python -m src.assistant.agent --demo` also runs the deterministic Week 2
demo against whichever paths are configured. On macOS ARM64, XGBoost may
require an OpenMP runtime. See the [environment used for verification](assistant_implementation.md#verification).

| Driver question | Verified answer |
|---|---|
| Which TLC zones were busiest on March 14, 2025, from 6 to 7 p.m.? | Zones 161, 237 and 236 recorded 569, 489 and 448 pickups, respectively. |
| Compare zones 161 and 236 from 11 p.m. February 28 to 1 a.m. March 1. | Zone 161 recorded 470 pickups and zone 236 recorded 165, each across two observed hourly buckets. |
| What did the model predict for zone 161 at midnight February 1? | XGBoost run `dc7f1d96710596fd` predicted `109.3299789428711` pickups. It issued at 00:00 NYC time using observations through the hour that started January 31 at 23:00. |
| Is there a model forecast for zone 161 at 6 p.m. March 14? | `not_found`. The same zone and hour have an observation in the historical dataset, which the forecast lookup does not use. |

The [verification record](assistant_week3_evidence.json) contains the exact
arguments, complete responses and artifact SHA-256 values. The Python and CLI
lookups agreed. Historical counts were separately checked against the TLC trip
files using the ETL validity rules. The positive forecast also matched the
run's CSV export. The replay matched the team handoff's run ID, input hash,
model hash, and Q3 value. It has its own execution ID and manifest hash.

## Local verification

```bash
env -u OPENAI_API_KEY python -m pytest -q tests/test_assistant*.py
env -u OPENAI_API_KEY python -m pytest -q
python -m compileall -q src tests dags
python -m src.dashboard.smoke_check
```

- 75 Assistant tests passed. Coverage includes the producer's forecast
  exporter, metadata validation, path configuration, missing files and
  credentials, out-of-range and backtest results, and mocked provider errors.
- On base commit `072756f`, 274 repository tests passed and six opt-in
  PostgreSQL tests were skipped without a database URL. Syntax checks passed.
  The artifact verifier reproduced all 6,240 future predictions and passed
  its Dashboard and Assistant reader checks on the canonical replay.
- A standalone Streamlit `AppTest` displayed the real cross-month comparison
  and the real model prediction through `query_demand`, with no API key.
- The live Responses path was tested with mocked SDK calls. This environment
  had no `OPENAI_API_KEY` for an authenticated request.

## Royce’s 75-second video segment

| Segment time | On screen | Narration |
|---|---|---|
| 0:00–0:12 | Driver Assistant and the two input artifacts | “The driver assistant answers questions from two sources. Validated TLC records provide observed pickups, and a saved XGBoost run provides forecasts. Both lookups work offline.” |
| 0:12–0:28 | March 14 ranking | “For six to seven p.m. on March fourteenth, the three busiest pickup zones were 161, 237, and 236, with 569, 489, and 448 recorded pickups. Those numbers come from the processed TLC file.” |
| 0:28–0:43 | Two-hour comparison | “We can also compare zones across midnight. From eleven p.m. February twenty-eighth to one a.m. March first, zone 161 recorded 470 pickups and zone 236 recorded 165. Both totals cover two observed hours.” |
| 0:43–1:05 | February 1 prediction and run ID | “For midnight on February first, the exported model predicted about 109.3 pickups in zone 161. The answer includes the run ID and issue time. Midnight was the historical cutoff, and the latest observed input hour began at eleven p.m.” |
| 1:05–1:15 | March 14 `not_found` response | “That run has no March forecast. Even when historical pickups exist, the forecast tool reports no match. The optional language model selects the tool, and our code renders the numbers.” |
