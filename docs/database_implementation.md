# Week 2: PostgreSQL storage and SQL analysis — Haoran Wang

## Scope and existing work

This contribution loads the team's real hourly taxi-demand Parquet into PostgreSQL
and answers six descriptive SQL questions. It builds on the Week 1 database
foundation (`d91fd40`), preserving its four tables, ERD, synthetic fixtures, and SQL
constraint tests. Week 2 began from team `main` at `1edaefc`; the existing database
branch was merged normally into `feature/postgres-data-loading`, retaining history.

The ingestion, transformation, forecasting, assistant, dashboard, Airflow DAGs,
root README, shared requirements, Dockerfile, and CI configuration are unchanged.
The loader accepts January or an arbitrary combined Parquet path. Model tables
remain available for later integration; this loader does not invent or load model
forecasts or evaluation metrics.

## Architecture and schema

```mermaid
flowchart LR
    A[Existing TLC download and Polars transformation] --> B[Hourly Parquet]
    C[Taxi Zone Lookup CSV] --> D[Validate both inputs]
    B --> D
    D --> E[Temporary PostgreSQL staging tables]
    E --> F[Upsert zones then hourly demand]
    F --> G[Reconcile every supplied key and totals]
    G --> H[Commit one data transaction]
    H --> I[Six read-only SQL analyses]
```

See [schema.sql](../sql/schema.sql) and the preserved [ERD](erd.md).

| Table | Grain and key | Relationship / purpose |
|---|---|---|
| `taxi_zones` | One row per `location_id` (primary key) | Borough, zone name, nullable service zone |
| `hourly_demand` | `(location_id, hour)` primary key | Zone foreign key; nonnegative `BIGINT` pickup count |
| `model_metrics` | One `model_run_id` primary key per evaluated run | Model name, chronological windows, MAE, RMSE, evaluation sample size |
| `model_forecasts` | `(model_run_id, location_id, forecast_hour)` primary key | Foreign keys to runs and zones; future actuals need not exist |

Required fields are `NOT NULL`. Checks reject negative counts, off-hour/non-finite
timestamps, invalid evaluation windows, and negative/non-finite predictions or
metrics. Training ends no later than evaluation begins. Primary-key indexes
support zone-first demand queries and run-first forecasts; additional indexes on
`hourly_demand(hour)` and `model_forecasts(forecast_hour, location_id)` support
time-first access. `CREATE TABLE IF NOT EXISTS` initializes without dropping data;
it is not a schema migration mechanism.

## Data contract and load behavior

The existing transformation outputs `location_id: Int64`, timezone-naive
`hour: Datetime`, and `pickup_count: UInt32`. The loader also accepts other integer
widths when values fit PostgreSQL's positive `INTEGER` IDs and nonnegative
`BIGINT` counts. It never rounds floating-point counts or parses timestamp strings
silently. Additional Parquet columns are ignored.

The CSV maps `LocationID → location_id`, `Borough → borough`, and `Zone → zone`;
`service_zone` is optional. Outer whitespace is stripped from text, and a blank
service zone becomes NULL. Required names must remain nonblank. Unknown lookup
categories such as `Unknown`, `N/A`, and `EWR` are retained, not reclassified.

Both inputs are validated before connecting: empty/malformed files, missing
columns, null required values, wrong types, invalid integer ranges, fractional
hours, duplicate keys, and demand IDs absent from the supplied lookup fail
explicitly. An input batch containing duplicate keys is rejected because the
intended count is ambiguous. Replaying a valid batch against existing database
keys is supported through upsert.

Validated aggregates use PostgreSQL `COPY FROM STDIN` into temporary staging
tables. Identifiers use psycopg's quoting API; data travels as a CSV stream,
never as concatenated SQL. SQL statements are fixed. This is the bulk-loading
equivalent of separating parameters from query text. Quoted names, commas,
newlines, and NULLs are covered by integration tests.

Zones are upserted before demand within one transaction. `ON CONFLICT DO UPDATE`
**replaces** a count instead of adding it; `IS DISTINCT FROM` avoids writing
unchanged rows. Before committing, the loader checks the supplied keys' row count,
pickup sum, and every count value against staging. A write or reconciliation
failure rolls back changes to both tables. Optional schema initialization owns
its own transaction and precedes the separate atomic data transaction.

## Run locally

Use Python 3.11 and Docker Desktop. Run commands from the repository root.
This setup uses local PostgreSQL; no cloud account or AI API key is required.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r src/database/requirements.txt
```

For a new setup, copy the example and edit its password to a local development
password. If `.env.database.local` already exists, reuse it rather than replacing
it. The real file is ignored by Git; the loader does not automatically read it.

```bash
cp src/database/.env.example .env.database.local
chmod 600 .env.database.local
# Edit .env.database.local, replacing the example password, then:
set -a
source .env.database.local
set +a
unset DATABASE_URL

