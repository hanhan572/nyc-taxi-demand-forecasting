
"""Airflow DAG for NYC Taxi multi-month ETL."""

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
    description="Download, transform and validate NYC Taxi data",
    start_date=datetime(2025, 1, 1, tzinfo=timezone.utc),
    schedule=None,
    catchup=False,
    default_args=DEFAULT_ARGS,
    tags=["ids706", "nyc-taxi", "etl"],
) as dag:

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

    download_data >> transform_data >> validate_data
