from datetime import datetime, timedelta
from pathlib import Path
import subprocess

from airflow import DAG
from airflow.operators.python import PythonOperator

PROJECT_DIR = Path("/opt/airflow/climate-lakehouse")
INPUT_FILE = PROJECT_DIR / "data" / "sample" / "climate_sample.csv"


def run_climate_pipeline():
    subprocess.run(
        ["python", "-m", "src.pipeline", "--input", str(INPUT_FILE)],
        cwd=str(PROJECT_DIR),
        check=True,
    )


with DAG(
    dag_id="climate_lakehouse_daily",
    description="Ingest, validate, transform, and model climate data",
    start_date=datetime(2026, 1, 1),
    schedule="@daily",
    catchup=False,
    default_args={
        "owner": "data-engineering",
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
    },
    tags=["climate", "lakehouse"],
) as dag:
    PythonOperator(
        task_id="run_bronze_silver_gold_pipeline",
        python_callable=run_climate_pipeline,
    )