export POSTGRES_PASSWORD="$PGPASSWORD"
docker run -d --name nyc-taxi-postgres \
  -e POSTGRES_PASSWORD -e POSTGRES_DB=taxi \
  -p 127.0.0.1:5433:5432 \
  -v nyc-taxi-pgdata:/var/lib/postgresql/data \
  postgres:16-alpine
unset POSTGRES_PASSWORD
docker exec nyc-taxi-postgres pg_isready -U postgres -d taxi
```

Wait for `accepting connections`. If this project's container already exists,
use `docker start nyc-taxi-postgres`. Another project's running database is not
modified. The named volume persists data; changing an environment variable does
not change an existing database user's password.

Alternatively, set `DATABASE_URL` for another PostgreSQL instance. It takes
precedence over the corresponding PG* settings. Use your provider's TLS settings
for a remote connection. Keep credentials out of source, command arguments, and
verification reports. The CLI suppresses potentially sensitive driver messages
and reports the error class / SQLSTATE instead.

Reproduce inputs with the team's existing scripts:

```bash
python -m src.ingestion.download_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.process_multiple_months --year 2025 --months 1 2 3
```

Load January, expand to three months, and repeat the combined load:

```bash
python -m src.database.load_data \
  --input data/processed/hourly_demand_2025-01.parquet \
  --init-schema --report artifacts/database/january.json

python -m src.database.load_data \
  --input data/processed/hourly_demand_2025-01_to_2025-03.parquet \
  --report artifacts/database/combined.json

python -m src.database.load_data \
  --input data/processed/hourly_demand_2025-01_to_2025-03.parquet \
  --report artifacts/database/replay.json
```

`--zones` can select another lookup CSV. Each successful command prints a JSON
report with input hashes, input ranges, reconciled rows/pickups, table totals,
affected-row counts, PostgreSQL version, and elapsed time. Reconciliation covers
the input keys; whole-table totals can be larger when other months already exist.
No password or connection string is included. A report-file write failure is
reported separately because the database load has already committed.

Run all six SQL analyses:

```bash
docker exec -i nyc-taxi-postgres psql -X -U postgres -d taxi \
  -v ON_ERROR_STOP=1 -P pager=off < sql/queries.sql
