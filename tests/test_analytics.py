from src.analytics import get_sql_analytics


def test_get_sql_analytics_returns_6_queries():
    silver = [
        {"city": "Chennai", "observation_date": "2026-01-01", "temperature_c": "36.5", "rainfall_mm": "0", "humidity_pct": "75"},
    ]
    daily = [
        {"city": "Chennai", "observation_date": "2026-01-01", "avg_temperature_c": "36.5", "total_rainfall_mm": "12.0"},
    ]
    summary = [
        {"city": "Chennai", "mean_temperature_c": "36.5", "total_rainfall_mm": "12.0", "mean_humidity_pct": "75", "days_observed": "1"},
    ]
    scd = [
        {"city": "Chennai", "climate_band": "Warm", "mean_temperature_c": "36.5", "total_rainfall_mm": "12.0", "effective_from": "2026-01-01", "effective_to": "", "is_current": "True"},
    ]
    rejected = [
        {"city": "", "rejection_reason": "missing_city"},
    ]

    queries = get_sql_analytics(silver, daily, summary, scd, rejected)
    assert len(queries) == 6
    assert all("SELECT" in q["sql"] for q in queries)
    assert queries[3]["rows"][0]["city"] == "Chennai"
    assert queries[5]["rows"][0]["rejected_count"] == 1

