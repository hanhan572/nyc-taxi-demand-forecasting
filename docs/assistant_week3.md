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
- Forecasts read the [existing exporter contract](forecasting_implementation.md)
  on `main` at `f3ff136`. Lookup requires a unique `future_from_data_cutoff`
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
  and historical observations are ineligible as forecasts. The local evidence
  uses a January run of the shared exporter, which Haoyan can replace with a
  compatible Steven export by passing its `future_forecasts.parquet` path.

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
