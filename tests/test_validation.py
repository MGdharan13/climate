from src.validation import normalize_columns, validate_record


def test_normalize_columns():
    assert normalize_columns([" City ", "Observation Date"]) == ["city", "observation_date"]


def test_valid_record():
    row = {
        "city": "Chennai",
        "observation_date": "2026-01-01",
        "temperature_c": 32,
        "rainfall_mm": 2,
        "humidity_pct": 60,
    }
    assert validate_record(row) == []


def test_invalid_temperature_and_rainfall():
    row = {
        "city": "Chennai",
        "observation_date": "2026-01-01",
        "temperature_c": 120,
        "rainfall_mm": -2,
    }
    errors = validate_record(row)
    assert "temperature_out_of_range" in errors
    assert "negative_rainfall" in errors
