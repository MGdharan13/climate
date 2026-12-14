import json

from src.assistant import ask_dataset_assistant
from src.pipeline import save_csv


def _seed_cleaned_data(tmp_path):
    save_csv(
        [
            {"city": "Chennai", "observation_date": "2026-01-01", "temperature_c": "32.0", "rainfall_mm": "5.0", "humidity_pct": "70"},
            {"city": "Bengaluru", "observation_date": "2026-01-01", "temperature_c": "25.0", "rainfall_mm": "12.0", "humidity_pct": "65"},
        ],
        tmp_path / "silver" / "climate_clean",
    )
    save_csv(
        [
            {"city": "Chennai", "observation_date": "2026-01-01", "avg_temperature_c": "32.0", "min_temperature_c": "32.0", "max_temperature_c": "32.0", "total_rainfall_mm": "5.0", "avg_humidity_pct": "70", "observation_count": "1"},
            {"city": "Bengaluru", "observation_date": "2026-01-01", "avg_temperature_c": "25.0", "min_temperature_c": "25.0", "max_temperature_c": "25.0", "total_rainfall_mm": "12.0", "avg_humidity_pct": "65", "observation_count": "1"},
        ],
        tmp_path / "gold" / "daily_city_climate",
    )
    save_csv(
        [
            {"city": "Chennai", "mean_temperature_c": "32.0", "total_rainfall_mm": "5.0", "mean_humidity_pct": "70.0", "days_observed": "1"},
            {"city": "Bengaluru", "mean_temperature_c": "25.0", "total_rainfall_mm": "12.0", "mean_humidity_pct": "65.0", "days_observed": "1"},
        ],
        tmp_path / "gold" / "city_summary",
    )
    save_csv(
        [
            {"city": "Chennai", "climate_band": "Hot", "mean_temperature_c": "32.0", "is_current": "True"},
        ],
        tmp_path / "gold" / "dim_city_scd2",
    )
    save_csv(
        [{"city": "", "rejection_reason": "missing_city"}],
        tmp_path / "quarantine" / "rejected_records",
    )
    (tmp_path / "metadata").mkdir(parents=True, exist_ok=True)
    (tmp_path / "metadata" / "latest_run.json").write_text(
        json.dumps({"input_file": "sample.csv", "bronze_rows": 3}),
        encoding="utf-8",
    )


def test_assistant_answers_hottest_and_city(tmp_path):
    _seed_cleaned_data(tmp_path)

    res_hot = ask_dataset_assistant("Which city is hottest?", data_dir=tmp_path)
    assert res_hot["engine"].startswith("langgraph")
    assert "Chennai" in res_hot["answer"]

    res_city = ask_dataset_assistant("Tell me about Bengaluru", data_dir=tmp_path)
    assert "Bengaluru" in res_city["answer"]
    assert "12.0 mm" in res_city["answer"]

    res_qual = ask_dataset_assistant("Why were rows rejected?", data_dir=tmp_path)
    assert "missing_city" in res_qual["answer"]


def test_assistant_without_data(tmp_path):
    res = ask_dataset_assistant("Which city is hottest?", data_dir=tmp_path)
    assert "No cleaned dataset is available yet" in res["answer"]

