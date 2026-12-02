def get_climate_band(mean_temp: float) -> str:
    if mean_temp < 20:
        return "Cool"
    if mean_temp <= 30:
        return "Moderate"
    return "Warm"


def update_city_scd2(existing_rows: list[dict], city_summary: list[dict], run_ts: str) -> list[dict]:
    """Maintain SCD Type 2 history for city climate attributes."""
    updated = [dict(row) for row in existing_rows]

    current_by_city = {
        row["city"]: row
        for row in updated
        if str(row.get("is_current")) == "True"
    }

    for city_row in city_summary:
        city = city_row["city"]
        mean_temp = float(city_row["mean_temperature_c"])
        total_rain = float(city_row["total_rainfall_mm"])
        band = get_climate_band(mean_temp)

        existing = current_by_city.get(city)
        if existing:
            same = (
                existing.get("climate_band") == band
                and float(existing.get("mean_temperature_c", 0)) == mean_temp
                and float(existing.get("total_rainfall_mm", 0)) == total_rain
            )
            if same:
                continue
            existing["effective_to"] = run_ts
            existing["is_current"] = "False"

        updated.append({
            "city": city,
            "climate_band": band,
            "mean_temperature_c": mean_temp,
            "total_rainfall_mm": total_rain,
            "effective_from": run_ts,
            "effective_to": "",
            "is_current": "True",
        })

    return updated

