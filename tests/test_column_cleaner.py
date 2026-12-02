import csv
from src.column_cleaner import remove_unwanted_columns


def test_remove_unwanted_columns_saves_to_bronze(tmp_path):
    rows = [
        {"City": "Chennai", "Observation Date": "2026-01-01", "temperature_c": "30", "extra_col": "abc", "notes": "x"},
        {"City": "Kochi", "Observation Date": "2026-01-01", "temperature_c": "29", "extra_col": "def", "notes": "y"},
    ]

    cleaned, removed = remove_unwanted_columns(rows, tmp_path)

    assert removed == ["extra_col", "notes"]
    assert list(cleaned[0].keys()) == ["city", "observation_date", "temperature_c"]

    removed_file = tmp_path / "removed_columns.csv"
    assert removed_file.exists()
    with removed_file.open("r", newline="", encoding="utf-8") as f:
        saved = list(csv.DictReader(f))
    assert saved == [
        {"extra_col": "abc", "notes": "x"},
        {"extra_col": "def", "notes": "y"},
    ]

