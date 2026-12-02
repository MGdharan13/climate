from src.transforms import build_gold, clean_climate


def test_clean_climate_and_build_gold():
    rows = [
        {"city": " Chennai ", "observation_date": "2026-01-01", "temperature_c": 30.0, "rainfall_mm": 2.0, "humidity_pct": 60.0},
        {"city": "Chennai", "observation_date": "2026-01-01", "temperature_c": 30.0, "rainfall_mm": 2.0, "humidity_pct": 60.0},
        {"city": "Coimbatore", "observation_date": "2026-01-01", "temperature_c": 28.0, "rainfall_mm": 0.0, "humidity_pct": 55.0},
    ]

    silver = clean_climate(rows)
    assert len(silver) == 2

    daily, city = build_gold(silver)
    assert len(daily) == 2
    assert len(city) == 2
