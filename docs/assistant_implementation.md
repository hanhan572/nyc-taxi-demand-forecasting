# NYC Taxi Driver Assistant — Week 2

Royce Zhang · Duke IDS706 · November 23–29, 2026

For the canonical final demonstration, use the [Week 3 forecast replay](assistant_week3.md#reproduce-the-real-data-demo).
The results below document the earlier Week 2 run.

## Architecture

```mermaid
flowchart LR
    Q["Driver question"] --> A["Responses API tool selection"]
    CLI["Offline CLI"] --> D["Validated tool dispatcher"]
    A --> D
    D --> H["Historical TLC Parquet"]
    D --> F["Model forecast Parquet"]
    H --> R["Structured results"]
    F --> R
    R --> A
    R --> V["Deterministic answer renderer"]
    A -->|"Optional explanation code"| V
```

| File | Responsibility |
|---|---|
| `src/assistant/backend.py` | `DemandBackend` protocol and read-only Polars adapter |
| `src/assistant/queries.py` | Input validation, aggregation semantics, and stable result dictionaries |
| `src/assistant/tool_execution.py` | Strict function schemas, JSON parsing, and the four-function allowlist |
| `src/assistant/agent.py` | Offline CLI, bounded Responses API loop, and answer rendering |
| `src/assistant/tools.py` | Week 1 synthetic examples kept for existing callers and original tests |

The Python API for real lookups is `src.assistant.queries`. The CLI and model
both use that API through the dispatcher. Python callers may supply a
`DemandBackend` implementation through the keyword-only `backend` argument.
A future PostgreSQL adapter can implement the same methods with read-only,
parameterized queries. This version runs with local Parquet files.

## Data access

- **Historical observations** use `location_id`, `hour`, and `pickup_count`. The
  adapter projects these fields and filters by hour and zone in Polars before
  aggregating. A missing zone-hour represents an absent observation. An explicit
  zero represents an observed count of zero.
- **ML-generated predictions** use the team's `future_forecasts.parquet` export.
  The adapter reads the zone, target hour, `predicted_demand`, model name and
  version, run ID, forecast issue time, and prediction kind. Only
  `future_from_data_cutoff` rows qualify. Each requested zone-hour must match
  a single row with a finite nonnegative prediction. The API returns the value
  as `predicted_pickups`. [Forecast export contract](forecasting_implementation.md)
- **Assistant explanations** are optional. The LLM selects a clarification or
  explanation code from a fixed set. The application supplies its wording and
  renders every count from the corresponding structured query result.

Dataset time columns are timezone-naive NYC local hours. Inputs are converted
from their stated offset to New York time before lookup. The query API rejects
ambiguous endpoints during the repeated fall daylight-saving hour. A window
spanning that transition can include the combined local-hour bucket if it exists
in the source. Model issue times are returned as NYC local clock labels.

### Environment

| Variable | Default or purpose |
|---|---|
| `TAXI_ASSISTANT_HISTORICAL_PATH` | `data/processed/hourly_demand_2025-01.parquet`. Set it to the combined ETL Parquet for multi-month queries. |
| `TAXI_ASSISTANT_FORECAST_PATH` | `artifacts/forecasting/future_forecasts.parquet`. Set it to a specific training run's export as needed. |
| `OPENAI_API_KEY` | Set in the process environment for live natural-language requests. |
| `OPENAI_MODEL` | Optional Responses API model override. The existing default is `gpt-4.1-mini`. |

Run from the repository root for the default relative paths.

## Function schemas and result contract

All tool arguments listed below are required in the JSON schemas. Additional
properties are rejected. TLC IDs are integers from 1 through 265, including
the special TLC codes. Hours use ISO-8601 with `Z` or an explicit offset and must
align to a whole NYC local hour. Time windows use `[start_hour, end_hour)`
with the end strictly after the start.

| Tool | Arguments | Successful result |
|---|---|---|
| `get_hourly_demand` | `location_id` integer, `hour` string | Zone, normalized hour, and observed `pickup_count` |
| `get_high_demand_zones` | `start_hour` and `end_hour` strings, `limit` integer from 1 to 10 | Up to `limit` zone totals with `location_id`, `pickup_count`, and `observed_hours` |
| `compare_zones` | `location_ids` array of two to five distinct integers, `start_hour` and `end_hour` strings | Per-zone totals with `observed_hours` and a `missing_location_ids` list |
| `get_forecast` | `location_id` integer, `forecast_hour` string | Zone, normalized target hour, `predicted_pickups`, and model provenance |

Rankings sort by descending pickup count and ascending location ID for ties.
Window totals sum the rows present and include the count of contributing
hour buckets. A comparison can succeed for some zones and report the others
as missing.

| Status | Meaning |
|---|---|
| `ok` | At least one matching observation or a matching prediction. |
| `not_found` | A readable source has no match. Ranged results contain an empty zone list if no zone matches. |
| `unavailable` | The configured historical or forecast file is missing. |
| `error` | Invalid arguments at the dispatcher or an unreadable or invalid data artifact. Direct Python calls raise `ValueError` for invalid arguments. |

Query results identify `source` as `historical` or `model_forecast` and carry
`timezone` and the selectors used. Single-lookup failures omit the count.
Dispatch validation errors contain `status` and a short `message`.

## Reproduce the offline demo

1. Create a Python 3.11 or 3.12 virtual environment and install the assistant's
   offline dependencies.

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install polars pytest
   ```

2. If January data is missing, run the team's ingestion and transformation.

   ```bash
   python -m src.ingestion.download_data --year 2025 --month 1
   python -m src.transformation.clean_taxi_data --year 2025 --month 1
   ```

   The verified run produced `data/processed/hourly_demand_2025-01.parquet`
   with 96,989 zone-hour rows and 3,475,080 valid pickups.

3. Run all four demo queries or call one tool directly.

   ```bash
   python -m src.assistant.agent --demo
   python -m src.assistant.agent --query get_hourly_demand \
     '{"location_id":161,"hour":"2025-01-15T18:00:00-05:00"}'
   ```

   | Example driver question | Observed CLI result |
   |---|---|
   | Which zones had the most pickups from 6 to 7 p.m. on January 15, 2025 in NYC? | 161 had 864, 237 had 559, and 162 had 558. |
   | Compare zones 161 and 236 over that hour. | 864 and 450 observed pickups respectively. |
   | What was the historical pickup count in zone 161 at 6 p.m.? | 864 observed pickups. |
   | Is a model forecast available for zone 161 on February 1, 2025 at midnight? | With the default forecast file absent, `source=model_forecast` and `status=unavailable`. |

4. For a multi-month file, run the team's multi-month pipeline and point the
   same CLI at its combined output.

   ```bash
   python -m src.ingestion.download_multiple_months --year 2025 --months 1 2
   python -m src.transformation.process_multiple_months --year 2025 --months 1 2
   TAXI_ASSISTANT_HISTORICAL_PATH=data/processed/hourly_demand_2025-01_to_2025-02.parquet \
     python -m src.assistant.agent --query compare_zones \
     '{"location_ids":[161,236],"start_hour":"2025-01-31T23:00:00-05:00","end_hour":"2025-02-01T01:00:00-05:00"}'
   ```

   The combined file had 199,335 zone-hour rows. Across the example's two
   hour buckets, zone 161 had 272 observed pickups and zone 236 had 152.

5. To verify a positive forecast lookup, use the team's existing trained export
   or run its training command. The January example forecasts the first 24
   hours after the January 2025 data cutoff.

   ```bash
   python -m pip install -r requirements.txt
   python -m src.forecasting.train \
     --input data/processed/hourly_demand_2025-01.parquet \
     --missing-policy zero --validation-start 2025-01-22 --test-start 2025-01-26 \
     --horizon-hours 24 --output-dir artifacts/forecasting/january_2025_assistant_demo
   TAXI_ASSISTANT_FORECAST_PATH=artifacts/forecasting/january_2025_assistant_demo/future_forecasts.parquet \
     python -m src.assistant.agent --query get_forecast \
     '{"location_id":161,"forecast_hour":"2025-02-01T00:00:00-05:00"}'
   ```

   The local training run `cff72a5f4925b5ce` returned
   `104.2055435180664` predicted pickups from XGBoost for this key. Training
   versions and run settings can change the value. A separate lookup pointing
   at `backtest_predictions.parquet` returned `not_found` for a backtest hour.

## Live OpenAI path

With `openai` installed and `OPENAI_API_KEY` supplied through your environment,
run the same question through the Responses API.

```bash
python -m pip install openai
python -m src.assistant.agent \
  'Which three TLC pickup zones were busiest on January 15, 2025 from 6 to 7 p.m. New York time?'
```

Live verification is pending because this run had no OpenAI API key.
Mocked Responses verified tool output correlation by `call_id`, validation
errors, the call budget, and safe answer rendering. [OpenAI function calling guide](https://developers.openai.com/api/docs/guides/function-calling)

## Security and limitations

- The dispatcher accepts only the four exact tool names and their declared
  fields. JSON payloads are bounded and duplicate keys are rejected. Query
  validation runs locally even when the provider enforces strict schemas.
- Local paths are operator configuration. Model arguments carry only query
  selectors. The tool surface exposes fixed Polars operations and zero file,
  shell, SQL, or Python execution parameters.
- The Responses loop disables parallel tool calls and response storage, and
  runs at most three queries per question. The renderer uses validated
  result dictionaries, so free-form model text never supplies a count or a
  forecast. Upstream request errors are redacted.
- Coverage depends on the selected artifacts. The TLC files describe recorded
  pickups. Pickup totals alone cannot estimate ride availability or earnings.
- Forecasting is an artifact lookup. The CLI can read the selected training
  run's target hours, and reports unavailability or no match outside coverage.
  The February 2025 example is a historical-cutoff modeling exercise. Modern
  forecasts require a separately produced current artifact.
- The assistant configures a single local Parquet per source and has no zone
  name catalog. Use TLC location IDs for reproducible queries.

## Verification

```bash
python -m pip install -r requirements.txt
python -m compileall -q src tests
python -m pytest -q tests/test_assistant*.py
python -m pytest -q
git diff --check origin/main...HEAD
git diff --name-only origin/main...HEAD
git log --oneline origin/main..HEAD
```

| Check | Actual result |
|---|---|
| Assistant tests, including all five original Week 1 tests | 61 passed |
| Full repository tests | 127 passed |
| Offline CLI demo | Three historical queries succeeded and the absent forecast was reported as unavailable |
| Real multi-month query | January–February comparison returned 272 and 152 observed pickups across two hours |
| Local XGBoost artifact query | Valid prediction returned, with model version and run ID |
| OpenAI SDK | Responses method signature inspected locally with SDK 3.60.0, plus mocked calls |
| Live Responses API | Pending |

The full suite and XGBoost training ran on macOS ARM64 with Python 3.12.14.
XGBoost used the OpenMP runtime bundled in the installed scikit-learn wheel.
On this environment the following shell setup was used for training and the
full test suite.

```bash
export DYLD_LIBRARY_PATH="$(python -c 'from pathlib import Path; import sysconfig; print(Path(sysconfig.get_paths()["platlib"]) / "sklearn" / ".dylibs")')"
```
