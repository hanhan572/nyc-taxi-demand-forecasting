
"""Airflow DAG for NYC Taxi + NOAA multi-source ETL."""

from datetime import datetime, timedelta, timezone

from airflow import DAG
from airflow.providers.standard.operators.bash import BashOperator


PROJECT_DIR = "/opt/airflow/project"

DEFAULT_ARGS = {
    "owner": "evelyn",
    "retries": 2,
    "retry_delay": timedelta(minutes=1),
}


with DAG(
    dag_id="nyc_taxi_multimonth_etl",
    description="Multi-source NYC Taxi and NOAA weather ETL",
    start_date=datetime(2025, 1, 1, tzinfo=timezone.utc),
    schedule=None,
    catchup=False,
    default_args=DEFAULT_ARGS,
    tags=["ids706", "nyc-taxi", "weather", "etl"],
) as dag:

    # Existing NYC TLC pipeline: preserve all three tasks.
    download_data = BashOperator(
        task_id="download_data",
        bash_command=(
            f"cd {PROJECT_DIR} && "
            "python -m src.ingestion.download_multiple_months "
            "--year 2025 --months 1 2 3"
        ),
    )

    transform_data = BashOperator(
        task_id="transform_data",
        bash_command=(
            f"cd {PROJECT_DIR} && "
            "python -m src.transformation.process_multiple_months "
            "--year 2025 --months 1 2 3"
        ),
    )

    validate_data = BashOperator(
        task_id="validate_data",
        bash_command=(
            f"cd {PROJECT_DIR} && "
            "python -m src.transformation.data_quality "
            "--year 2025 --months 1 2 3"
        ),
    )

    # New independent NOAA data source.
    download_weather = BashOperator(
        task_id="download_weather",
        bash_command=(
            f"cd {PROJECT_DIR} && "
            "python -m src.ingestion.download_weather"
        ),
    )

    # Join only after both sources are prepared.
    analyze_weather_taxi = BashOperator(
        task_id="analyze_weather_taxi",
        bash_command=(
            f"cd {PROJECT_DIR} && "
            "python -m src.transformation.weather_taxi_analysis"
        ),
    )

    download_data >> transform_data >> validate_data
    [validate_data, download_weather] >> analyze_weather_taxi