```

For a smaller reporting window, add a half-open time filter before grouping, e.g.
`WHERE d.hour >= TIMESTAMP '2025-01-01' AND d.hour < TIMESTAMP '2025-02-01'`.
The six supplied queries summarize all loaded observations.

## Executed verification — November 29, 2026

Environment: local Apple Silicon Mac, Python 3.11.17, PostgreSQL 16.16 in
`postgres:16-alpine`, Polars 2.2.0, psycopg2 2.9.13. Sources are the official
[NYC TLC Yellow Taxi monthly Parquet files and zone lookup](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page).
The unchanged team transformation checks required timestamps/IDs, the selected
pickup month, drop-off not preceding pickup, and membership in the lookup before
aggregating to zone-hour counts.

| Month | Raw trip rows | Retained pickups | Loaded zone-hour rows |
|---|---:|---:|---:|
| January 2025 | 3,475,226 | 3,475,080 | 96,989 |
| February 2025 | 3,577,543 | 3,577,419 | 102,346 |
| March 2025 | 4,145,257 | 4,145,143 | 122,551 |
| Total | 11,198,026 | 11,197,642 | 321,886 |

PostgreSQL contains 265 lookup zones and 261 zones with observed demand. All
321,886 supplied keys and their counts reconciled. January inserted 96,989 rows;
the combined load added 224,897 rows; the combined replay changed **zero demand
rows and zero zone rows**. The final pickup sum remained **11,197,642**.
The two model tables contain no real-data rows from this loader.

Measured validation-plus-load times were 1.040 s for January, 2.914 s for the
combined expansion, and 1.553 s for replay. These are individual local runs with
different workloads/cache state, not a controlled performance benchmark.

The committed [verification snapshot](../src/database/evidence/verification.json)
contains the three load reports, input hashes, and complete outputs of the six
SQL queries. Local execution logs are in ignored `artifacts/database/`.

### Six query findings

| Query in `sql/queries.sql` | Actual January–March result |
|---|---|
| 1. Top pickup zones | Midtown Center (161): 513,556; Upper East Side South (237): 491,954 |
| 2. Hour of day | 18:00 leads with 843,225 pickups across the observed dates |
| 3. Borough | Manhattan leads with 9,826,903 pickups; Queens has 964,983 |
| 4. Weekday / weekend | Weekdays: 122,981.70 pickups per observed day (64 days); weekends: 127,954.35 (26 days) |
| 5. Peak citywide hour | March 20, 2025 at 21:00: 13,917 pickups across 177 observed zones |
| 6. Monthly trends | Daily averages: January 112,099.35; February 127,764.96; March 133,714.29 |

The monthly daily average rises over this three-month sample. This is descriptive
pickup activity, not a causal trend, unmet passenger demand, or a forecast of
driver earnings. Per-day averages avoid comparing unequal month lengths or five
weekdays against two weekend days; they do not correct changing coverage.

## Tests and reproduction

Offline tests need no server or downloaded data:

```bash
python -m pytest -q tests/test_database_loader.py
```

Result: **27 passed**. Cases cover the input contract, missing/malformed files,
duplicate keys, integer ranges, missing lookup IDs, timestamp rules, text
normalization, optional service zones, and credential-safe CLI errors.

Real PostgreSQL tests run only when explicitly configured. They clear all four
tables **inside `taxi_loader_test`**, so never use that database for real work.
Create it once; the fixture refuses a differently named database.

```bash
docker exec nyc-taxi-postgres createdb -U postgres taxi_loader_test
export TAXI_TEST_DATABASE_URL="host=$PGHOST port=$PGPORT user=$PGUSER dbname=taxi_loader_test"
python -m pytest -q tests/test_database_loader.py tests/test_database_integration.py
unset TAXI_TEST_DATABASE_URL
```

The inherited `PGPASSWORD` supplies authentication without putting a password in
the test URL. Result: **33 passed** (27 offline + 6 integration). Integration
checks cover real COPY/upsert, lossless quoted CSV text, NULL service zones,
idempotent replay, replacement instead of addition, retaining other months,
invalid-batch rejection, rollback after a simulated reconciliation failure,
large `BIGINT` totals, and all six SQL analyses against hand-checkable fixtures.
Without `TAXI_TEST_DATABASE_URL`, those six integration tests skip explicitly.

The original [SQL tests](../tests/test_database.sql) were also rerun in a separate
`taxi_schema_test` database: **14 assertions and 21 expected constraint rejections
passed**. Schema initialization and fixture loading each ran twice. Instructions
are preserved in the [module README](../src/database/README.md#run-the-sample-and-tests-separately-from-real-data).
Synthetic fixtures are not mixed into the real taxi database.

The **full team pytest suite passed: 104 tests**, with live AI calls disabled and
the integration-test database enabled. This broader run uses the root
`requirements.txt`; the isolated database requirements are sufficient for this
module and the existing ETL commands. The team's XGBoost tests additionally need
the OpenMP runtime on macOS (`libomp`). No forecasting source was changed.

## Limits and engineering choices

- Upsert is idempotent for supplied keys. It does **not** delete stale keys omitted
  from a later recomputed batch. An authoritative month-replacement workflow would
  need an explicit, separately reviewed transactional deletion policy.
- Timestamps retain the upstream timezone-naive NYC local labels. No UTC
  conversion or DST correction is inferred. Repeated autumn hours cannot be
  distinguished without better source timestamps; spring-transition labels also
  require care in downstream time-series interpretation.
- Missing zone-hour rows are not silently zero-filled. Explicit zeros are valid.
  Query coverage counts describe observed data, not proof of source completeness.
- The in-memory batch is 321,886 aggregates, not 11 million raw trips. Much larger
  histories would need bounded batches, incremental reconciliation, and measured
  query/index tuning. The report's whole-table totals currently scan demand.
- The four-table model-run contract remains unchanged. This loader does not
  import model outputs into `model_metrics` or `model_forecasts`. The dashboard
  and assistant read Parquet and forecast artifacts directly. Airflow does not
  call this loader.
- The core principles demonstrated are explicit data grain, relational integrity,
  early validation, safe bulk transfer, atomic transactions, idempotent writes,
  source-to-database reconciliation, and isolated/reproducible testing.

Stop this local database when not using it; its volume and data remain available:

```bash
docker stop nyc-taxi-postgres
```

References: PostgreSQL [INSERT / ON CONFLICT](https://www.postgresql.org/docs/16/sql-insert.html)
and psycopg [COPY support and transaction handling](https://www.psycopg.org/docs/usage.html).
Implementation and documentation were developed with AI assistance. All numerical
results above come from executed checks, not synthetic examples or unrun plans.
