from src.scd import update_city_scd2


def test_scd2_insert_unchanged_and_update():
    summary_v1 = [{"city": "Chennai", "mean_temperature_c": 31.5, "total_rainfall_mm": 10.0}]
    rows = update_city_scd2([], summary_v1, "2026-01-01T00:00:00Z")
    assert len(rows) == 1
    assert rows[0]["climate_band"] == "Warm"
    assert rows[0]["is_current"] == "True"

    # Unchanged values should not create a new version
    rows = update_city_scd2(rows, summary_v1, "2026-01-02T00:00:00Z")
    assert len(rows) == 1

    # Changed values should close old row and insert new current row
    summary_v2 = [{"city": "Chennai", "mean_temperature_c": 27.0, "total_rainfall_mm": 25.0}]
    rows = update_city_scd2(rows, summary_v2, "2026-01-03T00:00:00Z")
    assert len(rows) == 2
    assert rows[0]["is_current"] == "False"
    assert rows[0]["effective_to"] == "2026-01-03T00:00:00Z"
    assert rows[1]["climate_band"] == "Moderate"
    assert rows[1]["is_current"] == "True"
    assert rows[1]["effective_to"] == ""

