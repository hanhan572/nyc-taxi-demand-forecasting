# Data directory

This directory documents the datasets used by the final project. Raw and
processed files are created locally and are excluded from Git by
[`.gitignore`](../.gitignore). A clone of the repository does not contain them.

## Final scope: January–March 2025

| Item | Value |
|---|---|
| Trip source | [NYC TLC Yellow Taxi trip records](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page), monthly Parquet |
| Period | January 1–March 31, 2025 |
| Zone lookup | TLC taxi zone lookup, 265 records. Maps `LocationID` to borough and zone name |
| Weather source | [NOAA/NCEI daily summaries](https://www.ncei.noaa.gov/access/services/data/v1), Central Park station `USW00094728` |
| Raw trip records | 11,198,026 |
| Valid recorded pickups | 11,197,642 |
| Excluded source records | 384 |
| Observed zone-hour rows | 321,886 |
| Zones with recorded pickups | 261 |

Month-level counts from the PostgreSQL load verification
([`docs/database_implementation.md`](../docs/database_implementation.md)):

| Month | Raw trip rows | Retained pickups | Zone-hour rows |
|---|---:|---:|---:|
| January 2025 | 3,475,226 | 3,475,080 | 96,989 |
| February 2025 | 3,577,543 | 3,577,419 | 102,346 |
| March 2025 | 4,145,257 | 4,145,143 | 122,551 |
| Total | 11,198,026 | 11,197,642 | 321,886 |

These figures are previously verified pipeline results. Re-run the commands
below and read the new quality report before claiming that a fresh download
matches them.

Important trip fields used by cleaning:

- `tpep_pickup_datetime`
- `tpep_dropoff_datetime`
- `PULocationID`

## Local layout

| Path | Contents |
|---|---|
| `data/raw/` | Monthly TLC Parquet, `taxi_zone_lookup.csv`, NOAA CSV |
| `data/interim/` | Intermediate files, if a step writes them |
| `data/processed/` | Hourly demand Parquet, the quality JSON report, and the daily weather-taxi outputs |

## Shared output contract

Hourly taxi demand files use three columns:

| Column | Polars type | Meaning |
|---|---|---|
| `location_id` | Int64 | NYC taxi pickup zone ID |
| `hour` | Datetime(us), timezone-naive | Pickup hour as NYC local wall time |
| `pickup_count` | UInt32 | Valid recorded pickups in that zone-hour |

Main files:

- `data/processed/hourly_demand_2025-01.parquet` (forecasting input)
- `data/processed/hourly_demand_2025-01_to_2025-03.parquet` (dashboard and SQL load)

The hourly file stores observed zone-hours only. A missing combination is an
absent row. It is not stored as zero. The forecasting module can pass
`--missing-policy zero` for its own evaluation. That choice stays inside the
model run. Loading into PostgreSQL keeps the observed rows and does not
invent the missing hours.

Source timestamps are treated as local civil times. The pipeline does not
convert them to UTC and does not attach a timezone offset.

Database and modeling consumers should keep the timestamp type and treat
`(location_id, hour)` as a unique key. Forecasting splits are chronological.

## Reproduce the taxi ETL

From the repository root, with dependencies installed
([`README.md`](../README.md)):

```bash
python src/ingestion/download_data.py --year 2025 --month 1
python -m src.ingestion.download_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.process_multiple_months --year 2025 --months 1 2 3
python -m src.transformation.data_quality --year 2025 --months 1 2 3
```

`download_data.py` fetches the January trip file and the zone lookup.
`download_multiple_months` fetches January, February, and March and checks
required columns. `process_multiple_months` reuses the Week 1 cleaning
function and writes each monthly aggregate plus the combined file.

Cleaning rules, implemented in
[`src/transformation/clean_taxi_data.py`](../src/transformation/clean_taxi_data.py):

1. Keep pickup time, dropoff time, and pickup zone ID.
2. Drop missing and invalid records.
3. Keep pickups inside the requested month.
4. Keep pickup zone IDs that appear in the taxi zone lookup.
5. Count pickups by location and hour.
6. Write Parquet.

The quality command checks schema, nulls, duplicate keys, date range, and
reconciliation of raw versus valid counts. It writes
`data/processed/data_quality_report_2025.json`. The previously verified
status is `PASS`. The report is generated locally and is not committed.

Focused tests:

```bash
python -m pytest tests/test_transformation.py tests/test_multimonth_pipeline.py -v
```

The Week 2 note for this pair was 11 passed. The full repository suite is
larger; see the root README.

## NOAA daily weather

```bash
python -m src.ingestion.download_weather
python -m src.transformation.weather_taxi_analysis
```

`download_weather` accepts an optional `--output` path. The default is
`data/raw/noaa_central_park_2025_q1.csv`. The analysis aggregates hourly
pickups to calendar dates, joins them to the 90 NOAA days, and writes:

- `data/processed/weather_taxi_daily_2025_q1.csv`
- `data/processed/weather_taxi_summary_2025_q1.json`

Previously verified summary: 90 joined days; 25 days with `PRCP > 0` and 65
with `PRCP = 0`; mean recorded pickups about 128,211.28 and 122,959.38.
That comparison is descriptive. A zero precipitation value can still indicate
a trace, and Central Park is one station. Weather columns are not added to
the hourly demand contract.

Airflow runs these steps with the taxi ETL. Commands and the successful
November 30, 2026 run are in
[`docs/pipeline_runbook.md`](../docs/pipeline_runbook.md) and
[`docs/airflow_pipeline.md`](../docs/airflow_pipeline.md).

## Week 1 historical evidence (January 2025 only)

This section records the first milestone. The final project uses the
three-month figures above. Week 1 did not yet include February, March, NOAA,
or Airflow.

Verified January-only results at that stage:

| Metric | Result |
|---|---:|
| Raw taxi trips | 3,475,226 |
| Valid pickup records | 3,475,080 |
| Excluded records | 146 |
| Aggregated zone-hour rows | 96,989 |
| Unique pickup zones | 261 |
| Null values in output | 0 |
| Duplicate zone-hour keys | 0 |

The 146 excluded January records are the combined result of the filtering and
zone-validation rules. The individual reasons were not counted separately in
that Week 1 report.

Commands used then:

```bash
python src/ingestion/download_data.py --year 2025 --month 1
python src/transformation/clean_taxi_data.py --year 2025 --month 1
```

Week 1 tests: `python -m pytest tests/test_transformation.py -v` (4 passed
at that time). The same test module is still part of the larger suite.
