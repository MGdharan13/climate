import csv
from pathlib import Path
from src.validation import normalize_columns

ALLOWED_COLUMNS = [
    "city",
    "observation_date",
    "temperature_c",
    "rainfall_mm",
    "humidity_pct",
]

COLUMN_ALIASES = {
    "city": "city",
    "date": "observation_date",
    "observation_date": "observation_date",
    "temperature_c": "temperature_c",
    "temperature_2m_mean": "temperature_c",
    "temp_c": "temperature_c",
    "temperature": "temperature_c",
    "rainfall_mm": "rainfall_mm",
    "precipitation_sum": "rainfall_mm",
    "rainfall": "rainfall_mm",
    "humidity_pct": "humidity_pct",
    "relative_humidity_2m_mean": "humidity_pct",
    "humidity": "humidity_pct",
}


def remove_unwanted_columns(rows: list[dict], bronze_run_dir: Path) -> tuple[list[dict], list[str]]:
    """Map standard columns, save unwanted raw columns to Bronze, and return (cleaned_rows, removed_cols)."""
    if not rows:
        return [], []

    raw_cols = list(rows[0].keys())
    norm_cols = normalize_columns(raw_cols)

    keep_map = {}   # raw_col -> standard_col
    used_targets = set()
    removed_raw = []

    for raw_col, norm_col in zip(raw_cols, norm_cols):
        target = COLUMN_ALIASES.get(norm_col)
        if target in ALLOWED_COLUMNS and target not in used_targets:
            keep_map[raw_col] = target
            used_targets.add(target)
        else:
            removed_raw.append(raw_col)

    if removed_raw:
        bronze_run_dir.mkdir(parents=True, exist_ok=True)
        removed_file = bronze_run_dir / "removed_columns.csv"
        removed_rows = [{col: row.get(col, "") for col in removed_raw} for row in rows]
        with removed_file.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=removed_raw)
            writer.writeheader()
            writer.writerows(removed_rows)

    cleaned_rows = [
        {target: row.get(raw_col, "") for raw_col, target in keep_map.items()}
        for row in rows
    ]
    return cleaned_rows, removed_raw
