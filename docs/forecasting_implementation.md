# Hourly taxi demand forecasting — Steven Xu

## Final-week verified contract — December 1, 2026

Latest main was fetched and inspected at `9ad52e61b9864cc873abfdc8d9826691e853b76a`
before editing. Its real-data training was reproduced unchanged into
`artifacts/forecasting/week3_reproduction/main_9ad52e6/`. The final-week branch is
`codex/week3-forecasting-contracts`; all earlier commits and merged PRs remain intact.
The initial verified contract was immediately shared with Haoran (`@whraw76`),
Royce (`@RoyceZhang`), and Haoyan (`@Yan0309`) in
[handoff issue #11](https://github.com/hanhan572/nyc-taxi-demand-forecasting/issues/11).

### Exact identities, paths, and provenance

| Item | Verified value |
|---|---|
| Contract version | `taxi-forecast-artifacts-v1` |
| Model version | `xgboost-hourly-v1`; baselines `persistence-v1` |
| Main reproduction run ID | `c89b56cc2a13af3b` |
| Final run ID | `dc7f1d96710596fd` |
| Final execution ID | `90163ee5ed27437eba75ed2e543f98fc` |
| Producer code commit | `ae5acd537210f5734f40b300a5f469259cd9114b` |
| Executed at UTC | `2026-12-01T05:54:07.392499+00:00` |
| Input SHA256 | `61e196c260c4be6a05d544e826ecca0b503ca48aaaa36adc65cb407fc7950011` |
| Model SHA256 | `9376620f0ea9f89e841b5125de8f2f6372037ccf927ae970a1c2868d503df81c` |
| Final manifest SHA256 | `eb6fb8688f383dacceffc7f1f01b44f2ac9b1001a07a1eea965734f2326afcee` |

Primary directory: **`artifacts/forecasting/final_january_2025_r2/`**. It contains the
nine artifacts listed in the original output table below, plus `manifest.json`.
The logical prediction field order is unchanged. `manifest.json` declares file
hashes/sizes, Parquet row counts, periods, scope and the ordered physical schema.
Both Parquet prediction exports now use the following explicit Arrow types:

| Fields | Physical type | Nullable |
|---|---|---|
| `location_id`, `horizon_hours` | `int64` | No |
| `forecast_hour`, `forecast_issue_time`, `available_through` | `timestamp[us]`, no timezone | No |
| `predicted_demand` | `double` | No |
| `model_name`, `model_version`, `run_id`, `prediction_kind` | `string` / UTF-8 | No |
| `actual_demand` | `double` | Yes |
| `actual_was_missing` | `bool` | Yes |

Actuals and zero-fill flags are null for future rows. CSV represents nulls with
empty fields and booleans with `True`/`False`; `load_predictions()` restores the
types. Dates remain whole **NYC local wall-time timestamps**, never silently UTC.
The validator rejects null, off-hour, timezone-aware, ambiguous, and nonexistent
DST timestamps. Predictions remain finite, nonnegative, and fractional.

Run IDs hash data, configuration, environment and all forecasting Python source
files, so contract/audit changes produce new IDs even with an identical model.
The CSV loader explicitly preserves textual IDs and leading zeros, including
digits-only run IDs. Two regression cases cover this reviewed edge case.
Each real execution receives its own UUID and timestamp. The manifest hash above
identifies this execution; it changes on replay. Source hashes record exact code.
Hashes detect accidental corruption/mixed runs, not hostile signed attestation.

Publication stages complete files and renames the directory. Failed exports do
not expose a partial run. **Nonempty output directories are never overwritten**;
choose new directories for replays. All outputs remain ignored local artifacts.
A Git pull does not download models or predictions: reproduce the run or transfer
the complete verified directory separately.

### Reproduced results and limitations

All eight validation/test scores and the fitted model SHA256 are identical to
the unchanged main reproduction. No hyperparameter, split, baseline, or feature
definition tuning was performed. The test uses the same 37,440 keys for each model:

| Model | Test MAE | Test RMSE |
|---|---:|---:|
| Previous hour | 5.583974 | 18.368629 |
| Previous day | 6.204567 | 24.900114 |
| Previous week | 4.736512 | 15.546248 |
| XGBoost | 3.892264 | 12.036415 |

Training is Jan 8–21, validation Jan 22–25, test Jan 26–31, 2025; Jan 1–7 supplies
warmup. The 260-zone universe is fixed before validation. These are rolling
one-hour-ahead **observed-lag backtests**, not a six-day forecast from one origin.

The 6,240 future rows cover February 1, 2025, issued at February 1 00:00 NYC local
time with `available_through=2025-01-31 23:00` (the last completed hour's label).
Horizon 1 targets `[00:00,01:00)`; subsequent steps reuse predictions recursively.
The execution date above is December 2026, while the simulated forecast origin
is February 2025. **These are not live December 2026 forecasts.** There are no
future actuals or recursive accuracy claims.

`metrics_by_observation.csv` measures the zero-fill assumption's effect. For
XGBoost, 19,364 observed test rows have MAE **7.004590**, RMSE **16.704314**;
18,076 assumed-zero rows have MAE **0.558169**, RMSE **1.075649**. The overall
score includes both groups. These are measurements of the same frozen model,
not a replacement holdout or an improved model.

Remaining limits: one short winter holdout; assumed source completeness and
immediate prior-hour availability; retrospective trip-finalization effects; no
measured long-horizon accuracy, uncertainty intervals, live feed or cold-start
zone forecasts; DST rejection under the naive schema. NOAA data now exists in
the team's pipeline but was not added as a model feature in this reproducibility
task. No unmeasured weather effect is claimed.

### Consumer handoff

```bash
export TAXI_ASSISTANT_FORECAST_PATH="$PWD/artifacts/forecasting/final_january_2025_r2/future_forecasts.parquet"
export DASHBOARD_FORECAST_DIR="$PWD/artifacts/forecasting/final_january_2025_r2"
```

The assistant defaults to `artifacts/forecasting/future_forecasts.parquet`, which
differs from this run path; set the explicit file above. The dashboard accepts
the explicit directory and also discovers direct run children of its default
artifact parent. Both current main loaders read the real final files and preserve
their values/run identity. A real-data Streamlit AppTest rendered six tabs and
four metrics without exceptions/errors. Assistant first/last-row lookups passed;
out-of-coverage requests returned `not_found`, and backtest rows were excluded.
No live LLM request was made. Read compatibility is verified; existing consumers
are not claimed to expose a separate as-of request API or a real-time service.

Verification reports and database mapping files are in
**`artifacts/forecasting/final_january_2025_r2_verification/`**:

| File | Contents |
|---|---|
| `verification.json` | Exact run/manifest/input/model identities, recomputation checks and consumer results |
| `metrics_recomputed.csv` | All eight scores regenerated from source and saved model |
| `metrics_by_observation.csv` | Error split into observed and assumed-zero target rows |
| `model_comparison.html` | Offline MAE/RMSE chart, visually verified |
| `database_model_metrics.csv` | Four rows; exact SQL columns `model_run_id, model_name, train_start, train_end, evaluation_start, evaluation_end, n_evaluated, mae, rmse, created_at` |
| `database_model_forecasts.csv` | 6,240 rows; `model_run_id, location_id, forecast_hour, predicted_pickup_count, generated_at` |
| `database_provenance.json` | Required identity, historical scope, issue time, horizon and source/model hash sidecar |

Haoran's schema uses **TEXT**, not UUID, for `model_run_id`. One bundle contains
four models; the summary keys are `dc7f1d96710596fd:<model_name>:test`. Future rows
reference only `dc7f1d96710596fd:xgboost:test`. Import metrics before forecasts,
with the zone lookup already loaded. Mapping checks preserve model isolation,
foreign-key identity, uniqueness, half-open windows, fractional predictions and
UTC execution timestamps. Baseline `train_*` columns describe the common
experiment window, not fitted baseline weights.

SQL tables do not retain kind, issue time, horizon or hashes. **Retain the sidecar
and original manifest; `generated_at` is execution time, not forecast issue time.**
No SQL or teammate module was modified. Docker's daemon was stopped, so a live
PostgreSQL import was not executed; the six existing opt-in PostgreSQL tests remain
skipped. CSV mapping verification must not be described as database runtime proof.

### Step-by-step reproduction and verification

Use the existing Python 3.11.16 environment and unchanged pinned forecasting
dependencies. If input is missing, run the unchanged ingestion/transformation
commands below. These commands create new replay paths and preserve the final run:

```bash
git status
git branch --show-current
.venv/bin/python -m src.forecasting.train \
  --input data/processed/hourly_demand_2025-01.parquet \
  --missing-policy zero --validation-start 2025-01-22 --test-start 2025-01-26 \
  --horizon-hours 24 --output-dir artifacts/forecasting/replay_january_2025
.venv/bin/python -m src.forecasting.verify \
  --run-dir artifacts/forecasting/replay_january_2025 \
  --input data/processed/hourly_demand_2025-01.parquet \
  --report-dir artifacts/forecasting/replay_january_2025_verification \
  --reference-dir artifacts/forecasting/final_january_2025_r2 --check-consumers
.venv/bin/python -m pytest tests/test_forecasting*.py -q
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q src tests dags
open artifacts/forecasting/final_january_2025_r2/actual_vs_predicted.html
open artifacts/forecasting/final_january_2025_r2_verification/model_comparison.html
```

Choose different new replay paths if those already exist. Verification requires
the exact producer source hashes; check out its source revision for an older run.
Expected at this module's December 1, 2026 verification: unchanged numerical
scores, `status=passed`, **79 forecasting tests passed**, and **260 total tests
passed, 6 skipped**. The later final `main` CI run, after the dashboard and
assistant merges, reported 300 passed and 6 skipped. See the root README.
Run/model identities reproduce on the recorded environment; execution
IDs, timestamps, and manifest hashes vary.

The complete verifier is `src/forecasting/verify.py`; contract/publication code
is `src/forecasting/artifacts.py`. The audit verifies every saved-model test
prediction, all baseline/validation scores, every recursive forecast, CSV/Parquet
equivalence, actual/zero-fill flags, error-by-zone summaries, source/input hashes,
pre-issue availability, and downstream readers. Tests also alter plausible metrics,
predictions, periods, input, keys, metadata and manifest scope to ensure that file
hashes alone do not mask semantic corruption.

Complete direct-loading example (no retraining, PostgreSQL or LLM required):

```python
from pathlib import Path
from src.forecasting.artifacts import load_artifact_run, lookup_available_forecast

bundle = load_artifact_run(Path("artifacts/forecasting/final_january_2025_r2"))
assert bundle["metadata"]["run_id"] == "dc7f1d96710596fd"
row = lookup_available_forecast(
    bundle["future"], 161, "2025-02-01 00:00", as_of="2025-02-01 00:00"
)
assert row["prediction_kind"] == "future_from_data_cutoff"
assert lookup_available_forecast(
    bundle["future"], 161, "2026-12-01 00:00", as_of="2026-12-01 00:00"
) is None
print(row["run_id"], row["predicted_demand"])
```

Expected: `dc7f1d96710596fd 109.3299789428711`. Before each future commit, inspect
`git status`/`git diff`, run applicable tests, stage explicit owned paths, review
`git diff --cached`, commit meaningful work, and push the final-week branch.
No force-push, amend, rebase, squash, main-branch commit, or automatic merge is used.

## Week 2 implementation and historical evidence

The methods, numbers and historical run paths below retain the original Week 2
record. Use the final-week commands above for the current handoff; completed run
directories must now be preserved rather than overwritten.

## Objective and implementation scope

Predict the number of valid recorded yellow-taxi pickups in one zone during
`[forecast_hour, forecast_hour + 1 hour)`. This is pickup activity, not a measure
of unmet passenger demand or driver earnings. The standalone module requires
local Parquet data; it does not require PostgreSQL, OpenAI, the assistant, or the
dashboard. No ingestion, transformation, database, assistant, dashboard, DAG,
root dependency, Docker, README, or shared CI files were changed.

The existing `src/forecasting/` directory contained only `.gitkeep` when inspected.
There was no Week 1 baseline, feature, or evaluation implementation to replace.
Existing history is retained on `feature/xgboost-forecasting`, based on main
commit `8fdd24b`. All timestamps and commits use the actual execution time.

Complete implementation and deterministic tests:

| File | Responsibility |
|---|---|
| `src/forecasting/features.py` | Input contract, explicit hourly grid, historical features, chronological split |
| `src/forecasting/baseline.py` | Untuned previous-hour, previous-day, previous-week baselines |
| `src/forecasting/model.py` | Small CPU XGBoost, nonnegative predictions, recursive future inference |
| `src/forecasting/evaluate.py` | MAE/RMSE, validated exports, error by zone, offline comparison plot |
| `src/forecasting/train.py` | Runnable training, evaluation, forecast, and artifact CLI |
| `src/forecasting/requirements.txt` | Tested direct dependency versions, without changing root requirements |
| `tests/test_forecasting_features.py` | Schema, sorting, missingness, lags, split boundaries, feature leakage |
| `tests/test_forecasting_pipeline.py` | Real CPU training, model reload, metrics, recursion, export contract, pipeline leakage |

## Data source and missing observations

Source: [NYC TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page),
January 2025 Yellow Taxi Parquet and Taxi Zone Lookup. Reproduced locally with
the existing ingestion and transformation commands below. The source contains
3,475,226 trips; the unchanged cleaning pipeline retains 3,475,080 pickups and
outputs 96,989 observed zone-hour combinations across 261 zones.

Default input: `data/processed/hourly_demand_2025-01.parquet`.
`--input` also accepts a combined multi-month file with the same contract:

| Column | Required Polars type |
|---|---|
| `location_id` | `Int64`, positive |
| `hour` | Timezone-naive `Datetime`, whole NYC local hour |
| `pickup_count` | `UInt32`, zero allowed |

Empty input, missing columns, wrong types, nulls, duplicate keys, off-hour
timestamps, and unreadable files fail explicitly. Extra input columns are ignored.

The transformation stores only observed zone-hour combinations. A dense grid
spans the global minimum through maximum input hour, inclusive, for zones
observed **before validation begins**. The January model covers 260 zones.
Zone 187 first occurs in the holdout and is excluded rather than using test
information to define the model universe. This excludes two observed rows and
two pickups; excluded IDs are saved in metadata.

The default missing policy is `error`. `--missing-policy zero` explicitly asserts
that the full source window was ingested and an absent combination means no
valid recorded pickups. This January run uses that assumption for the downloaded
monthly source: all 744 global clock-hours are represented. It fills 96,453
missing combinations in the 193,440-row model grid. This checks structural
coverage, not vendor completeness: unavailable/corrupt source data must never
be interpreted as zero. Entire missing clock-hours fail even in zero mode,
which also prevents silently bridging skipped months. No target forward filling
or interpolation is performed.

Every exported backtest row includes `actual_was_missing`, so assumed zeros
remain distinguishable from explicitly recorded counts. In the test partition,
18,076 of the 37,440 zone-hours are zero-filled. Metrics below include those
zeros; this choice can reduce average error in sparse zones.

## Forecast timing and information availability

For a one-step forecast at issue time `t`:

- `forecast_hour = t`; predict pickups in `[t, t+1h)`.
- `available_through = t-1h`, the **start label** of the latest completed hour.
- `horizon_hours = 1`, meaning the target interval ends one hour after issuance.
- Calendar features describe the target hour; demand features use only earlier
  completed hours.

The backtest is a **rolling one-hour-ahead backtest with observed lags**. After
each hour completes, its actual count may be used in the next prediction. The
model remains frozen; validation/test labels are never used to refit trees.
Validation labels choose the number of trees through early stopping only.
The full six-day holdout is not a single forecast issued on January 26.

The separate recursive forecast is issued once, immediately after the input
history ends. For the January run it is issued at `2025-02-01 00:00`, using
observations through the hour labeled `2025-01-31 23:00`. It predicts all 24
hours of February 1. For step `h`, `forecast_hour = issue_time + (h-1) hours`;
unknown future lag and rolling inputs are filled with the model's own earlier
predictions, never future actuals. It has no future actuals or evaluation
metrics. These are **future relative to the historical data cutoff**, not live
November 2026 driver guidance. Supported recursive horizons are 1–168 hours.

Both settings assume the preceding hour's final cleaned aggregate is immediately
available. The source is retrospective and published monthly; this project has
no live hourly feed. In particular, cleaning checks drop-off timestamps, and
trips picked up near an hour boundary may finish after the forecast is issued.
Neither ingestion latency nor trip-finalization delay is modeled. Production
use needs an as-of aggregate contract and a realistic availability delay.

## Features and leakage prevention

Each zone is sorted chronologically on a consistent hourly grid. Features:

| Feature | Definition at target hour `t` |
|---|---|
| `location_id` | Numeric zone ID; trees partition IDs, without asserting a geographic distance |
| `hour_of_day` | Target hour, 0–23 |
| `day_of_week` | Monday = 0 through Sunday = 6 |
| `is_weekend` | Saturday/Sunday indicator |
| `lag_1`, `lag_24`, `lag_168` | Same-zone demand 1, 24, 168 clock-hours earlier |
| `rolling_mean_3`, `rolling_mean_24`, `rolling_mean_168` | Mean of the preceding 3, 24, 168 hours, **shifted by one hour before rolling** |

The first 168 hours are historical warmup and never scored or fitted. Historical
features are computed before splitting so the first validation/test hour retains
its legitimate earlier history. No target-hour demand, future counts, random
split, normalization fitted on holdout data, or holdout-selected zone feature is
used. XGBoost supports missing feature values natively; infinity is rejected,
targets must be known, and normal dense-grid rows after warmup have complete
features. No global mean is used to impute features.

Timestamps retain the shared upstream NYC local wall-time convention. Since the
naive schema cannot represent the repeated fall DST hour faithfully, windows
crossing a nonexistent/ambiguous NYC DST hour are rejected. January–February
multi-month windows work; windows crossing a DST transition require an upstream
timezone/schema decision. A 10-million-row grid guard prevents accidental very
large materializations.

## Chronological design and model configuration

Explicit January reproduction boundaries, with all ends exclusive:

| Purpose | Start | End | Rows |
|---|---|---|---:|
| History warmup | 2025-01-01 00:00 | 2025-01-08 00:00 | 43,680 |
| Training | 2025-01-08 00:00 | 2025-01-22 00:00 | 87,360 |
| Validation | 2025-01-22 00:00 | 2025-01-26 00:00 | 24,960 |
| Test | 2025-01-26 00:00 | 2025-02-01 00:00 | 37,440 |

CLI boundaries are adjustable. When omitted they divide the **post-warmup clock
hours** into approximately 60% training, 20% validation, and 20% test, with common
boundaries across zones. At least 173 consecutive input hours are required.
The January numbers in this document use the explicit dates above, not those
fractional defaults.

Three untuned baseline predictions are the actual same-zone values at `t-1h`,
`t-24h`, and `t-168h`. All baselines and XGBoost score exactly the same zone-hour
keys. Metrics are equally weighted per zone-hour, in pickups:
`MAE = mean(abs(predicted - actual))` and
`RMSE = sqrt(mean((predicted - actual)**2))`.

The initial model is `XGBRegressor`, with no hyperparameter search:

```python
{
    "objective": "reg:squarederror",
    "n_estimators": 200,
    "max_depth": 4,
    "learning_rate": 0.08,
    "min_child_weight": 10,
    "subsample": 0.9,
    "colsample_bytree": 0.9,
    "reg_lambda": 1.0,
    "tree_method": "hist",
    "device": "cpu",
    "n_jobs": 2,
    "random_state": 42,
    "eval_metric": "rmse",
    "early_stopping_rounds": 20,
}
```

Only training rows fit the trees; only validation RMSE controls stopping.
The run's best iteration is 199 (zero-based), so the small 200-tree cap was
reached. Prediction uses the selected iteration. Negative estimates are clipped
to zero without rounding. The saved JSON model preserves the selected iteration
and can be reloaded without fitting. See the
[official XGBoost API](https://xgboost.readthedocs.io/en/stable/python/python_api.html)
for the estimator, early-stopping, and save/load interfaces.

## Actual executed results

The pipeline was executed on the real January data during the November 23–29,
2026 project week. Results were calculated from predictions, not mocked.
Executed run ID: `c89b56cc2a13af3b`. The exact executed Python source hashes and
library versions are stored in the local metadata.
Processed-input SHA256:
`61e196c260c4be6a05d544e826ecca0b503ca48aaaa36adc65cb407fc7950011`.
Model SHA256:
`9376620f0ea9f89e841b5125de8f2f6372037ccf927ae970a1c2868d503df81c`.

| Model | Validation MAE | Validation RMSE | Test MAE | Test RMSE |
|---|---:|---:|---:|---:|
| Previous hour | 6.249920 | 20.339922 | 5.583974 | 18.368629 |
| Previous day | 5.638261 | 21.708339 | 6.204567 | 24.900114 |
| Previous week | 4.154407 | 13.564353 | 4.736512 | 15.546248 |
| XGBoost | 3.671328 | 11.408004 | 3.892264 | 12.036415 |

XGBoost has the lowest measured MAE and RMSE in both partitions for this run.
This is one short winter holdout with assumed zero-filled hours, not evidence
of superiority across seasons or at long recursive horizons. No recursive
multi-hour performance claim is made. Hyperparameters were not changed after
viewing the test scores.

The actual-versus-predicted HTML plot shows total demand across the 260 modeled
zones and zone 161, selected as the highest-volume zone using **training** data
only. It includes actuals and all four models and embeds Plotly JavaScript for
offline viewing. The table metrics remain per zone-hour; the aggregate plot is
not the metric's aggregation unit.

## Output contract and artifacts

Default artifact parent: `artifacts/forecasting/`. The documented January run
uses `artifacts/forecasting/january_2025/`. All artifacts and raw/processed data
are ignored by the existing `.gitignore`.

| File | Contents |
|---|---|
| `xgboost.json` | Actual trained model; local only |
| `metadata.json` | Input, model, and executed-source SHA256; configuration; library versions; periods; zone universe; zero-fill counts; results; run ID |
| `model_comparison.csv` | Eight genuine result rows: four models × validation/test |
| `backtest_predictions.parquet`, `.csv` | 149,760 rows = 37,440 identical holdout keys × four models |
| `future_forecasts.parquet`, `.csv` | 6,240 rows = 260 zones × 24 recursive hours after input cutoff |
| `error_by_zone.csv` | Per-model, per-zone test MAE/RMSE and sample count |
| `actual_vs_predicted.html` | Offline interactive comparison plot |

Both prediction exports use the same ordered schema:

| Column | Meaning |
|---|---|
| `location_id` | Positive integer pickup zone |
| `forecast_hour` | Target interval's start, naive NYC local datetime |
| `predicted_demand` | Finite nonnegative floating-point pickup prediction |
| `model_name` | `previous_hour`, `previous_day`, `previous_week`, or `xgboost` |
| `model_version` | `persistence-v1` or `xgboost-hourly-v1` |
| `run_id` | Deterministic hash of data, source, environment, and configuration |
| `prediction_kind` | `rolling_one_step_backtest` or `future_from_data_cutoff` |
| `forecast_issue_time` | Time prediction is issued; fixed across recursive steps |
| `horizon_hours` | Target interval end minus issue time, in hours |
| `available_through` | Start label of the most recent observed completed hour |
| `actual_demand` | Known count for backtests; null for future forecasts |
| `actual_was_missing` | Boolean zero-fill flag for backtests; null for future forecasts |

The evaluation period is saved in metadata. Output validation checks column
order, keys, nonnegative finite predictions, integer IDs/horizons, timestamps,
issue-time/horizon consistency, and separation of backtests and future actuals.
CSV timestamps have no UTC offset; consumers must retain the declared NYC
local-time interpretation. The original Week 2 forecasting contribution did not
verify assistant integration. Current real-artifact consumer verification is
documented in the final-week handoff above; teammate modules remain unchanged.

## Reproduce step by step

Run commands from the repository root. The tested Python version is 3.11.16;
direct dependencies are pinned in the module. Numeric reproducibility across
different library versions, CPU platforms, or source revisions is not assumed.

1. Inspect before making any further changes:

   ```bash
   git status
   git branch --show-current
   git log --oneline -10
   ```

   The completed work is on `feature/xgboost-forecasting`. If personal changes
   exist, inspect and preserve them before switching branches. Do not rebase,
   reset, amend published commits, force-push, or commit to main.

2. Use the existing `.venv`, or create it if absent, and install dependencies:

   ```bash
   uv venv --python 3.11 .venv
   uv pip install --python .venv/bin/python -r src/forecasting/requirements.txt
   ```

   Only run the creation command when `.venv` does not exist. For all-team tests,
   also install the unchanged shared dependencies:

   ```bash
   uv pip install --python .venv/bin/python -r requirements.txt
   ```

   Expected: imports of Polars, XGBoost, and Plotly succeed; no database/GPU/API
   key is needed. Exact versions used are also saved in `metadata.json`.

3. Reproduce January input using the unchanged team scripts:

   ```bash
   .venv/bin/python -m src.ingestion.download_data --year 2025 --month 1
   .venv/bin/python -m src.transformation.clean_taxi_data --year 2025 --month 1
   ```

   Expected: `data/processed/hourly_demand_2025-01.parquet`, 96,989 rows,
   3,475,080 valid pickups. Downloads are reused when already present.

4. Train, evaluate, and forecast with explicit dates:

   ```bash
   .venv/bin/python -m src.forecasting.train \
     --input data/processed/hourly_demand_2025-01.parquet \
     --missing-policy zero \
     --validation-start 2025-01-22 \
     --test-start 2025-01-26 \
     --horizon-hours 24 \
     --output-dir artifacts/forecasting/january_2025
   ```

   Expected: eight result rows matching the table above on the tested
   environment, followed by a run ID and artifact directory. The final-week
   module rejects nonempty output directories; choose a new `--output-dir` to
   retain earlier runs. View the historical plot in a browser:

   ```bash
   open artifacts/forecasting/january_2025/actual_vs_predicted.html
   ```

5. Verify the outputs independently with this complete Python snippet:

   ```python
   from pathlib import Path
   import numpy as np
   import pandas as pd
   from src.forecasting.evaluate import regression_metrics, validate_prediction_output

   directory = Path("artifacts/forecasting/january_2025")
   backtest = pd.read_parquet(directory / "backtest_predictions.parquet")
   future = pd.read_parquet(directory / "future_forecasts.parquet")
   comparison = pd.read_csv(directory / "model_comparison.csv")
   validate_prediction_output(backtest)
   validate_prediction_output(future)
   for model_name, rows in backtest.groupby("model_name"):
       measured = regression_metrics(rows.actual_demand, rows.predicted_demand)
       saved = comparison.loc[
           (comparison.partition == "test") & (comparison.model_name == model_name)
       ].iloc[0]
       assert np.isclose(measured["mae"], saved.mae)
       assert np.isclose(measured["rmse"], saved.rmse)
   assert len(backtest) == 149760
   assert len(future) == 6240
   assert future.actual_demand.isna().all()
   print("Exported metrics and forecast contracts verified")
   ```

   Run it from the root in `.venv/bin/python` or save the snippet to an ignored
   local artifact file. The completed run was additionally verified by reloading
   `xgboost.json` and matching every stored XGBoost prediction exactly.

6. Run the tests and syntax check:

   ```bash
   .venv/bin/python -m pytest tests/test_forecasting_features.py tests/test_forecasting_pipeline.py -q
   .venv/bin/python -m pytest -q
   .venv/bin/python -m compileall -q src tests
   ```

   Verified: **49 forecasting tests and 71 total repository tests pass**. Fixtures
   are small and deterministic. Tests cover actual CPU XGBoost training,
   save/reload equivalence, historical lags, current/future target perturbation,
   timezone limitations, observed-lag holdouts, recursive predicted lags,
   nonnegative output, metrics with hand-calculated values, malformed input,
   output validation, automatic split boundaries, and a multi-month fixture.
   Perturbing test targets also leaves the trained model hash unchanged, and a
   zone seen only in validation/test is excluded from the trained universe.

7. Before future meaningful commits, inspect changes and test, then stage only
   owned files. Use explicit file paths for the particular change:

   ```bash
   git status
   git diff
   .venv/bin/python -m pytest tests/test_forecasting_features.py tests/test_forecasting_pipeline.py -q
   git diff --check
   # Example only, after a real tested change to this document:
   git add docs/forecasting_implementation.md
   git diff --cached
   git commit -m "docs: clarify forecasting reproduction"
   git push origin feature/xgboost-forecasting
   ```

   Do not make empty/activity-only commits or add datasets/model binaries.
   Existing commits represent tested implementation and measured documentation.
   The PR targets main and must be reviewed rather than automatically merged.

## Optional multi-month input

For a complete January–February source window, use the existing team scripts:

```bash
.venv/bin/python -m src.ingestion.download_multiple_months --year 2025 --months 1 2
.venv/bin/python -m src.transformation.process_multiple_months --year 2025 --months 1 2
.venv/bin/python -m src.forecasting.train \
  --input data/processed/hourly_demand_2025-01_to_2025-02.parquet \
  --missing-policy zero \
  --validation-start 2025-02-15 \
  --test-start 2025-02-22 \
  --output-dir artifacts/forecasting/january_february_2025
```

These are supported reproduction commands, **not a claim that real February
data was downloaded/trained in this delivery**. Multi-month support was tested
with a small deterministic fixture. Whole missing months and DST transitions
are rejected as described above.

## Limitations and next research steps

- Only January 2025 was trained and scored here. Seasonality, holidays, weather,
  special events, and regime changes need more complete months and repeated
  chronological backtests.
- Scores depend on the explicit zero-fill/complete-window assumption and the
  retrospective availability assumption. Source collection outages and vendor
  completeness cannot be inferred from this schema.
- One-step observed-lag scores do not measure long-horizon recursive accuracy.
  Recursive forecasts can accumulate error and need separate origin-based
  backtesting before operational use.
- New zones have no cold-start forecast. Zone 187 is excluded in this run, and
  the model is not automatically refitted on all available data after evaluation.
- There are no uncertainty intervals, live weather features, source monitoring,
  or geographic relationships between zones. Numeric zone IDs are a simple
  initial tree feature.
- Production timestamps require an agreed timezone-aware schema and service
  contract; DST windows are deliberately rejected by this module.
