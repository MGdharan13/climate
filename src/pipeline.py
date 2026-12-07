import argparse
import csv
import json
from datetime import date, datetime, timezone
from pathlib import Path

from src.column_cleaner import remove_unwanted_columns
from src.config import DATA_DIR
from src.db import save_pipeline_to_snowflake
from src.scd import update_city_scd2
from src.transforms import build_gold, clean_climate
from src.validation import REQUIRED_COLUMNS, normalize_columns, validate_record


COLUMNS = [
    "city",
    "observation_date",
    "temperature_c",
    "rainfall_mm",
    "humidity_pct",
]


def _is_headerless_data_row(row):
    if not 3 <= len(row) <= 5:
        return False
    try:
        float(row[2])
        return True
    except ValueError:
        pass
    try:
        date.fromisoformat(row[1].strip())
        return True
    except ValueError:
        return False


def read_csv_file(path):
    """Read a CSV file (with or without headers) and return rows as dictionaries."""
    with open(path, newline="", encoding="utf-8") as file:
        rows = list(csv.reader(file))
    if not rows:
        return []
    first = rows[0]
    if REQUIRED_COLUMNS - set(normalize_columns(first)) and _is_headerless_data_row(first):
        headers = COLUMNS[:len(first)]
        data_rows = rows
    else:
        headers = first
        data_rows = rows[1:]
    return [dict(zip(headers, r)) for r in data_rows]


def read_json_file(path):
    """Read a JSON file and return rows as dictionaries."""
    text = Path(path).read_text(encoding="utf-8").strip()

    if not text:
        return []

    data = json.loads(text)
    return data if isinstance(data, list) else [data]


def read_parquet_file(path):
    """Read a Parquet file and return rows as dictionaries."""
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise ValueError(
            "Parquet reading requires pyarrow (unavailable or blocked in this environment; works in Docker/Linux)."
        ) from exc
    return pq.read_table(path).to_pylist()


def read_source(path):
    """Read CSV, JSON, or Parquet input."""
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix == ".csv":
        return read_csv_file(path)

    if suffix == ".json":
        return read_json_file(path)

    if suffix == ".parquet":
        return read_parquet_file(path)

    raise ValueError("Only CSV, JSON, and Parquet files are supported.")


def read_csv(folder):
    """Read folder/data.csv if it exists, otherwise return an empty list."""
    target = Path(folder) / "data.csv"
    if not target.exists():
        return []
    return read_csv_file(target)


def save_csv(rows, folder, columns=None):
    """Save rows to folder/data.csv."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)

    if rows:
        columns = columns or list(rows[0].keys())
    else:
        columns = columns or []

    with open(folder / "data.csv", "w", newline="", encoding="utf-8") as file:
        if columns:
            writer = csv.DictWriter(file, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)


def validate_rows(rows):
    """Separate valid records from rejected records."""
    valid = []
    rejected = []

    for row in rows:
        errors = validate_record(row)

        try:
            date.fromisoformat(str(row.get("observation_date", "")).strip())
        except ValueError:
            if "missing_observation_date" not in errors:
                errors.append("invalid_observation_date")

        if errors:
            rejected.append({
                **row,
                "rejection_reason": ", ".join(errors),
            })
        else:
            valid.append(row)

    return valid, rejected


def run_pipeline(input_file):
    input_file = Path(input_file)

    if not input_file.exists():
        raise FileNotFoundError(input_file)

    # 1. Read input
    rows = read_source(input_file)

    if not rows:
        raise ValueError("Input file is empty.")

    # 2. Save raw data to Bronze
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bronze_dir = DATA_DIR / "bronze" / f"run_id={run_id}"
    raw_rows = list(rows)
    save_csv(raw_rows, bronze_dir)

    # 3. Remove unwanted columns (save removed raw columns to Bronze)
    rows, removed_columns = remove_unwanted_columns(rows, bronze_dir)

    missing_columns = REQUIRED_COLUMNS - set(rows[0].keys())

    if missing_columns:
        raise ValueError(f"Missing columns: {sorted(missing_columns)}")

    # 4. Validate records
    valid_rows, rejected_rows = validate_rows(rows)

    # 5. Clean valid records
    silver_rows = clean_climate(valid_rows)

    # 6. Create Gold analytics
    daily_data, city_data = build_gold(silver_rows)

    # 7. Save Silver, rejected, Gold, and SCD Type 2 data
    save_csv(silver_rows, DATA_DIR / "silver" / "climate_clean")
    save_csv(rejected_rows, DATA_DIR / "quarantine" / "rejected_records")
    save_csv(daily_data, DATA_DIR / "gold" / "daily_city_climate")
    save_csv(city_data, DATA_DIR / "gold" / "city_summary")

    scd_folder = DATA_DIR / "gold" / "dim_city_scd2"
    scd_rows = update_city_scd2(read_csv(scd_folder), city_data, run_id)
    save_csv(scd_rows, scd_folder)

    try:
        save_pipeline_to_snowflake(
            silver_rows, daily_data, city_data, scd_rows, rejected_rows,
            raw_rows=raw_rows, run_id=run_id, file_name=input_file.name,
        )
        snowflake_status = "saved"
    except Exception as exc:
        snowflake_status = f"skipped ({exc})"

    # 8. Save run information
    result = {
        "run_id": run_id,
        "input_file": input_file.name,
        "removed_columns": removed_columns,
        "bronze_rows": len(rows),
        "silver_rows": len(silver_rows),
        "rejected_rows": len(rejected_rows),
        "gold_daily_rows": len(daily_data),
        "gold_city_rows": len(city_data),
        "scd_rows": len(scd_rows),
        "snowflake_status": snowflake_status,
    }

    metadata_folder = DATA_DIR / "metadata"
    metadata_folder.mkdir(parents=True, exist_ok=True)

    with open(metadata_folder / "latest_run.json", "w", encoding="utf-8") as file:
        json.dump(result, file, indent=2)

    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    args = parser.parse_args()

    print(json.dumps(run_pipeline(args.input), indent=2))